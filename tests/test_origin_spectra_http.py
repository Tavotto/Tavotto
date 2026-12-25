"""Origin HTTP tests for waterfalls, spectra, projected curves and their camera views."""

from __future__ import annotations

import copy
import math
import struct
import xml.etree.ElementTree as ET
from functools import partial
from pathlib import Path

import pytest
from originspheres import allow_spheres

from support.origin_http import (
    import_origin_page,
    post_origin_binding,
    post_origin_copy,
    read_origin_copy,
    worksheet_tsv,
)
from tavotto.engine import opju, originchart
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


@pytest.fixture(autouse=True)
def _spheres(monkeypatch):
    allow_spheres(monkeypatch)


def test_waterfall_planes_keep_their_floor_shared_pen_and_inset_on_native_copy(project):
    import hashlib
    import json
    from itertools import groupby

    fixtures = Path(__file__).parent / "fixtures/origin/originlab"
    client, _ = project

    def upload(filename, raw):
        return import_origin_page(client, filename, raw)

    file, panel = upload("waterfall.opju", (fixtures / "waterfallinset.opju").read_bytes())
    model = panel["chart"]["model"]
    assert len(model["axes"]) == 2
    assert [s["y"] for s in model["series"] if s.get("to_axis_floor")] == [
        "Book1_" + letter for letter in "BCDEFG"
    ]
    assert len(model["dataset"]["columns"]) == 9
    edits = [
        *panel["overrides"],
        dict(gid="axes_0.fill_2", prop="facecolor", value="#982480"),
        dict(gid="axes_1", prop="xlim", value=[0, 0.06]),
        dict(gid="axes_0.lines_3", prop="color", value="#008934"),
        dict(gid="axes_0.lines_4", prop="alpha", value=0.607),
        dict(gid="axes_0", prop="ylim", value=[1000, 53959]),
    ]
    hot = _render(client, panel["chart"], edits, file=file)
    saved = post_origin_copy(client, file, panel, chart=panel["chart"], patches=edits, render=hot)
    assert saved.status_code == 201, saved.get_json()
    info = saved.get_json()
    other, cold = upload("edited.opju", read_origin_copy(info))
    assert cold["chart"]["model"]["dataset"] == model["dataset"]
    native = json.loads((fixtures / "waterfall-inset-edit-viewer.json").read_text(encoding="utf-8"))
    for result in (hot, _render(client, cold["chart"], cold["overrides"], file=other)):
        root = ET.fromstring(result["svg"])

        def path(gid):
            return root.find(f".//*[@id='{gid}']/{NS}path")

        def points(p):
            return list(zip(*[iter(map(float, NUMBER.findall(p.attrib["d"])))] * 2, strict=True))

        def on_viewer_grid(point):
            return tuple(math.floor(value / 0.12 + 0.5) for value in point)

        for index, expected in enumerate(native["planes"]):
            stroke, fill = (path(f"axes_0.{kind}_{index}") for kind in ("lines", "fill"))
            line = points(stroke)
            area = points(fill)
            assert len(line) == 6001 and area[1 : 1 + len(line)] == line
            assert on_viewer_grid(area[0])[1] == expected["floor"]
            vertices = [pt for pt, _ in groupby(map(on_viewer_grid, line))]
            assert len(vertices) == expected["vertices"]
            assert (
                hashlib.sha256(b"".join(struct.pack("<hh", *pt) for pt in vertices)).hexdigest()
                == expected["sha256"]
            )
            for prop, element, native_key in (
                ("fill", fill, "brush_bgra"),
                ("stroke", stroke, "pen_bgra"),
            ):
                bgra = bytes.fromhex(expected[native_key])
                assert f"{prop}: #{bgra[2::-1].hex()}" in element.attrib["style"]
                assert f"{prop}-opacity: {bgra[3] / 255:.6f}" in element.attrib["style"]
        assert [list(on_viewer_grid(pt)) for pt in points(path("axes_1.lines_0"))] == native[
            "inset_vertices"
        ]


