"""Worksheet radar geometry and inks from the Windows Origin Viewer Copy Page output."""

import json
import math
from functools import partial
from pathlib import Path
from xml.etree import ElementTree as ET

import pytest

from support.origin_http import (
    import_origin_page,
    post_origin_binding,
    post_origin_copy,
    read_origin_copy,
    worksheet_tsv,
)
from tavotto.engine import opju, originchart, originworksheet, originwrite
from test_chart_native_api import NS, NUMBER, _render, project as _native_project

project = _native_project
FIXTURES = Path(__file__).parent / "fixtures/origin/originlab"


def _viewer_page(svg, reference):
    page = ET.fromstring(svg)
    for i, paint in enumerate(reference["paints"][:-1]):
        polygon = page.find(f".//*[@id='axes_0.fill_{i}']")
        path = polygon.find(".//" + NS + "path")
        use = polygon.find(".//" + NS + "use")
        ink = path if use is None else use
        css = dict(pair.strip().split(": ", 1) for pair in ink.get("style").split(";"))
        if "outline_path_counts" in reference:
            # Viewer emits distinct straight runs for these dashed outlines.
            # Its sole legend key repeats the first polygon's ink.
            assert ("stroke-dasharray" in css) == (reference["outline_path_counts"][i] > 2)
        assert css["stroke"] == paint["stroke"]
        assert css["fill"] == paint["fill"]
        assert round(float(css["fill-opacity"]) * 255) == paint["opacity"]
        assert abs(float(css["stroke-width"]) - paint["pen_units"] * 0.12) <= 0.061
        xy = list(map(float, NUMBER.findall(path.get("d"))))
        points = list(zip(xy[::2], xy[1::2], strict=True))
        if points[-1] == points[0]:
            points.pop()
        x0, y0 = (float(ink.get(k, 0)) for k in ("x", "y"))
        native = paint["vertices_600dpi"]
        if native[-1] == native[0]:
            native = native[:-1]
        for (x, y), (u, v) in zip(points, native, strict=True):
            assert math.dist((x + x0, y + y0), (u * 0.12, v * 0.12)) < 0.10
    key = reference["paints"][-1]
    swatch = next(
        e
        for e in page.find(".//*[@id='axes_0.legend']").iter(NS + "path")
        if f"stroke: {key['stroke']}" in e.get("style", "")
    )
    assert f"fill: {key['fill']}" in swatch.get("style")
    assert "fill-opacity: 0.298039" in swatch.get("style")
    xy = list(map(float, NUMBER.findall(swatch.get("d"))))
    width, height = max(xy[::2]) - min(xy[::2]), max(xy[1::2]) - min(xy[1::2])
    native_xy = key["vertices_600dpi"]
    for i, measured in enumerate((width, height)):
        extent = max(v[i] for v in native_xy) - min(v[i] for v in native_xy)
        assert abs(measured - extent * 0.12) < 5.2
    labels = [
        t.text
        for group in ("xaxis", "yaxis", "legend")
        for t in page.find(f".//*[@id='axes_0.{group}']").iter(NS + "text")
    ]
    assert labels == [s for s in reference["labels"] if s.strip()]