@pytest.mark.parametrize("archived", [False, True])
def test_spatial_group_pen_and_marker_follow_their_owner_after_native_save(
    project, monkeypatch, archived
):

    client, _ = project
    source = Path(__file__).parent / "fixtures/origin/originlab/glStackedLineSymb.opju"

    upload = partial(import_origin_page, client, "Stacked.opju")

    with monkeypatch.context() as old:
        if archived:
            importer = originchart.import_selected_page
            old.setattr(
                originchart,
                "import_selected_page",
                lambda *args, **kw: importer(*args, **{**kw, "native_spatial_view": False}),
            )
        file, panel = upload(source.read_bytes())
    camera = panel["chart"]["model"]["axes"][0]["depth_projection"]["camera"]
    assert ("view" not in camera) == archived
    edits = [
        *panel["overrides"],
        dict(gid="axes_0.lines_7", prop="markersize", value=16),
        dict(gid="axes_0.lines_7", prop="linewidth", value=3),
    ]
    new_view = dict(elev=90, azim=-37, roll=-30)
    if not archived:
        edits.extend(dict(gid="axes_0", prop=p, value=v) for p, v in new_view.items())
    hot = _render(client, panel["chart"], edits, file=file)
    saved = post_origin_copy(client, file, panel, chart=panel["chart"], patches=edits, render=hot)
    assert saved.status_code == 201, saved.get_json()
    info = saved.get_json()
    other, reopened = upload(read_origin_copy(info))
    if not archived:
        reopened_camera = reopened["chart"]["model"]["axes"][0]["depth_projection"]["camera"]
        assert reopened_camera["view"] == pytest.approx(new_view)
    for result in (hot, _render(client, reopened["chart"], reopened["overrides"], file=other)):
        svg = ET.fromstring(result["svg"])
        for index in range(6):
            line = svg.find(f".//*[@id='axes_0.lines_{2 * index + 1}']")
            assert "stroke-width: 3;" in line.find(NS + "path").get("style")
            symbols = line.findall(".//" + NS + "use")
            assert len(symbols) == 10
            for symbol in symbols:
                target = symbol.get("{http://www.w3.org/1999/xlink}href")[1:]
                marker = svg.find(f".//*[@id='{target}']")
                assert [float(v) for v in NUMBER.findall(marker.get("d"))[:2]] == [0, 8]
            errors = svg.find(f".//*[@id='axes_0.errorbar_{index}.members_1']")
            assert len(errors) == 10
            assert all("stroke-width: 1.5;" in p.get("style") + ";" for p in errors)


def test_spatial_planes_occlude_worksheet_symbols_in_the_rendered_page(project):
    import json

    import numpy as np

    client, _ = project
    fixtures = Path(__file__).parent / "fixtures/origin/originlab"
    references = json.loads((fixtures / "gl-stacked-viewer.json").read_text())
    uploaded = client.post(
        "/api/assets/import?name=Spatial.opju",
        data=(fixtures / "glStackedLineSymb.opju").read_bytes(),
    )
    assert uploaded.status_code == 201
    asset = uploaded.get_json()
    panel = asset["imported_chart"]
    for mode, angles in (("original", {}), ("pole", dict(elev=90, azim=-37, roll=-30))):
        patches = [
            *panel["overrides"],
            *(dict(gid="axes_0", prop=k, value=v) for k, v in angles.items()),
        ]
        page = _preview_on_white(client, asset["id"], panel["chart"], patches, width=1726)
        image = np.asarray(page, dtype=int)
        height, width = image.shape[:2]
        # The Viewer shows both ends of series four and six in the original.
        # Looking straight down, a nearer opaque plane covers the third marker
        # but leaves the eighth visible on each of these blue curves.
        for series in (3, 5):
            for row in (2, 7):
                xpt, ypt = references[mode][series]["vertices"][row]
                x, y = round(xpt * width / 771.84), round(ypt * height / 590.76)
                r, g, b = image[y - 3 : y + 4, x - 3 : x + 4].transpose(2, 0, 1)
                assert bool(np.any(b - np.maximum(r, g) > 55)) == (mode == "original" or row == 7)


def test_spatial_markers_share_the_line_edit_target_across_depth_runs(project):
    import json

    import numpy as np

    client, _ = project
    source = Path(__file__).parent / "fixtures/origin/originlab/glStackedLineSymb.opju"
    opened = client.post("/api/assets/import?name=shallow.opju", data=source.read_bytes())
    assert opened.status_code == 201
    asset = opened.get_json()
    panel = asset["imported_chart"]
    view = dict(elev=8, azim=40, roll=15)
    edits = [*panel["overrides"], *(dict(gid="axes_0", prop=k, value=v) for k, v in view.items())]
    hot = _render(client, panel["chart"], edits, file=asset["id"])
    root = ET.fromstring(hot["svg"])
    targets = json.loads(root.get("data-tavotto-svg-targets"))
    for index in range(6):
        gid = f"axes_0.lines_{2 * index + 1}"
        line = root.find(f".//*[@id='{gid}']")
        pieces = targets[gid]["transform"]
        assert pieces == targets[gid]["style"] and pieces[0] == gid
        assert len(pieces) > 1
        element = next(e for e in hot["manifest"]["elements"] if e["gid"] == gid)
        if index in (2, 3):
            # The red and blue curves interleave. A single frontmost rank for
            # either entire curve would make the other one's points unpickable.
            assert "paint_order" not in element and "paint_order" not in element["geometry"]
        rows = 0
        for piece in pieces[1:]:
            painted = root.find(f".//*[@id='{piece}']")
            resource = painted.get("{http://www.w3.org/1999/xlink}href")[1:]
            glyphs = line.find(f".//*[@id='{resource}']")
            rows += len(glyphs.findall(".//" + NS + "use"))
        assert rows == 10

    page = _preview_on_white(client, asset["id"], panel["chart"], edits, width=1726)
    image = np.asarray(page, dtype=int)
    # Coordinates measured on the independently reopened Origin Viewer page.
    # The red third series is in front of the blue fourth series at this angle.
    for xpt, ypt, red_present, blue_present in [
        (410.4208, 237.2525, True, True),
        (407.1998, 242.0861, True, False),
        (406.2358, 239.6067, True, False),
        (381.0343, 404.2535, True, False),
        (382.2905, 402.9028, True, False),
    ]:
        y = round(ypt * image.shape[0] / 590.76)
        x = round(xpt * image.shape[1] / 771.84)
        r, g, b = image[y - 3 : y + 4, x - 3 : x + 4].transpose(2, 0, 1)
        assert bool(np.any(r - np.maximum(g, b) > 55)) == red_present
        assert bool(np.any(b - np.maximum(g, r) > 55)) == blue_present


def test_colormapped_waterfall_edits_share_one_native_palette_and_pen(project):
    from tests.test_origin_waterfall import assert_viewer_intervals

    client, _ = project
    source = Path(__file__).parent / "fixtures/origin/originlab/waterfallcolorfill.opju"

    upload = partial(import_origin_page, client, "Waterfall.opju")

    file, panel = upload(source.read_bytes())
    chart = panel["chart"]
    columns = chart["model"]["dataset"]["columns"]
    rows = list(zip(*columns.values(), strict=True))
    changed = list(rows[250])
    changed[list(columns).index("Book1_C")] = 940
    rows[250] = changed
    body = "\n".join(["\t".join(columns), *("\t".join(map(str, row)) for row in rows)])
    r = post_origin_binding(
        client, file, chart, dataset_text=body, depth_headers={"Book1_C": {"label": "603"}}
    )
    assert r.status_code == 200, r.get_json()
    chart = r.get_json()
    assert chart["model"]["dataset"]["columns"]["Book1_C"][250] == 940
    assert chart["model"]["column_metadata"]["Book1_C"]["label"] == "603"
    # The group's second band owns neither the palette nor the group pen.
    edits = [
        *panel["overrides"],
        dict(gid="axes_0.fill_2", prop="cmap", value="viridis"),
        dict(gid="axes_0.collections_3", prop="linewidth", value=2.6),
    ]
    hot = _render(client, chart, edits, file=file)
    assert_viewer_intervals(hot["svg"], "Edited")
    saved = post_origin_copy(client, file, panel, chart=chart, patches=edits, render=hot)
    assert saved.status_code == 201, saved.get_json()
    info = saved.get_json()
    file, cold = upload(read_origin_copy(info))
    assert cold["chart"]["model"]["dataset"] == chart["model"]["dataset"]
    assert cold["chart"]["model"]["column_metadata"]["Book1_C"]["label"] == "603"
    result = _render(client, cold["chart"], cold["overrides"], file=file)
    assert_viewer_intervals(result["svg"], "Edited")
    for gid in ("axes_0.collections_1", "axes_0.collections_3", "axes_0.collections_5"):
        assert next(
            prop["value"]
            for prop in _element(result, gid)["editable"]
            if prop["prop"] == "linewidth"
        ) == pytest.approx(2.6)