@pytest.mark.parametrize("case", ["worksheet", "inner", "style", "pen"])
def test_edit_radar_and_reopen_native_copy(project, case):
    client, _ = project
    reference = json.loads((FIXTURES / "circular-radar-viewer.json").read_text())

    def upload(name, raw):
        return import_origin_page(client, name + ".opju", raw)

    def png(file, chart, patches):
        response = client.post(
            "/api/engine/preview_png", json=dict(id=file, chart=chart, patches=patches, w=600)
        )
        assert response.status_code == 200
        return response.data

    raw = (FIXTURES / "CircularRadar.opju").read_bytes()
    asset, original = upload("radar", raw)
    chart, patches = original["chart"], original["overrides"]
    model = chart["model"]
    assert original["omissions"] == []
    assert model["axes"][0]["polar"]["spoke_column"] == "Book1_A"
    assert [(s["kind"], s["x"], s["y"]) for s in model["series"]] == [
        ("region", "Book1_A", "Book1_" + letter) for letter in "BCD"
    ]
    assert all(s["region"] == {"shape": "radar_polygon"} for s in model["series"])
    _viewer_page(_render(client, chart, patches, file=asset)["svg"], reference["original"])
    if case in ("style", "pen"):
        # The native group shares its pen even when the edited member is the third one.
        # An explicit brush on the second member leaves the automatic tints on the others.
        patches = [
            *patches,
            dict(gid="axes_0.fill_0", prop="edgecolor", value="#007877"),
            dict(gid="axes_0.fill_2", prop="linewidth", value=3.5),
            dict(gid="axes_0.fill_1", prop="facecolor", value="#D5A523"),
            dict(gid="axes_0", prop="ylim", value=[1, 12]),
        ]
        if case == "pen":
            patches.append(dict(gid="axes_0.fill_2", prop="linestyle", value="--"))
    else:
        columns = {k: list(values) for k, values in model["dataset"]["columns"].items()}
        columns["Book1_B"][0] = 1.5 if case == "inner" else 6.5
        if case == "worksheet":
            columns["Book1_A"][2] = "New spoke"
        table = worksheet_tsv(columns)
        response = post_origin_binding(client, asset, chart, dataset_text=table)
        assert response.status_code == 200, response.get_json()
        chart = response.get_json()

    hot = _render(client, chart, patches, file=asset)
    _viewer_page(hot["svg"], reference[case])
    response = post_origin_copy(client, asset, original, chart=chart, patches=patches, render=hot)
    assert response.status_code == 201, response.get_json()
    copy = response.get_json()
    saved = read_origin_copy(copy)
    cold_asset, cold = upload("reopened", saved)
    assert raw != saved
    assert cold["chart"]["model"]["dataset"] == chart["model"]["dataset"]
    assert png(cold_asset, cold["chart"], cold["overrides"]) == png(asset, chart, patches)
    _viewer_page(
        _render(client, cold["chart"], cold["overrides"], file=cold_asset)["svg"], reference[case]
    )


def test_radial_rings_follow_viewer_range_changes():
    from matplotlib.figure import Figure

    from tavotto.engine import chartpolar

    reference = json.loads((FIXTURES / "circular-radar-viewer.json").read_text())
    fig = Figure()
    ax = fig.add_subplot(axes_class=chartpolar.WorksheetPolarAxes)
    chartpolar.configure(
        ax,
        dict(spoke_column="category", radial_step=1, label_angle_deg=90),
        {"category": ["a", "b", "c"]},
    )
    for case in reference["ranges"]:
        lo, hi = case["limits"]
        ax.set_ylim(lo, hi)
        ticks = [v for v in ax.get_yticks() if lo - 1e-10 <= v <= hi + 1e-10]
        assert ticks == pytest.approx([float(label) for label in case["labels"]])


def test_radar_clipped_to_two_spokes_keeps_the_connecting_outline(project):
    client, _ = project
    source = (FIXTURES / "CircularRadar.opju").read_bytes()
    response = client.post("/api/assets/import?name=radar.opju", data=source)
    assert response.status_code == 201, response.get_json()
    asset = response.get_json()
    page = asset["imported_chart"]
    reference = json.loads((FIXTURES / "circular-radar-viewer.json").read_text())
    for case in (r for r in reference["ranges"] if "segments" in r):
        patches = [*page["overrides"], dict(gid="axes_0", prop="ylim", value=case["limits"])]
        svg = ET.fromstring(_render(client, page["chart"], patches, file=asset["id"])["svg"])
        measured = {}
        for paint in range(3):
            element = svg.find(f".//*[@id='axes_0.fill_{paint}']")
            path = element.find(".//" + NS + "path") if element is not None else None
            if path is None:
                continue
            use = element.find(".//" + NS + "use")
            ink = path if use is None else use
            css = dict(pair.strip().split(": ", 1) for pair in ink.get("style").split(";"))
            coords = list(map(float, NUMBER.findall(path.get("d"))))
            x0, y0 = (float(ink.get(k, 0)) for k in ("x", "y"))
            measured[css["stroke"]] = sorted(
                {(x + x0, y + y0) for x, y in zip(coords[::2], coords[1::2], strict=True)}
            )
        assert measured.keys() == case["segments"].keys()
        for color, segment in case["segments"].items():
            for pt, (u, v) in zip(measured[color], sorted(segment), strict=True):
                assert math.dist(pt, (0.12 * u, 0.12 * v)) < 0.10