def test_waterfall_depth_header_reorders_composed_canvas_and_successive_native_copies(project):
    from tests.test_origin_waterfall import assert_viewer_planes

    fixtures = Path(__file__).parent / "fixtures/origin/originlab"
    client, _ = project

    upload = partial(import_origin_page, client, "Depth.opju")

    def check_page(current, rendered, mode):
        if mode:
            assert_viewer_planes(current["model"], rendered["svg"], mode)
            return
        elements = {el["gid"]: el for el in rendered["manifest"]["elements"]}
        for gid in ("axes_0.lines_1", "axes_0.fill_1"):
            el = elements[gid]
            assert el["clip_bbox"][2:] == [0, 0]
            assert el["geometry"]["paths"] == []
            assert next(field["value"] for field in el["editable"] if field["prop"] == "visible")

    file, panel = upload((fixtures / "waterfallinset.opju").read_bytes())
    chart = panel["chart"]
    original = chart["model"]
    for value, mode in (("0.030", "Depth"), ("0.06", None), ("1.00e-2", "Source")):
        body = dict(file=file, existing_chart=chart, scene_digest=chart["model"]["scene_digest"])
        rejected = client.post(
            "/api/svg/chart/bind", json={**body, "depth_headers": {"Book1_A": {"parameter": "4"}}}
        )
        assert rejected.status_code == 422
        response = client.post(
            "/api/svg/chart/bind", json={**body, "depth_headers": {"Book1_C": {"label": value}}}
        )
        assert response.status_code == 200, response.get_json()
        changed = response.get_json()
        expected = {**original["column_metadata"], "Book1_C": {"label": value}}
        assert changed["model"]["column_metadata"] == expected
        hot = _render(client, changed, panel["overrides"], file=file)
        check_page(changed, hot, mode)
        if mode is None:
            req = dict(id=file, chart=changed, w=800)
            hidden = [
                dict(gid=gid, prop="visible", value=False)
                for gid in ("axes_0.lines_1", "axes_0.fill_1")
            ]
            clipped, suppressed = (
                client.post(
                    "/api/engine/preview_png",
                    json={**req, "patches": [*panel["overrides"], *extra]},
                )
                for extra in ([], hidden)
            )
            assert clipped.status_code == suppressed.status_code == 200
            assert clipped.data == suppressed.data
        saved = post_origin_copy(
            client, file, panel, chart=changed, patches=panel["overrides"], render=hot
        )
        assert saved.status_code == 201, saved.get_json()
        receipt = saved.get_json()
        file, panel = upload(read_origin_copy(receipt))
        chart = panel["chart"]
        assert chart["model"]["column_metadata"] == expected
        assert chart["model"]["dataset"] == original["dataset"]
        cold = _render(client, chart, panel["overrides"], file=file)
        check_page(chart, cold, mode)


def test_xps_group_reopens_with_its_vector_gradients_and_sampled_markers(project):
    import csv
    import gzip

    client, _ = project
    raw = (Path(__file__).parent / "fixtures/origin/originlab/XPSArea.opju").read_bytes()
    response = client.post("/api/assets/import?name=XPS.opju", data=raw)
    assert response.status_code == 201, response.get_json()
    asset = response.get_json()
    panel = asset["imported_chart"]
    edits = panel["overrides"] + [
        dict(gid="axes_0.fill_0", prop="facecolor", value="#DC1155"),
        dict(gid="axes_0.lines_1", prop="color", value="#089D76"),
        dict(gid="axes_0.lines_9", prop="markerfacecolor", value="#77BBCC"),
    ]
    hot = _render(client, panel["chart"], edits, file=asset["id"])
    root = ET.fromstring(hot["svg"])
    gradients = root.findall(".//{*}linearGradient")
    assert len(gradients) == 8 and all(len(g) == 17 for g in gradients)
    assert gradients[0][0].get("stop-color") == "#dc1155"
    # Each component outline and the upper edge of its fill refer to the same
    # 799 worksheet rows, even where an SVG renderer could simplify the line.
    rows = len(panel["chart"]["model"]["dataset"]["columns"]["Book1_A"])
    assert rows == 799
    for i in range(8):
        line = root.find(f".//*[@id='axes_0.lines_{i}']/{NS}path")
        band = root.find(f".//*[@id='axes_0.fill_{i}']/{NS}path")
        line_xy = NUMBER.findall(line.attrib["d"])
        band_xy = NUMBER.findall(band.attrib["d"])
        assert len(line_xy) == 2 * rows
        assert line_xy == band_xy[2 : 2 + 2 * rows]

    symbols = root.find(".//*[@id='axes_0.lines_9']")
    assert len(symbols.findall(".//{*}use")) == 267
    assert "Intensity (a.u.)" in "".join(root.itertext())
    saved = post_origin_copy(
        client, asset["id"], panel, chart=panel["chart"], patches=edits, render=hot
    )
    assert saved.status_code == 201, saved.get_json()
    info = saved.get_json()
    reopened = client.post(
        "/api/assets/import?name=edited.opju",
        data=read_origin_copy(info),
    )
    assert reopened.status_code == 201, reopened.get_json()
    asset = reopened.get_json()
    restored = asset["imported_chart"]
    cold = restored["chart"]["model"]
    assert cold["dataset"] == panel["chart"]["model"]["dataset"]
    replay = ET.fromstring(
        _render(client, restored["chart"], restored["overrides"], file=asset["id"])["svg"]
    )
    fixture = Path(__file__).parent / "fixtures/origin/originlab/xps-outline-viewer.csv.gz"
    with gzip.open(fixture, "rt", encoding="ascii", newline="") as stream:
        reference = csv.DictReader(stream)
        for i in range(8):
            trace = replay.find(f".//*[@id='axes_0.lines_{i}']/{NS}path")
            values = iter(map(float, NUMBER.findall(trace.attrib["d"])))
            for row, (x, y) in enumerate(zip(values, values, strict=True), 1):
                point = next(reference)
                assert (int(point["peak"]), int(point["row"])) == (i + 1, row)
                assert x == pytest.approx(int(point["x_600th_in"]) * 0.12, abs=0.06001)
                assert y == pytest.approx(int(point["y_600th_in"]) * 0.12, abs=0.06001)
        assert next(reference, None) is None
    plots = {s["id"]: s for s in cold["series"]}
    assert plots["band1"]["style"]["facecolor"] == "#DC1155"
    assert plots["plot2"]["style"]["color"] == "#089D76"
    assert plots["plot10"]["style"]["markerfacecolor"] == "#77BBCC"


def test_camera_orbit_paints_nearer_columns_over_hidden_connector_slots(project):
    import json

    client, _ = project
    fixtures = Path(__file__).parent / "fixtures/origin/originlab"
    raw = (fixtures / "3DCylinder.opju").read_bytes()
    asset = client.post("/api/assets/import?name=Cylinders.opju", data=raw).get_json()
    panel = asset["imported_chart"]
    edits = [*panel["overrides"], dict(gid="axes_0", prop="azim", value=95)]
    page = _preview_on_white(client, asset["id"], panel["chart"], edits, width=1200)
    witnesses = json.loads((fixtures / "grouped-cylinders-viewer.json").read_text())["orbit_ink"]
    for pixel in witnesses:
        x, y = pixel["page_fraction"]
        actual = page.getpixel((round(x * page.width), round(y * page.height)))
        assert actual == pytest.approx(pixel["rgb"], abs=25)