def test_resize_radar_worksheet_and_reopen_successive_origin_copies(project):

    client, _ = project
    reference = json.loads((FIXTURES / "circular-radar-viewer.json").read_text())["resized"]
    original = (FIXTURES / "CircularRadar.opju").read_bytes()

    def upload(name, data):
        return import_origin_page(client, name + ".opju", data)

    asset, page = upload("radar", original)
    for count in (6, 4, 34, 3):
        chart = page["chart"]
        columns = chart["model"]["dataset"]["columns"]
        keys = list(columns)
        rows = [list(row) for row in zip(*columns.values(), strict=True)]
        edits = page["overrides"]
        if count == 6:
            rows[2][keys.index("Book1_A")] = "petal"
            extra = dict(Book1_A="006", Book1_B=6.75, Book1_C=7.5, Book1_D=5.25)
            rows.append([extra[k] for k in keys])
            edits = [
                *edits,
                dict(gid="axes_0.fill_2", prop="linewidth", value=2.5),
                dict(gid="axes_0", prop="ylim", value=[2, 11]),
            ]
        elif count == 4:
            rows = [rows[i] for i in (0, 2, 4, 5)]
        elif count == 3:
            rows = [rows[i] for i in (0, 3, 21)]
        else:
            # Cross both original allocations (30 and 32). Duplicate names still
            # represent distinct spokes, with an independent value in each row.
            for i in range(len(rows), count):
                label = "row " + str(i + 1) if i % 4 else "petal"
                rows.append(
                    [
                        label if k == "Book1_A" else 4.5 + ((i + ord(k[-1])) % 17) * 0.25
                        for k in keys
                    ]
                )
        response = post_origin_binding(
            client,
            asset,
            chart,
            dataset_text="\n".join("\t".join(map(str, row)) for row in [keys, *rows]),
        )
        assert response.status_code == 200, response.get_json()
        chart = response.get_json()
        hot = _render(client, chart, edits, file=asset)
        _viewer_page(hot["svg"], reference[str(count)])
        response = post_origin_copy(client, asset, page, chart=chart, patches=edits, render=hot)
        assert response.status_code == 201, response.get_json()
        dest = response.get_json()
        saved = read_origin_copy(dest)
        records = opju.read_graphs(saved)[2]
        assert all(records[key].used == count and records[key].rows >= count for key in keys)
        asset, page = upload(f"round{count}", saved)
        assert page["chart"]["model"]["dataset"]["columns"] == dict(
            zip(keys, map(list, zip(*rows, strict=True)), strict=True)
        )
        _viewer_page(
            _render(client, page["chart"], page["overrides"], file=asset)["svg"],
            reference[str(count)],
        )
    assert (FIXTURES / "CircularRadar.opju").read_bytes() == original


def test_radar_cannot_claim_a_populated_spare_label_cell():
    from copy import deepcopy

    from tavotto.engine import opju, originchart, originstrings, originworksheet, originwrite

    raw = (FIXTURES / "CircularRadar.opju").read_bytes()
    engine = dict(matplotlib="m", numpy="n", tavotto="t")
    record = opju.read_graphs(raw)[2]["Book1_A"]
    pool = originstrings.read(raw, record, limit=opju.MAX_JSON_NODES)
    # Store 'a' in the first reserve cell without extending the displayed worksheet.
    hidden = originworksheet._rewrite_column(raw, record, {5: 1}, strings=pool.strings)
    source = originwrite._assemble(raw, dict([hidden]))
    layout = {}
    _, page, _, _ = originchart.import_page(source, engine, fields={}, layout=layout)
    before = page["model"]["dataset"]
    after = deepcopy(before)
    for key, values in after["columns"].items():
        values.append("new" if key == "Book1_A" else 6)
    with pytest.raises(opju.OriginFormatError, match="overwrite an unplotted worksheet value"):
        originworksheet.plan(source, before, after, layout)