def test_inline_spatial_legend_keeps_its_anchor_and_other_worksheet_links(project):
    client, _ = project
    raw = (Path(__file__).parent / "fixtures/origin/originlab/3DCylinder.opju").read_bytes()
    asset = client.post("/api/assets/import?name=Treatments.opju", data=raw).get_json()
    panel = asset["imported_chart"]
    edits = [
        *panel["overrides"],
        dict(gid="axes_0.legend.texts_2", prop="text", value="Dose B"),
        dict(gid="axes_0.legend", prop="fontsize", value=21),
        dict(gid="axes_0.legend", prop="loc_frac", value=[0.12, 0.23]),
    ]
    hot = _render(client, panel["chart"], edits, file=asset["id"])
    result = post_origin_copy(
        client, asset["id"], panel, chart=panel["chart"], patches=edits, render=hot
    )
    assert result.status_code == 201, result.get_json()
    receipt = result.get_json()
    saved = read_origin_copy(receipt)
    fresh = client.post("/api/assets/import?name=Reopened.opju", data=saved).get_json()
    cold = fresh["imported_chart"]
    entries = cold["chart"]["binding"]["legend"][0]["entries"]
    assert [e.get("worksheet_label", {}).get("column") for e in entries] == [
        "Book2_B",
        "Book2_C",
        None,
        "Book2_E",
    ]
    assert entries[2]["label"] == "Dose B" and entries[2]["series"] == "plot3"
    rendered = _render(client, cold["chart"], cold["overrides"], file=fresh["id"])
    assert _element(rendered, "axes_0.legend")["bbox"] == pytest.approx(
        _element(hot, "axes_0.legend")["bbox"], abs=1e-6
    )


def test_origin_inherited_tick_and_legend_fonts_can_be_set_independently(project):
    client, _ = project
    raw = (Path(__file__).parent / "fixtures/origin/originlab/XXXYPlots.opju").read_bytes()
    asset = client.post("/api/assets/import?name=XXXY.opju", data=raw).get_json()
    panel = asset["imported_chart"]
    rows = panel["chart"]["binding"]["legend"][0]["entries"]
    legend_ids = [f"axes_0.legend.texts_{row['index']}" for row in rows]
    assert len(rows) == 3

    # The imported fonts include both the inherited X label and ticks.
    # Exercise a real change in each direction while keeping the X title untouched.
    def families(panel):
        return {p["gid"]: p["value"] for p in panel["overrides"] if p["prop"] == "fontfamily"}

    expected = dict.fromkeys([*legend_ids, "axes_0.xlabel", "axes_0.xticks"], "Arial")
    assert families(panel) == expected
    for tick, legend in (("Arial", "Times New Roman"), ("Times New Roman", "Arial")):
        targets = {"axes_0.xticks": tick, **dict.fromkeys(legend_ids, legend)}
        edits = panel["overrides"] + [
            dict(gid=gid, prop="fontfamily", value=face) for gid, face in targets.items()
        ]
        hot = _render(client, panel["chart"], edits, file=asset["id"])
        response = post_origin_copy(
            client, asset["id"], panel, chart=panel["chart"], patches=edits, render=hot
        )
        assert response.status_code == 201, response.get_json()
        result = response.get_json()
        saved = read_origin_copy(result)
        asset = client.post("/api/assets/import?name=copy.opju", data=saved).get_json()
        cold = asset["imported_chart"]
        assert families(cold) == expected | targets
        assert cold["chart"]["model"]["dataset"] == panel["chart"]["model"]["dataset"]
        assert cold["chart"]["binding"]["legend"][0]["entries"] == rows
        assert (
            _render(client, cold["chart"], cold["overrides"], file=asset["id"])["svg"] == hot["svg"]
        )
        panel = cold


@pytest.mark.parametrize(
    ("window", "levels"),
    [
        (None, [0, 0, 2217.01, 2217.01, 3954.36, 3954.36]),
        ([950, 1090], [0, 0, 585.715, 585.715, 1038.93, 1038.93]),
    ],
)
def test_grouped_spectrum_peak_edit_moves_whole_groups_and_saves_native_baselines(
    project, window, levels
):

    client, _ = project
    source = (Path(__file__).parent / "fixtures/origin/originlab/gStackedLines.opju").read_bytes()

    upload = partial(import_origin_page, client, "spectra.opju")

    asset, page = upload(source)
    chart = page["chart"]
    spec = {"gap_fraction": 0.5, "group_starts": [0, 2, 4]}
    assert chart["model"]["axes"][0]["y_stack"] == spec
    rows = copy.deepcopy(chart["model"]["dataset"]["columns"])
    assert rows["Book1_B"][270] == 1120.37
    rows["Book1_B"][270] = 1470.37
    table = worksheet_tsv(rows)
    bound = post_origin_binding(client, asset, chart, dataset_text=table)
    assert bound.status_code == 200, bound.get_json()
    current = bound.get_json()
    edits = [
        *page["overrides"],
        dict(gid="axes_0.lines_2", prop="linewidth", value=2.5),
        dict(gid="axes_0.lines_2", prop="color", value="#17824B"),
    ]
    if window:
        # Exclude the edited peak without removing it from the worksheet.
        edits.append(dict(gid="axes_0", prop="xlim", value=window))
    hot = _render(client, current, edits, file=asset)
    reply = post_origin_copy(client, asset, page, chart=current, patches=edits, render=hot)
    assert reply.status_code == 201, reply.get_json()
    result = reply.get_json()
    raw = read_origin_copy(result)
    (_, _, (start,), end), *_ = originchart.select_page(raw, None)
    assert [
        struct.unpack_from("<d", r, 458)[0] for r, *_ in opju.plot_headers(raw, start, end)
    ] == pytest.approx(levels)
    fresh, cold = upload(raw)
    assert cold["chart"]["model"]["axes"][0]["y_stack"] == spec
    assert cold["chart"]["model"]["dataset"]["columns"] == rows
    replay = _render(client, cold["chart"], cold["overrides"], file=fresh)
    assert hot["svg"] == replay["svg"]
    for i in range(6):
        color = "#17824B" if i % 2 == 0 else "#1A6FDF"
        trace = _values(_element(replay, f"axes_0.lines_{i}"))
        assert trace["linewidth"] == 2.5
        assert trace["color"].upper() == color
        assert _values(_element(replay, f"axes_0.texts_{i}"))["color"].upper() == color


def test_xrd_native_copy_preserves_the_label_formula_and_updates_only_its_worksheet_owner(project):
    from tavotto.engine import opju, originchart, originplotlabel

    client, _ = project
    source = (Path(__file__).parent / "fixtures/origin/originlab/xrdpdf.opju").read_bytes()
    reply = client.post("/api/assets/import?name=xrd.opju", data=source)
    assert reply.status_code == 201, reply.get_json()
    asset = reply.get_json()
    page = asset["imported_chart"]
    edits = [
        *page["overrides"],
        dict(gid="axes_1", prop="xlim", value=[6, 82]),
        dict(gid="axes_0", prop="xlim", value=[8, 84]),
        dict(gid="axes_1.texts_0", prop="text", value="C reference"),
    ]
    hot = _render(client, page["chart"], edits, file=asset["id"])
    saved = post_origin_copy(
        client, asset["id"], page, chart=page["chart"], patches=edits, render=hot
    )
    assert saved.status_code == 201, saved.get_json()
    result = saved.get_json()
    updated = read_origin_copy(result)

    def native_fields(raw):
        (_, _, anchors, stop), _, records, _ = originchart.select_page(raw, None)
        formulas = [
            originplotlabel.end_expression(raw, end, stop).text
            for _, _, end in opju.plot_headers(raw, anchors[1], stop)
        ]
        labels = {
            key: opju.worksheet_labels(raw, r.labels) for key, r in records.items() if r.labels
        }
        ranges = [struct.unpack_from("<dd", opju.sparse(raw, at, 31), 15) for at in anchors]
        return formulas, labels, ranges

    formulas, labels, _ = native_fields(source)
    rewritten, new_labels, ranges = native_fields(updated)
    assert rewritten == formulas == ["%(?)"] * 3
    labels["Book1_B@2"] = (*labels["Book1_B@2"][:3], "C reference")
    assert new_labels == labels
    assert ranges == [(8, 84), (8, 84)]