def test_spoke_resize_preserves_automatic_and_preallocated_plot_ranges():
    import struct
    from copy import deepcopy

    raw = (FIXTURES / "CircularRadar.opju").read_bytes()
    engine = dict(matplotlib="m", numpy="n", tavotto="t")

    def plots(source):
        (_, _, [layer], end), *_ = originchart.select_page(source, "Graph1")
        return list(opju.plot_headers(source, layer, end))

    changes = {}
    for (_, start, _), end in zip(plots(raw), (0, 40, 5), strict=True):
        originwrite.replace_header_fields(
            raw,
            changes,
            opju.record_frame(raw, start),
            [(11, struct.pack("<I", 5), struct.pack("<I", end))],
        )
    source = originwrite._assemble(raw, changes)
    for size in (4, 6):
        layout = {}
        _, page, _, _ = originchart.import_page(source, engine, fields={}, layout=layout)
        before = page["model"]["dataset"]
        after = deepcopy(before)
        for key, col in after["columns"].items():
            after["columns"][key] = (col + (["six"] if key == "Book1_A" else [6]) * size)[:size]
        source = originwrite._assemble(
            source, originworksheet.changes(source, before, after, layout)
        )
        assert [struct.unpack_from("<I", head, 11)[0] for head, _, _ in plots(source)] == [
            0,
            40,
            size,
        ]
        assert originchart.import_page(source, engine)[1]["model"]["dataset"] == after


def _ruler_geometry(svg, native):
    """Viewer 10.4 Copy Page reports pen paths and text origins in 600 dpi units."""
    page = ET.fromstring(svg)
    axis = page.find(".//*[@id='axes_0']")
    groups = {g.get("id").removeprefix("axes_0."): g for g in axis if g.get("id")}
    # A translucent polygon covers both the ruler and its numbers.
    for key in ("xaxis", "yaxis", "spine_top", "spine_left"):
        assert list(groups).index(key) < list(groups).index("fill_0")

    def points(path):
        return list(map(float, NUMBER.findall(path.get("d"))))

    def pen(el, expected):
        width, ink = expected
        style = dict(pair.strip().split(": ", 1) for pair in el.get("style").split(";"))
        assert style["stroke"] == "#" + ink
        assert float(style.get("stroke-width", 1)) == pytest.approx(width * 0.12, abs=0.061)

    def check(actual, unit_values):
        assert actual == pytest.approx([v * 0.12 for v in unit_values], abs=0.18)

    anchors = []
    for name, key, spine, ink in (
        ("xaxis", "angular", "spine_top", "rim_pen"),
        ("yaxis", "radial", "spine_left", "ruler_pen"),
    ):
        group = groups[name]
        pen(groups[spine].find(".//" + NS + "path"), native[ink])
        for use, segment in zip(group.iter(NS + "use"), native[key], strict=True):
            pen(use, native[ink])
            ref = use.get("{http://www.w3.org/1999/xlink}href")[1:]
            dx, dy, u, v = points(group.find(f".//*[@id='{ref}']"))
            x, y = float(use.get("x")), float(use.get("y"))
            check([x + dx, y + dy, x + u, y + v], segment)
        anchors.extend(
            [float(text.get("x")), float(text.get("y"))] for text in group.iter(NS + "text")
        )
    for pos, expected in zip(anchors, native["anchors"], strict=True):
        check(pos, expected)
    check(points(groups["spine_left"].find(".//" + NS + "path")), native["ruler"])
    # The two producers traverse each circle from opposite ends of the diameter.
    rings = [p for p in groups["yaxis"].iter(NS + "path") if "C" in p.get("d")]
    rings.append(groups["spine_top"].find(".//" + NS + "path"))
    for ring, (left, y) in zip(rings, native["ring_starts"], strict=True):
        check(points(ring)[:2], [2 * native["ruler"][0] - left, y])


@pytest.mark.parametrize("case", ["Base", "Shift", "Offset", "Pen"])
def test_radar_ruler_pens_and_label_offsets_follow_viewer(project, case):

    client, _ = project
    raw = (FIXTURES / "CircularRadar.opju").read_bytes()
    native = json.loads((FIXTURES / "circular-radar-rulers.json").read_text())[case]
    if case in ("Shift", "Offset"):
        # Each label row owns two independent signed displacements.
        _, _, starts, stop = originchart.select_page(raw, "Graph1")[0]
        frames = opju.axis_format_frames(raw, starts[0], stop)
        changes = originwrite.ProjectEdits()
        for index in (4, 8):
            key, begin, end = frames[index]
            pos, offset = (56, b"\x06") if case == "Shift" else (55, b"\x1e\x00")
            old = opju.sparse(raw[begin:end], 0, 57)[pos : pos + len(offset)]
            originwrite.replace_header_fields(
                raw, changes.records, (key, end), [(pos, old, offset)]
            )
        raw = changes.apply(raw)
    upload = client.post("/api/assets/import?name=rulers.opju", data=raw)
    assert upload.status_code == 201, upload.json
    panel = upload.json["imported_chart"]
    edits = list(panel["overrides"])
    if case == "Pen":
        edits.extend(
            [
                dict(gid="axes_0.xticks", prop="direction", value="out"),
                dict(gid="axes_0.xticks", prop="length", value=12),
                dict(gid="axes_0.xticks", prop="width", value=2),
                dict(gid="axes_0", prop="spine_top_color", value="#154C65"),
                dict(gid="axes_0.yticks", prop="direction", value="in"),
                dict(gid="axes_0.yticks", prop="length", value=10),
                dict(gid="axes_0", prop="spine_left_linewidth", value=2.5),
                dict(gid="axes_0.yticks", prop="mark_color", value="#CA614B"),
            ]
        )
    hot = _render(client, panel["chart"], edits, file=upload.json["id"])
    _ruler_geometry(hot["svg"], native)
    if case != "Pen":
        return
    result = post_origin_copy(
        client, upload.json["id"], panel, chart=panel["chart"], patches=edits, render=hot
    )
    assert result.status_code == 201, result.json
    saved = read_origin_copy(result.json)
    cold = client.post("/api/assets/import?name=reopen.opju", data=saved)
    assert cold.status_code == 201, cold.json
    recovered = cold.json["imported_chart"]
    assert recovered["chart"]["model"]["dataset"] == panel["chart"]["model"]["dataset"]
    svg = _render(client, recovered["chart"], recovered["overrides"], file=cold.json["id"])["svg"]
    _ruler_geometry(svg, native)
    assert svg == hot["svg"]


def test_unknown_radar_reference_keeps_diagnostic():

    raw = (FIXTURES / "CircularRadar.opju").read_bytes()
    (_, _, [start], stop), *_ = originchart.select_page(raw, "Graph1")
    obj = opju.layer_axis_object(raw, start, stop, b"\x19_polar_object\x05\x01")
    marker = b"\x01\xff\x12\x02\x01\0"
    body = obj[-1].replace(marker, b"\x01\xff\x12\x04\x01\0", 1)
    assert body != obj[-1]
    change = opju.replace_axis_object(raw, *obj[:4], body)
    changed = originwrite._assemble(raw, dict([change]))
    _, _, _, diagnostics = originchart.import_page(
        changed, dict(tavotto="t", matplotlib="m", numpy="n")
    )
    assert "reference_lines" in diagnostics