def test_xrd_left_title_drag_and_font_size_reopen_on_the_native_offset_grid(project):
    client, project_dir = project
    source = (Path(__file__).parent / "fixtures/origin/originlab/xrdpdf.opju").read_bytes()

    upload = partial(import_origin_page, client, "xrd-title.opju")

    def title_xy(render):
        element = ET.fromstring(render["svg"]).find(f".//*[@id='{gid}']/{NS}text")
        return [float(element.attrib[key]) for key in ("x", "y")]

    gid = "axes_0.ylabel"
    asset_id, page = upload(source)
    first = _render(client, page["chart"], page["overrides"], file=asset_id)
    # Baseline midpoint in page points measured from Origin Viewer's graph EMF.
    assert title_xy(first) == pytest.approx([84.60, 268.26], abs=1.1)
    assert page["chart"]["model"]["axes"][0]["left_ylabel_layout"]["offset_pt"] == pytest.approx(
        [-12.96, 89.784]
    )
    edits = [
        *page["overrides"],
        dict(gid=gid, prop="fontsize", value=33),
        dict(gid=gid, prop="pos_frac", value=[0.145, 0.37]),
    ]

    def save():
        hot = _render(client, page["chart"], edits, file=asset_id)
        response = post_origin_copy(
            client, asset_id, page, chart=page["chart"], patches=edits, render=hot
        )
        return response, hot

    reply, _ = save()
    assert reply.status_code == 409 and reply.get_json()["code"] == "origin_copy_title_position"
    assert not list(project_dir.rglob("*-edited.opju"))
    (proposal,) = reply.get_json()["params"]["patches"]
    assert (proposal["gid"], proposal["prop"]) == (gid, "pos_frac")
    edits.append(proposal)
    reply, hot = save()
    assert reply.status_code == 201, reply.get_json()
    result = reply.get_json()
    fresh, reopened = upload(read_origin_copy(result))
    assert reopened["chart"]["model"]["dataset"] == page["chart"]["model"]["dataset"]
    assert reopened["chart"]["model"]["axes"][0]["left_ylabel_layout"][
        "offset_pt"
    ] == pytest.approx([9.072, 37.410])
    cold = _render(client, reopened["chart"], reopened["overrides"], file=fresh)
    assert title_xy(cold) == pytest.approx(title_xy(hot), abs=1e-6)
    assert title_xy(cold) == pytest.approx([104.52, 216.00], abs=1.1)
    assert _values(_element(cold, gid))["fontsize"] == 33


def test_spatial_title_upgrade_then_two_native_saves(project, monkeypatch):

    client, _ = project
    raw = (Path(__file__).parent / "fixtures/origin/originlab/3DXRDBW.opju").read_bytes()

    upload = partial(import_origin_page, client, "Spatial.opju")

    def save(file, panel, patches):
        render = _render(client, panel["chart"], patches, file=file)
        return post_origin_copy(
            client, file, panel, chart=panel["chart"], patches=patches, render=render
        )

    with monkeypatch.context() as old:
        importer = originchart.import_selected_page
        old.setattr(
            originchart,
            "import_selected_page",
            lambda *args, **kw: importer(*args, **{**kw, "native_spatial_titles": False}),
        )
        file, panel = upload(raw)
    first = [*panel["overrides"], dict(gid="axes_0", prop="azim", value=65.0)]
    proposal = save(file, panel, first)
    assert proposal.status_code == 409, proposal.get_json()
    error = proposal.get_json()
    assert error["code"] == "origin_copy_axis_layout", error
    upgrades = error["params"]["axes"]["axis"]
    assert set(upgrades) == {"spatial_titles"}
    panel["chart"]["model"]["axes"][0].update(upgrades)
    for word, color, weight, style in (
        ("Intensity <A> & B", "#3078AF", "bold", "italic"),
        ("Counts ]]> Δ", "#000000", "normal", "normal"),
    ):
        edits = [
            *first,
            dict(gid="axes_0.texts_1", prop="text", value=word),
            dict(gid="axes_0.texts_1", prop="fontsize", value=18),
            dict(gid="axes_0.texts_1", prop="color", value=color),
            dict(gid="axes_0.texts_1", prop="weight", value=weight),
            dict(gid="axes_0.texts_1", prop="style", value=style),
            dict(gid="axes_0.texts_1", prop="pos_frac", value=[0.17, 0.44]),
        ]
        response = save(file, panel, edits)
        assert response.status_code == 201, response.get_json()
        info = response.get_json()
        file, panel = upload(read_origin_copy(info))
        axis = panel["chart"]["model"]["axes"][0]
        assert axis["depth_projection"]["camera"]["view"]["azim"] == 65.0
        assert axis["spatial_titles"][1]["text"] == word
        assert axis["spatial_titles"][1]["fontsize"] == 18
        assert axis["spatial_titles"][1]["offset_em"] != [0, 0]
        first = panel["overrides"]
        cold = _render(client, panel["chart"], first, file=file)
        title = _element(cold, "axes_0.texts_1")
        assert title["anchor"] == pytest.approx([0.17, 0.44])
        assert _values(title)["color"].lower() == color.lower()
        assert (_values(title)["weight"], _values(title)["style"]) == (weight, style)