def test_archived_radar_offers_ruler_preview_with_existing_edits(project, monkeypatch):

    client, _ = project
    raw = (FIXTURES / "CircularRadar.opju").read_bytes()
    reader = originchart.import_selected_page

    def historical(*args, **kwargs):
        return reader(*args, **{**kwargs, "native_angular_rim": False})

    url = "/api/assets/import?name=archive.opju"
    with monkeypatch.context() as old:
        old.setattr(originchart, "import_selected_page", historical)
        uploaded = client.post(url, data=raw)
    assert uploaded.status_code == 201, uploaded.json
    page = uploaded.json["imported_chart"]
    assert "rulers" not in page["chart"]["model"]["axes"][0]["polar"]
    patches = [*page["overrides"], dict(gid="axes_0.fill_1", prop="facecolor", value="#D5A523")]
    body = dict(
        id=uploaded.json["id"],
        chart=page["chart"],
        origin_source=page["origin_source"],
        patches=patches,
    )
    hot = _render(client, body["chart"], patches, file=body["id"])
    reply = client.post(
        "/api/assets/origin-copy", json={**body, "chart_revision": hot["chart_revision"]}
    )
    assert reply.status_code == 409 and reply.json["code"] == "origin_copy_axis_layout", reply.json
    upgrade = reply.json["params"]
    assert "rulers" in upgrade["chart"]["model"]["axes"][0]["polar"]
    assert upgrade["reset_legend_anchors"] == ["axes_0.legend"]
    patches = [
        p
        for p in patches
        if not (p["prop"] == "loc_frac" and p["gid"] in upgrade["reset_legend_anchors"])
    ]
    body.update(
        chart=upgrade["chart"],
        chart_source=upgrade["source"],
        patches=[*patches, *upgrade["patches"]],
    )
    preview = client.post("/api/engine/render", json={**body, "inline_svg": True})
    assert preview.status_code == 200, preview.json
    assert "fill: #d5a523" in preview.json["svg"]
    reply = client.post(
        "/api/assets/origin-copy", json={**body, "chart_revision": preview.json["chart_revision"]}
    )
    assert reply.status_code == 201, reply.json
    candidate = read_origin_copy(reply.json)
    cold = client.post(url, data=candidate)
    assert cold.status_code == 201, cold.json
    panel = cold.json["imported_chart"]
    assert (
        _render(client, panel["chart"], panel["overrides"], file=cold.json["id"])["svg"]
        == preview.json["svg"]
    )


def test_radar_range_interval_hidden_labels_and_mixed_pens_reopen(project):
    client, _ = project
    raw = (FIXTURES / "CircularRadar.opju").read_bytes()

    upload = partial(import_origin_page, client, "rings.opju")

    def edit(asset, panel, changes):
        patches = [
            *panel["overrides"],
            *(dict(gid="axes_0" + suffix, prop=prop, value=v) for suffix, prop, v in changes),
        ]
        preview = _render(client, panel["chart"], patches, file=asset)
        result = post_origin_copy(
            client, asset, panel, chart=panel["chart"], patches=patches, render=preview
        )
        assert result.status_code == 201, result.json
        data = read_origin_copy(result.json)
        fid, cold = upload(data)
        replay = _render(client, cold["chart"], cold["overrides"], file=fid)
        assert replay["svg"] == preview["svg"]
        return fid, cold, ET.fromstring(replay["svg"])

    def labels(svg):
        return [text.text for text in svg.find(".//*[@id='axes_0.yaxis']").iter(NS + "text")]

    asset, panel = upload(raw)
    asset, panel, svg = edit(
        asset,
        panel,
        [
            ("", "spine_color", "#228844"),
            (".yticks", "mark_color", "#332211"),
            ("", "spine_left_color", "#771155"),
            ("", "spine_linewidth", 1.6),
            (".xticks", "width", 3),
            (".yticks", "major_step", 1.5),
        ],
    )
    # Native Copy Page keeps the trailing zero when the increment is fractional.
    assert labels(svg) == ["3.0", "4.5", "6.0", "7.5", "9.0"]
    for dim, color in (("x", "#228844"), ("y", "#771155")):
        group = svg.find(f".//*[@id='axes_0.{dim}axis']")
        assert all("fill: " + color in t.get("style") for t in group.iter(NS + "text"))
    assert panel["chart"]["model"]["axes"][0]["tick_label_spines"] == {"x": "top", "y": "left"}
    asset, panel, svg = edit(
        asset,
        panel,
        [
            (".xticks", "visible", False),
            (".yticks", "visible", False),
            (".yticks", "major_mode", "auto"),
        ],
    )
    assert not labels(svg)
    assert len(list(svg.find(".//*[@id='axes_0.yaxis']").iter(NS + "use"))) == 8
    asset, panel, svg = edit(
        asset,
        panel,
        [
            (".xticks", "visible", True),
            (".yticks", "visible", True),
            (".yticks", "color", "#264683"),
            ("", "spine_left", False),
        ],
    )
    assert labels(svg) == list(map(str, range(3, 11)))
    assert svg.find(".//*[@id='axes_0.spine_left']") is None
    assert not list(svg.find(".//*[@id='axes_0.yaxis']").iter(NS + "use"))
    assert panel["chart"]["model"]["axes"][0]["tick_label_spines"] == {"x": "top"}
