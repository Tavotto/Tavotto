"""Compare worksheet-backed sectors with fresh Windows Origin Viewer Copy Page draws."""

import csv
import json
import re
import struct
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest

from support.origin_http import (
    noted_origin_copy,
    post_origin_binding,
    post_origin_copy,
    read_origin_copy,
)
from tavotto.engine import chartmodel, opju, originchart, originworksheet, originwrite
from test_chart_native_api import _preview_on_white, _render, project as _native_project

project = _native_project
FIXTURES = Path(__file__).parent / "fixtures/origin/originlab"


def _compare(svg, case):
    root = ET.fromstring(svg)
    assert list(map(float, root.get("viewBox").split())) == pytest.approx([0, 0, 771.84, 590.76])
    reference = json.loads((FIXTURES / "pie-viewer.json").read_text())[case]
    groups = [el for el in root.iter() if re.fullmatch(r"axes_0\.patches_\d+", el.get("id", ""))]
    assert len(groups) == len(reference)
    for group in groups:
        path = group.find("{http://www.w3.org/2000/svg}path")
        ink = re.search(r"fill: (#[0-9a-f]{6})", path.get("style"))[1]
        points = list(map(float, re.findall(r"[-\d.]+", path.get("d"))))
        assert "stroke: #ffffff" in path.get("style")
        # Solid brushes can coincide. Match their actual first endpoint as well as
        # their ink, then check the other endpoint and center independently.
        [entry] = [
            item
            for item in reference
            if item["color"] == ink
            and points[:2] == pytest.approx([v * 0.12 for v in item["arc_start"]], abs=0.21)
        ]
        reference.remove(entry)
        for value, field in ((points[-4:-2], "arc_end"), (points[-2:], "center")):
            assert value == pytest.approx([v * 0.12 for v in entry[field]], abs=0.21)


def _import(c, raw, name, *, page="Graph2"):
    response = c.post("/api/assets/import", query_string={"name": name, "page": page}, data=raw)
    assert response.status_code == 201, response.get_json()
    return response.json["id"], response.json["imported_chart"]


@pytest.mark.parametrize(
    ("category", "brush", "case"),
    [("G6", 0, "Product"), ("010", 6, "GrownProduct"), ("G6", 0, "SolidProduct")],
)
def test_edit_category_weight_and_two_native_sector_brushes(project, category, brush, case):
    client, _ = project
    raw = (FIXTURES / "PieCat.opju").read_bytes()
    if case == "SolidProduct":
        raw = _plot_edits(raw, [(194, bytes.fromhex("22884401"))])
    fid, imported = _import(client, raw, "PieCat.opju")
    chart = imported["chart"]
    assert imported["omissions"] == []
    _compare(
        _render(client, chart, imported["overrides"], file=fid)["svg"],
        "ModeSolid" if case == "SolidProduct" else "PieCat",
    )
    sr = chart["model"]["series"][0]
    assert (sr["x"], sr["y"]) == ("Book1_A@3", "Book1_B@3")
    cols = chart["model"]["dataset"]["columns"]
    table = ["Book1_A@3\tBook1_B@3", f"{category}\t8"]
    table.extend(f"{x}\t{y}" for x, y in zip(cols[sr["x"]][1:], cols[sr["y"]][1:], strict=True))
    bound = post_origin_binding(client, fid, chart, dataset_text="\n".join(table))
    assert bound.status_code == 200, bound.get_json()
    assert bound.json["model"]["dataset"]["columns"][sr["x"]][0] == category
    edits = [
        dict(gid=f"axes_0.patches_{brush}", prop="facecolor", value="#913aad"),
        dict(gid="axes_0.patches_2", prop="facecolor", value="#55aabb"),
    ]
    hot = _render(client, bound.json, edits, file=fid)
    _compare(hot["svg"], case)
    saved = post_origin_copy(client, fid, imported, chart=bound.json, patches=edits, render=hot)
    assert saved.status_code == 201, saved.get_json()
    candidate = read_origin_copy(saved.json)
    cold_id, reopened = _import(client, candidate, "Reopened.opju")
    assert reopened["chart"]["model"]["dataset"] == bound.json["model"]["dataset"]
    _compare(_render(client, reopened["chart"], reopened["overrides"], file=cold_id)["svg"], case)

    # The plotted copy and the source sheet have separate native owners in the same book.
    def source_sheet_bytes(project):
        records = originchart.select_page(project, "Graph2")[2]
        return [project[records[k].start : records[k].end] for k in ("Book1_A", "Book1_B")]

    assert source_sheet_bytes(raw) == source_sheet_bytes(candidate)


@pytest.mark.parametrize(
    "case,edits",
    [
        ("Radius", [(154, struct.pack("<H", 180)), (160, struct.pack("<H", 50))]),
        ("Counter", [(146, bytes([0xA1]))]),
    ],
)
def test_native_sector_orientation_and_physical_radius(project, case, edits):
    client, _ = project
    raw = (FIXTURES / "PieCat.opju").read_bytes()
    candidate = _plot_edits(raw, edits)
    fid, imported = _import(client, candidate, f"{case}.opju")
    _compare(_render(client, imported["chart"], imported["overrides"], file=fid)["svg"], case)


def _plot_edits(raw, edits, *, page="Graph2", layer_index=0):
    (_, _, layers, end), *_ = originchart.select_page(raw, page)
    stop = layers[layer_index + 1] if layer_index + 1 < len(layers) else end
    _, at, stop = next(opju.plot_headers(raw, layers[layer_index], stop))
    frame = opju.record_frame(raw, at)
    packet = bytearray(raw[at:stop])
    for offset, value in edits:
        originwrite._replace_sparse(packet, offset, value, allow_resize=True)
    return originwrite._assemble(raw, {frame: b"\x80" + opju.encode_varint(len(packet)) + packet})


def _captions(svg):
    labels = {}
    for g in ET.fromstring(svg).iter():
        key = re.fullmatch(r"axes_0\.sector_label_(\d+)", g.get("id", ""))
        if key:
            labels[int(key[1])] = [
                (el.text, el.get("style", ""), el.get("transform", ""))
                for el in g.findall("{http://www.w3.org/2000/svg}text")
            ]
    return labels


def _compare_native_labels(svg, case):
    # The EMF reference records each line's left baseline in 600-dpi device
    # units. SVG can anchor a single line at its right edge or its center.
    root = ET.fromstring(svg)
    labels = {
        t.text: t
        for g in root.iter()
        if ".sector_label_" in g.get("id", "")
        for t in g.findall("{http://www.w3.org/2000/svg}text")
    }
    with (FIXTURES / "pie-label-viewer.tsv").open() as f:
        rows = [r for r in csv.DictReader(f, delimiter="\t") if r["case"] == case]
    assert rows
    for r in rows:
        el = labels[r["text"]]
        style = el.get("style")
        assert "#" + r["rgb"] in style
        assert float(re.search(r"font-size: ([0-9.]+)px", style)[1]) == pytest.approx(
            -int(r["gdi_height"]) * 0.12, abs=0.061
        )
        x = float(r["left"])
        if transform := re.fullmatch(r"translate\(([^)]+)\)", el.get("transform", "")):
            position = tuple(map(float, transform[1].split()))
        else:
            position = (float(el.get("x")), float(el.get("y")))
            if "text-anchor: end" in style:
                x += float(r["advance"])
            elif "text-anchor: middle" in style:
                x += float(r["advance"]) / 2
        assert position == pytest.approx((0.12 * x, 0.12 * float(r["baseline"])), abs=0.6)


def test_native_sector_labels_follow_rows_and_keep_individual_edits(project):
    c, _ = project
    raw = (FIXTURES / "PieCat.opju").read_bytes()
    fid, page = _import(c, raw, "Original.opju")
    chart = page["chart"]
    original_svg = _render(c, chart, [], file=fid)["svg"]
    _compare_native_labels(original_svg, "Original")
    baseline = _captions(original_svg)
    expected = {
        0: ("G1", "31.8%"),
        7: ("G2", "22.7%"),
        12: ("G3", "13.6%"),
        15: ("G4", "18.2%"),
        19: ("G5", "9.1%"),
        21: ("G6", "4.5%"),
    }
    assert {r: tuple(v[0] for v in lines) for r, lines in baseline.items()} == expected
    series = chart["model"]["series"][0]
    cols = chart["model"]["dataset"]["columns"]
    xs = ["010", *cols[series["x"]][1:]]
    ys = [8, *cols[series["y"]][1:]]
    table = [f"{series['x']}\t{series['y']}", *(f"{x}\t{y}" for x, y in zip(xs, ys, strict=True))]
    bound = post_origin_binding(c, fid, chart, dataset_text="\n".join(table))
    assert bound.status_code == 200, bound.json
    edits = [
        dict(gid="axes_0.sector_label_1", prop="text", value="New group\nworksheet row 2"),
        dict(gid="axes_0.sector_label_1", prop="fontsize", value=26),
        dict(gid="axes_0.sector_label_7", prop="text", value="Retained row 8"),
        dict(gid="axes_0.sector_label_7", prop="color", value="#b644a7"),
        dict(gid="axes_0.patches_0", prop="facecolor", value="#1818ad"),
    ]
    hot = _render(c, bound.json, edits, file=fid)
    _compare_native_labels(hot["svg"], "Edited")
    labels = _captions(hot["svg"])
    assert [s for s, _, _ in labels[0]] == ["010", "27.6%"]
    assert [s for s, _, _ in labels[1]] == ["New group", "worksheet row 2"]
    assert [s for s, _, _ in labels[7]] == ["Retained row 8"]
    assert "#1818ad" in labels[0][0][1] and "26px" in labels[1][0][1]
    assert "#b644a7" in labels[7][0][1]
    result = post_origin_copy(c, fid, page, chart=bound.json, patches=edits, render=hot)
    assert result.status_code == 201, result.json
    saved = read_origin_copy(result.json)
    sid, new = _import(c, saved, "Labels.opju")
    assert new["omissions"] == []
    assert _captions(_render(c, new["chart"], new["overrides"], file=sid)["svg"]) == labels
    rows = new["chart"]["model"]["series"][0]["pie"]["labels"]["rows"]
    assert rows == {
        "1": {"text": "New group\nworksheet row 2", "fontsize": 26},
        "7": {"text": "Retained row 8", "color": "#B644A7"},
    }
    # A custom caption can never be silently promoted to an executable expression.
    invalid = [dict(gid="axes_0.sector_label_7", prop="text", value="$(col(A)[i])")]
    snap = _render(c, new["chart"], invalid, file=sid)
    rejected = post_origin_copy(c, sid, new, chart=new["chart"], patches=invalid, render=snap)
    noted_origin_copy(rejected, ("axes_0.sector_label_7", "text", "unsupported"))


def test_first_native_caption_in_a_pie_with_only_a_plot_label_rule(project):
    client, _ = project
    raw = (FIXTURES / "PieCat.opju").read_bytes()
    (_, _, (layer,), stop), *_ = originchart.select_page(raw, "Graph2")
    locations = {}
    originchart._texts(raw, layer, stop, locations, {}, sector_labels=True)
    records = [spans for name, spans in locations.items() if name.startswith("PIE_")]
    assert len(records) == 6
    start, _ = opju.record_frame(raw, min(header[0] for _, header in records))
    end = max(word[1] for word, _ in records)
    # The final cached label in this fixture also owns one empty child.
    assert raw[end : end + 8] == bytes.fromhex("0a 02 01 00 0a 00 00 80")
    source = originwrite._assemble(raw, {(start, end + 7): b""})
    _, unknown = _import(client, _plot_edits(source, [(147, b"\x07")]), "UnknownRule.opju")
    assert unknown["omissions"] == ["unresolved_caption"]
    assert "labels" not in unknown["chart"]["model"]["series"][0]["pie"]
    fid, page = _import(client, source, "NoCache.opju")
    assert page["omissions"] == []
    original = _render(client, page["chart"], [], file=fid)["svg"]
    _compare_native_labels(original, "Original")
    edits = [
        dict(gid="axes_0.sector_label_0", prop=prop, value=value)
        for prop, value in [("text", "Fresh specimen"), ("fontsize", 26), ("color", "#b644a7")]
    ]
    hot = _render(client, page["chart"], edits, file=fid)
    saved = post_origin_copy(client, fid, page, chart=page["chart"], patches=edits, render=hot)
    assert saved.status_code == 201, saved.json
    candidate = read_origin_copy(saved.json)
    sid, reopened = _import(client, candidate, "FirstCaption.opju")
    assert reopened["omissions"] == []
    cold = _render(client, reopened["chart"], reopened["overrides"], file=sid)["svg"]
    _compare_native_labels(cold, "Fresh")
    assert _captions(cold) == _captions(hot["svg"])
    assert len(_captions(cold)) == 6
    assert reopened["chart"]["model"]["series"][0]["pie"]["labels"]["rows"] == {
        "0": {"text": "Fresh specimen", "fontsize": 26, "color": "#B644A7"}
    }


def test_archived_sector_ink_survives_previewing_new_labels(project, monkeypatch):
    client, _ = project
    raw = (FIXTURES / "PieCat.opju").read_bytes()
    read = originchart.import_selected_page

    def legacy(*args, **kwargs):
        source, chart, patches, omissions = read(*args, **kwargs)
        chart["model"]["series"][0]["pie"].pop("labels")
        return source, chart, patches, ["unresolved_caption"]

    with monkeypatch.context() as m:
        m.setattr(originchart, "import_selected_page", legacy)
        fid, page = _import(client, raw, "Archived.opju")
    chart = page["chart"]
    edits = [dict(gid="axes_0.patches_2", prop="facecolor", value="#0055cc")]

    def save():
        hot = _render(client, chart, edits, file=fid)
        return post_origin_copy(client, fid, page, chart=chart, patches=edits, render=hot)

    proposal = save()
    assert proposal.status_code == 409 and proposal.json["code"] == "origin_copy_sector_labels", (
        proposal.json
    )
    chart["model"]["series"][0]["pie"]["labels"] = proposal.json["params"]["labels"]["pie"]
    saved = save()
    assert saved.status_code == 201, saved.get_json()
    data = read_origin_copy(saved.json)
    sid, reopened = _import(client, data, "Current.opju")
    lines = _captions(_render(client, reopened["chart"], reopened["overrides"], file=sid)["svg"])[
        12
    ]
    assert [v[0] for v in lines] == ["G3", "13.6%"]
    assert all("#0055cc" in style for _, style, _ in lines)


def test_unresolved_custom_caption_preserves_its_native_formula_and_other_labels(project):
    c, _ = project
    raw = (FIXTURES / "PieCat.opju").read_bytes()

    def first_label(data):
        (_, _, (start,), stop), *_ = originchart.select_page(data, "Graph2")
        locations = {}
        notes = originchart._texts(data, start, stop, locations, {}, sector_labels=True)
        return notes["PIE_1"][0], locations["PIE_1"][0]

    # Windows Viewer adds a rectangle for a different native text-frame style.
    # Omit just that caption when the common model cannot represent its border.
    first_word = first_label(raw)[1][0]
    size, start = opju.varint(raw, first_word + 1)
    style = bytearray(raw[start : start + size])
    originwrite._replace_sparse(style, 25, bytes(5), allow_resize=True)
    framed = b"\x80" + opju.encode_varint(len(style)) + style
    boxed = originwrite._assemble(raw, {(first_word, start + size): framed})
    _, preview = _import(c, boxed, "Frame.opju")
    assert preview["omissions"] == ["unresolved_caption"]
    assert preview["chart"]["model"]["series"][0]["pie"]["labels"]["rows"] == {"0": None}

    word, span = first_label(raw)
    # Viewer emits a bold "x" and a normal "Y)" for this mixed run.
    # Treating it as a single bold string would silently change the drawing.
    mixed = originwrite._rewrite_text(raw[slice(*span)], {(0, len(word.encode())): rb"\b(x)Y)"})
    _, partial = _import(c, originwrite._assemble(raw, {span: mixed}), "Mixed.opju")
    assert partial["omissions"] == ["unresolved_caption"]
    assert partial["chart"]["model"]["series"][0]["pie"]["labels"]["rows"] == {"0": None}
    formula = "$(wcol(5)[i],.3)"
    packet = originwrite._rewrite_text(
        raw[slice(*span)], {(0, len(word.encode())): formula.encode()}
    )
    source = originwrite._assemble(raw, {span: packet})
    fid, page = _import(c, source, "Custom.opju")
    assert page["omissions"] == ["unresolved_caption"]
    edits = [dict(gid="axes_0.sector_label_7", prop="visible", value=False)]
    hot = _render(c, page["chart"], edits, file=fid)
    assert set(_captions(hot["svg"])) == {12, 15, 19, 21}
    saved = post_origin_copy(c, fid, page, chart=page["chart"], patches=edits, render=hot)
    assert saved.status_code == 201, saved.json
    candidate = read_origin_copy(saved.json)
    assert first_label(candidate)[0] == formula
    fid, new = _import(c, candidate, "Hidden.opju")
    assert new["omissions"] == page["omissions"]
    assert new["chart"]["model"]["series"][0]["pie"]["labels"]["rows"] == {
        "0": None,
        "7": {"visible": False},
    }


def _dial_corners(svg, case):
    root = ET.fromstring(svg)
    with (FIXTURES / "dial-viewer.tsv").open() as f:
        entries = {
            row["rgb"]: [
                0.12 * int(value) for key, value in row.items() if key not in ("case", "rgb")
            ]
            for row in csv.DictReader(f, delimiter="\t")
            if row["case"] == case
        }
    for group in root.iter():
        if not re.fullmatch(r"axes_0\.patches_\d+", group.get("id", "")):
            continue
        path = group.find("{http://www.w3.org/2000/svg}path")
        ink = re.search(r"fill: (#[0-9a-f]{6})", path.get("style"))[1]
        assert "stroke: #ffffff" in path.get("style") and "stroke-width: 5;" in path.get("style")
        outer, inner = (
            list(map(float, re.findall(r"[-\d.]+", segment)))
            for segment in path.get("d").split(" L ")
        )
        assert [*outer[:2], *outer[-2:], *inner[:2], *inner[-2:]] == pytest.approx(
            entries.pop(ink), abs=0.2
        )
    assert not entries


@pytest.mark.parametrize("repeated", [False, True])
def test_native_dial_layer_keeps_sibling_and_uses_physical_palette_rows(project, repeated):
    from tavotto.engine import originlayers, originworksheet

    c, _ = project
    raw = (FIXTURES / "Speedometer.opju").read_bytes()
    if repeated:
        # Merge rows 1 and 2 in the actual worksheet. Row 3 now owns the second wedge.
        col = "Book1_A@2"
        record = originchart.select_page(raw, "Graph1")[2][col]
        names = ["Poor", "Average", "Good", "Excellent"]
        raw = originwrite._assemble(
            raw,
            originworksheet.changes(
                raw,
                {"columns": {col: names}},
                {"columns": {col: ["Poor", "Poor", *names[2:]]}},
                {"worksheet_views": {col: (record, range(4))}},
            ),
        )
    url = "/api/assets/import?name=Gauge.opju&page=Graph1"
    complete = c.post(url, data=raw)
    assert (
        complete.status_code == 201
        and len(complete.json["imported_chart"]["chart"]["model"]["axes"]) == 2
    )

    def open_layer(project):
        asset = c.post(url + "&layer=1", data=project)
        assert asset.status_code == 201, asset.json
        return asset.json["id"], asset.json["imported_chart"]

    def siblings(project):
        selected = originchart.select_page(project, "Graph1")
        _, _, (start, stop) = originlayers.isolated_layer(project, selected, 1)
        return project[:start], project[stop:]

    fid, panel = open_layer(raw)
    chart = panel["chart"]
    pie = chart["model"]["series"][0]["pie"]
    assert (pie["radius"], pie["hole_fraction"], pie["sweep_angle"]) == (1.24, 0.45, 180)
    assert chart["model"]["dataset"]["columns"]["Book1_B@2"] == [20, 50, 20, 10]
    _dial_corners(
        _render(c, chart, panel["overrides"], file=fid)["svg"],
        "Repeat" if repeated else "Speedometer",
    )
    edits = [(1, "#4b906a")] if repeated else [(0, "#9a3180"), (3, "#26723d")]
    for index, ink in edits:
        changes = [
            *panel["overrides"],
            dict(gid=f"axes_0.patches_{index}", prop="facecolor", value=ink),
        ]
        hot = _render(c, panel["chart"], changes, file=fid)
        response = post_origin_copy(
            c, fid, panel, chart=panel["chart"], patches=changes, render=hot
        )
        assert response.status_code == 201, response.json
        saved = read_origin_copy(response.json)
        assert siblings(raw) == siblings(saved)
        fid, panel = open_layer(saved)
        cold = _render(c, panel["chart"], panel["overrides"], file=fid)
        assert cold["svg"] == hot["svg"]
    _dial_corners(cold["svg"], "RepeatedEdit" if repeated else "Twice")


@pytest.mark.parametrize(
    "field,value,case",
    [("radius", 0.8, "Frame"), ("hole_fraction", 0.2, "Hole"), ("sweep_angle", 270, "Sweep")],
)
def test_native_dial_dimensions_save_and_reopen(project, field, value, case):
    client, _ = project
    raw = (FIXTURES / "Speedometer.opju").read_bytes()
    url = "/api/assets/import?name=Dial.opju&page=Graph1&layer=1"
    asset = client.post(url, data=raw).json
    panel = asset["imported_chart"]
    chart = panel["chart"]
    chart["model"]["series"][0]["pie"][field] = value
    hot = _render(client, chart, panel["overrides"], file=asset["id"])
    _dial_corners(hot["svg"], case)
    response = post_origin_copy(
        client, asset["id"], panel, chart=chart, patches=panel["overrides"], render=hot
    )
    assert response.status_code == 201, response.json
    saved = read_origin_copy(response.json)
    reopened = client.post(url, data=saved).json
    page = reopened["imported_chart"]
    assert page["chart"]["model"]["series"] == chart["model"]["series"]
    assert (
        _render(client, page["chart"], page["overrides"], file=reopened["id"])["svg"] == hot["svg"]
    )


def test_saving_an_archived_disk_keeps_its_displayed_geometry(project, monkeypatch):
    from tavotto.engine import originpie

    c, _ = project
    raw = (FIXTURES / "PieCat.opju").read_bytes()
    (_, _, (layer,), end), *_ = originchart.select_page(raw, "Graph2")
    record, _, finish = next(opju.plot_headers(raw, layer, end))
    frame, body = opju.plot_settings(raw, finish, end)
    directory = body.index(bytes.fromhex("81111111 01000100"))
    _, options, _ = originpie._single_ring_geometry(body, directory, record)
    # Earlier versions drew a full disk even with a live hole and a 70% wedge total.
    body[options + 13] |= 128
    struct.pack_into("<d", body, options + 24, 70)
    packet = originwrite._literal_runs(body)
    raw = originwrite._assemble(raw, {frame: opju.encode_varint(len(packet)) + packet})
    read = originchart.import_selected_page

    def historical(*args, **kwargs):
        source, chart, defaults, omissions = read(*args, **kwargs)
        pie = chart["model"]["series"][0]["pie"]
        assert pie.pop("sweep_angle") == 252
        assert pie.pop("hole_fraction") == 0.5
        return source, chart, defaults, omissions

    with monkeypatch.context() as old:
        old.setattr(originchart, "import_selected_page", historical)
        fid, page = _import(c, raw, "Archived.opju")
    chart = page["chart"]
    edits = [*page["overrides"], dict(gid="axes_0.patches_1", prop="facecolor", value="#2308aa")]
    hot = _render(c, chart, edits, file=fid)
    saved = post_origin_copy(c, fid, page, chart=chart, patches=edits, render=hot)
    assert saved.status_code == 201, saved.json
    candidate = read_origin_copy(saved.json)
    other, cold = _import(c, candidate, "Archived.opju")
    spec = cold["chart"]["model"]["series"][0]["pie"]
    assert "sweep_angle" not in spec and "hole_fraction" not in spec
    assert _render(c, cold["chart"], cold["overrides"], file=other)["svg"] == hot["svg"]


def test_dial_category_labels_match_native_font_and_ring_position(project):
    # Viewer 10.4 leaves %(c$) blank on this page. The independent 600 dpi
    # Copy Page references use literal bold runs for those four names only.
    # Tavotto reads the actual worksheet expressions in all four cases.
    client, _ = project
    raw = (FIXTURES / "Speedometer.opju").read_bytes()
    with (FIXTURES / "dial-captions-viewer.tsv").open() as stream:
        reference = list(csv.DictReader(stream, delimiter="\t"))
    for case, changes in (
        ("Names", []),
        ("Compact", [(160, b"\x64"), (165, b"\x19"), (154, b"\xc8")]),
        ("Offset", [(148, b"\x0a")]),
        ("Font", []),
    ):
        data = _plot_edits(raw, changes, page="Graph1") if changes else raw
        fid, page = _import(client, data, f"{case}.opju", page="Graph1")
        assert "unresolved_caption" not in page["omissions"]
        patches = list(page["overrides"])
        if case == "Font":
            patches.extend(
                dict(gid=f"axes_0.sector_label_{i}", prop="fontsize", value=value)
                for i, value in enumerate((16, 30, 22))
            )
        view = _render(client, page["chart"], patches, file=fid)
        svg = ET.fromstring(view["svg"])
        expected = {r["text"]: r for r in reference if r["case"] == case}
        assert len(expected) == 4
        for index, name in enumerate(("Poor", "Average", "Good", "Excellent")):
            row = expected[name]
            label = svg.find(f".//*[@id='axes_0.sector_label_{index}']/{{*}}text")
            assert label.text == name
            style = label.get("style")
            assert "text-anchor: middle" in style
            assert f"font-weight: {row['weight']}" in style
            ink = re.search("fill: #([0-9a-f]{6})", style)
            assert (ink[1] if ink else "000000") == row["rgb"]
            assert float(re.search(r"font-size: ([0-9.]+)px", style)[1]) == pytest.approx(
                -int(row["height"]) * 0.12, abs=0.09
            )
            assert [float(label.get(k)) for k in ("x", "y")] == pytest.approx(
                [0.12 * float(row[k]) for k in ("center_x", "baseline")], abs=0.36
            )


def test_dial_category_link_and_independent_caption_styles_survive_copy(project):

    client, _ = project
    raw = (FIXTURES / "Speedometer.opju").read_bytes()
    fid, page = _import(client, raw, "Gauge.opju", page="Graph1")
    model = page["chart"]["model"]
    series = model["series"][0]
    assert series["pie"]["labels"]["content"] == "category"
    model["dataset"]["columns"][series["x"]][0] = "Low"
    model["data_digest"] = chartmodel.digest_of(model["dataset"])
    patches = [
        *page["overrides"],
        dict(gid="axes_0.patches_0", prop="facecolor", value="#172c49"),
        dict(gid="axes_0.sector_label_1", prop="text", value="Typical"),
        dict(gid="axes_0.sector_label_1", prop="fontsize", value=24),
        dict(gid="axes_0.sector_label_1", prop="color", value="#fbe8a5"),
        dict(gid="axes_0.sector_label_2", prop="visible", value=False),
    ]
    hot = _render(client, page["chart"], patches, file=fid)
    labels = _captions(hot["svg"])
    assert labels[0][0][0] == "Low" and "#ffffff" in labels[0][0][1]
    assert labels[1][0][0] == "Typical"
    assert "#fbe8a5" in labels[1][0][1] and "24px" in labels[1][0][1]
    assert not labels.get(2)
    # A literal unmatched parenthesis inside a bold run would become an
    # inline style change on reopening. Do not publish that copy.
    invalid = [*patches, dict(gid="axes_0.sector_label_3", prop="text", value="x)Y")]
    rejected_view = _render(client, page["chart"], invalid, file=fid)
    rejected = post_origin_copy(
        client, fid, page, chart=page["chart"], patches=invalid, render=rejected_view
    )
    noted_origin_copy(rejected, ("axes_0.sector_label_3", "text", "unsupported"))
    hot = _render(client, page["chart"], patches, file=fid)
    result = post_origin_copy(client, fid, page, chart=page["chart"], patches=patches, render=hot)
    assert result.status_code == 201, result.json
    saved = read_origin_copy(result.json)
    (_, _, layers, _), *_ = originchart.select_page(saved, "Graph1")
    notes = originchart._texts(saved, *layers, {}, {}, sector_labels=True)
    assert [notes[f"PIE_{i}"][0] for i in range(1, 5)] == [
        r"\b(%(c$))",
        r"\b(Typical)",
        r"\b(%(c$))",
        r"\b(%(c$))",
    ]
    sid, reopened = _import(client, saved, "Reopened.opju", page="Graph1")
    assert reopened["chart"]["model"]["dataset"] == model["dataset"]
    cold = _render(client, reopened["chart"], reopened["overrides"], file=sid)
    assert cold["svg"] == hot["svg"]


@pytest.mark.parametrize(
    ("project_name", "page_name", "gid", "note", "weight", "expression"),
    [
        ("Speedometer", "Graph1", "sector_label_0", "PIE_1", "normal", "%(c$)"),
        ("PieCat", "Graph2", "sector_label_0", "PIE_1", "bold", "%(c$)\r\n$(p,.1*)%"),
        ("csunburst", "Graph1", "ring_3_label_5", "PIE_3_6", "bold", "%(c$) | $(y,.2*)"),
    ],
)
def test_sector_font_runs_keep_native_formulas(
    project, project_name, page_name, gid, note, weight, expression
):
    from tavotto.engine import origintext

    client, _ = project
    raw = (FIXTURES / f"{project_name}.opju").read_bytes()
    fid, page = _import(client, raw, "Font.opju", page=page_name)
    face = dict(weight=weight, style="italic", fontfamily="Times New Roman")
    patches = [
        *page["overrides"],
        *(dict(gid="axes_0." + gid, prop=key, value=value) for key, value in face.items()),
    ]
    hot = _render(client, page["chart"], patches, file=fid)
    group = ET.fromstring(hot["svg"]).find(f".//*[@id='axes_0.{gid}']")
    text = group.find("{*}text")
    appearance = text.get("style")
    assert "Times New Roman" in appearance and "font-style: italic" in appearance
    assert ("font-weight: 700" in appearance) == (weight == "bold")
    response = post_origin_copy(client, fid, page, chart=page["chart"], patches=patches, render=hot)
    assert response.status_code == 201, response.json
    saved = read_origin_copy(response.json)
    (_, _, layers, stop), *_ = originchart.select_page(saved, page_name)
    notes = originchart._texts(
        saved, layers[0], layers[1] if len(layers) > 1 else stop, {}, {}, sector_labels=True
    )
    run = origintext.parse(notes[note][0])
    assert run.text == expression
    assert {"weight": "normal", **run.style} == face
    sid, reopened = _import(client, saved, "WithFont.opju", page=page_name)
    cold = _render(client, reopened["chart"], reopened["overrides"], file=sid)
    assert cold["svg"] == hot["svg"]


def test_whole_dial_worksheet_pointer_and_caption_roundtrip(project):

    c, _ = project
    raw = (FIXTURES / "Speedometer.opju").read_bytes()
    url = "/api/assets/import?name=Gauge.opju"

    def open_page(data):
        response = c.post(url, data=data)
        assert response.status_code in (200, 201), response.json
        return response.json["id"], response.json["imported_chart"]

    fid, panel = open_page(raw)
    source_records = originchart.select_page(raw, None)[2]
    unrelated = {
        key: raw[rec.start : rec.end]
        for key, rec in source_records.items()
        if key not in ("Book1_C@2", "Book1_D@2")
    }
    with (FIXTURES / "dial-pointer-viewer.tsv").open() as f:
        for row in csv.DictReader(f, delimiter="\t"):
            chart = panel["chart"]
            model = chart["model"]
            pointer = model["series"][1]
            (note,) = model["texts"]
            assert pointer["x"] == note["cell_value"]["column"] == "Book1_C@2"
            assert pointer["y"] == "Book1_D@2" and note["cell_value"]["row"] == 0
            assert note["data_anchor"]["axes"] == model["axes"][0]["id"]
            data = model["dataset"]["columns"]
            data[pointer["x"]][0] = float(row["angle"])
            data[pointer["y"]][0] = float(row["radius"])
            model["data_digest"] = chartmodel.digest_of(model["dataset"])
            patches = list(panel["overrides"])
            width = 4 if row["case"] == "Styled" else 8
            for prop, value in (("color", row["color"]), ("linewidth", width)):
                if (
                    pointer["style"][prop] != value
                    and str(pointer["style"][prop]).lower() != str(value).lower()
                ):
                    patches.append(dict(gid="axes_1.lines_0", prop=prop, value=value))
            hot = _render(c, chart, patches, file=fid)
            root = ET.fromstring(hot["svg"])
            note_group = next(g for g in root.iter() if g.get("id") == "fig.texts_0")
            (text,) = [n for n in note_group.iter() if n.tag.endswith("}text")]
            assert text.text == row["label"]
            assert [float(text.get(k)) for k in ("x", "y")] == pytest.approx(
                [int(row["label_" + k]) * 0.12 for k in ("x", "y")], abs=0.35
            )
            needle = next(el for el in hot["manifest"]["elements"] if el["gid"] == "axes_1.lines_0")
            assert needle["geometry"]["paths"] and needle["role"] == "line"
            group = next(g for g in root.iter() if g.get("id") == needle["gid"])
            shaft, head = list(group)
            assert "stroke: " + row["color"] in shaft.get("style") and "fill: " + row[
                "color"
            ] in head.get("style")
            assert float(
                re.search(r"stroke-width: ([\d.]+)", shaft.get("style"))[1]
            ) == pytest.approx(int(row["pen_units"]) * 0.12, abs=0.065)
            for path in (shaft, head):
                assert f"stroke: {row['color']}" in path.get("style")
                assert "stroke-linecap: round" in path.get("style")
                assert f"stroke-width: {width}" in path.get("style")
            coords = [float(v) for v in re.findall(r"-?[\d.]+", head.get("d"))]
            tip = [int(row["tip_" + k]) * 0.12 for k in ("x", "y")]
            assert coords[:2] == pytest.approx(tip, abs=0.14)
            wings = sorted(zip(coords[2::2], coords[3::2], strict=True))
            native = sorted(
                tuple(int(row[prefix + k]) * 0.12 for k in ("x", "y"))
                for prefix in ("wing1_", "wing2_")
            )
            for a, b in zip(wings, native, strict=True):
                assert a == pytest.approx(b, abs=0.22)
            result = post_origin_copy(c, fid, panel, chart=chart, patches=patches, render=hot)
            assert result.status_code == 201, result.json
            saved = read_origin_copy(result.json)
            records = originchart.select_page(saved, None)[2]
            assert {
                key: saved[records[key].start : records[key].end] for key in unrelated
            } == unrelated
            fid, panel = open_page(saved)
            assert panel["chart"]["model"]["dataset"] == model["dataset"]
            assert _render(c, panel["chart"], panel["overrides"], file=fid)["svg"] == hot["svg"]


def test_hollow_vector_and_fill_switch_roundtrip_with_same_pen(project):
    c, _ = project
    raw = (FIXTURES / "Speedometer.opju").read_bytes()
    # Independent Viewer controls: an 80-degree, 2.5 pt vector. Its hollow head
    # has three rounded sides, the filled control adds a brush within those sides.
    raw = _plot_edits(
        raw,
        [(105, b"\x41"), (104, b"\x50"), (106, struct.pack("<H", 1250))],
        page="Graph1",
        layer_index=1,
    )
    fid, page = _import(c, raw, "Wide.opju", page="Graph1")
    for before, filled, width in ((False, True, 3), (True, False, 2.5)):
        chart = page["chart"]
        span = chart["model"]["series"][1]["event_span"]
        assert span["filled_head"] is before
        span["filled_head"] = filled
        edits = [*page["overrides"], dict(gid="axes_1.lines_0", prop="linewidth", value=width)]
        hot = _render(c, chart, edits, file=fid)
        shaft, head = ET.fromstring(hot["svg"]).find(".//*[@id='axes_1.lines_0']")
        for path in (shaft, head):
            assert "stroke: #e41a1c" in path.get("style")
            assert f"stroke-width: {width}" in path.get("style")
            assert "stroke-linecap: round" in path.get("style")
        assert ("fill: #e41a1c" if filled else "fill: none") in head.get("style")
        # The three native edges include the base even on the hollow head.
        assert head.get("d").rstrip().endswith("z")
        vertices = list(map(float, re.findall(r"-?[\d.]+", head.get("d"))))
        native = sorted([(4831, 1571), (4891, 1719), (4695, 1656)])
        for pt, ref in zip(
            sorted(set(zip(vertices[::2], vertices[1::2], strict=True))), native, strict=True
        ):
            assert pt == pytest.approx([p * 0.12 for p in ref], abs=0.22)
        saved = post_origin_copy(c, fid, page, chart=chart, patches=edits, render=hot)
        assert saved.status_code == 201, saved.json
        candidate = read_origin_copy(saved.json)
        (_, _, (_, start), stop), *_ = originchart.select_page(candidate, "Graph1")
        header, *_ = next(opju.plot_headers(candidate, start, stop))
        assert header[105] == (0x40 if filled else 0x41)
        fid, page = _import(c, candidate, f"Wide-{filled}.opju", page="Graph1")
        assert _render(c, page["chart"], page["overrides"], file=fid)["svg"] == hot["svg"]


@pytest.mark.parametrize("setting", ["no_head", "no_pen"])
def test_vector_zero_length_or_pen_matches_viewer(setting, project):
    c, _ = project
    raw = (FIXTURES / "Speedometer.opju").read_bytes()
    raw = _plot_edits(
        raw, [(102 if setting == "no_head" else 106, bytes(2))], page="Graph1", layer_index=1
    )
    fid, page = _import(c, raw, "Zero.opju", page="Graph1")
    hot = _render(c, page["chart"], page["overrides"], file=fid)
    group = ET.fromstring(hot["svg"]).find(".//*[@id='axes_1.lines_0']")
    if setting == "no_head":
        (shaft,) = group
        assert "stroke: #e41a1c" in shaft.get("style")
    else:
        shaft, head = group
        assert shaft.get("style") == "fill: none"
        assert head.get("style") == "fill: #e41a1c"


def _pointer_clip(svg, edge):
    shaft, head = svg.find(".//*[@id='axes_1.lines_0']")
    clip = re.fullmatch(r"url\(#([\w-]+)\)", shaft.get("clip-path"))[1]
    assert head.get("clip-path") == shaft.get("clip-path")
    (sector,) = svg.find(f".//*[@id='{clip}']")
    assert sector.tag.endswith("}path")
    points = list(map(float, re.findall(r"-?[\d.]+", sector.get("d"))))
    # Copy Page intersects the rectangle with a sector (EMR_SELECTCLIPPATH).
    # EMF traverses the rim clockwise, Matplotlib traverses it in reverse.
    assert points[:2] == pytest.approx([v * 0.12 for v in edge], abs=0.15)
    assert points[-4:] == pytest.approx([v * 0.12 for v in (1026, 3798, 4107, 3798)], abs=0.15)


def test_pointer_uses_shared_rows_and_clips_at_the_native_layer(project):

    import numpy as np

    c, _ = project
    raw = (FIXTURES / "Speedometer.opju").read_bytes()
    rec = originchart.select_page(raw, None)[2]["Book1_C@2"]
    raw = originwrite._assemble(
        raw, dict([originworksheet._rewrite_column(raw, rec, {1: 75.0}, numeric_mixed=True)])
    )
    imported = c.post("/api/assets/import?name=Gauge.opju", data=raw)
    assert imported.status_code == 201, imported.json
    panel = imported.json["imported_chart"]
    chart = panel["chart"]
    model = chart["model"]
    pointer = model["series"][1]
    column = model["texts"][0]["cell_value"]["column"]
    assert model["column_views"][pointer["x"]] == dict(column=column, start=0)
    assert model["dataset"]["columns"][column] == [60, 75]
    for radius in (0.0, 65.0):
        model["dataset"]["columns"][pointer["y"]][0] = radius
        model["data_digest"] = chartmodel.digest_of(model["dataset"])
        hot = _render(c, chart, panel["overrides"], file=imported.json["id"])
        root = ET.fromstring(hot["svg"])
        needle = next((g for g in root.iter() if g.get("id") == "axes_1.lines_0"), [])
        assert any(n.text == "60" for n in root.iter() if n.tag.endswith("}text"))
        if radius == 0:
            assert len(needle) == 0
            continue
        _pointer_clip(root, (7188, 3798))
        # The red ink must actually stop at the rim and at the diameter.
        # The unclipped tip is at r=65, beyond the layer maximum of 50.
        image = _preview_on_white(c, imported.json["id"], chart, panel["overrides"], width=1000)
        y, x = np.where(np.all(np.asarray(image) == (228, 26, 28), axis=-1))
        dx = (x + 0.5) * 8214 / image.width - 4107
        dy = (y + 0.5) * 5144 / image.height - 3798
        # Allow two output pixels for antialiasing at the clipping boundary.
        tolerance = 2 * 8214 / image.width
        assert np.hypot(dx, dy).max() == pytest.approx(3081, abs=tolerance)
        assert dy.max() == pytest.approx(0, abs=tolerance)


def test_dial_clipping_follows_native_angular_extent(project):
    client, _ = project
    source = (FIXTURES / "Speedometer.opju").read_bytes()
    for end, edge in ((40, (3155, 868)), (75, (6285, 1620)), (125, (6285, 5976))):
        raw = _dial_tick_source(source, end, 10, 0, 0)
        fid, panel = _import(client, raw, f"Span{end}.opju", page="Graph1")
        view = _render(client, panel["chart"], panel["overrides"], file=fid)
        _pointer_clip(ET.fromstring(view["svg"]), edge)


def test_archived_selected_layer_preserves_the_native_cell_note(project, monkeypatch):
    c, _ = project
    raw = (FIXTURES / "Speedometer.opju").read_bytes()
    url = "/api/assets/import?name=Gauge.opju&page=Graph1&layer=1"
    read = originchart.import_selected_page

    def historical(*args, **kwargs):
        return read(*args, **{**kwargs, "native_cell_notes": False})

    with monkeypatch.context() as old:
        old.setattr(originchart, "import_selected_page", historical)
        archived = c.post(url, data=raw)
    assert archived.status_code == 201, archived.json
    fid, panel = archived.json["id"], archived.json["imported_chart"]
    chart = panel["chart"]
    assert not any("cell_value" in note for note in chart["model"].get("texts", []))
    edits = [*panel["overrides"], dict(gid="axes_0.patches_0", prop="facecolor", value="#225533")]
    hot = _render(c, chart, edits, file=fid)
    saved = post_origin_copy(c, fid, panel, chart=chart, patches=edits, render=hot)
    assert saved.status_code == 201, saved.json
    candidate = read_origin_copy(saved.json)
    fresh = c.post("/api/assets/import?name=Gauge.opju", data=candidate)
    assert fresh.status_code == 201, fresh.json
    page = fresh.json["imported_chart"]
    cell = page["chart"]["model"]["texts"][0]["cell_value"]
    assert page["chart"]["model"]["dataset"]["columns"][cell["column"]][cell["row"]] == 60
    reopened = _render(c, page["chart"], page["overrides"], file=fresh.json["id"])
    assert "fill: #225533" in reopened["svg"]


def test_dial_viewports_and_radial_scale_follow_their_native_layers(project):
    c, _ = project
    raw = (FIXTURES / "Speedometer.opju").read_bytes()
    url = "/api/assets/import?name=Gauge.opju"
    # Windows Viewer Copy Page 的基准坐标。指针层按父层百分比放置：Origin 里
    # 挪读数所在的父层，指针层跟着走（Origin 2027 实测），此后它停在新位置上。
    host = [1229 / 8214, (5144 - 5751) / 5144, 6161 / 8214, 4306 / 5144]
    frame = [1126 / 8214, (5144 - 6779) / 5144, 6162 / 8214, 6162 / 5144]
    moved_x, moved_y = 200, -200  # 父层这一步在页面上的平移
    for gid, prop, value, native_tip in (
        ("axes_0", "position", host, (4831 + moved_x, 1571 + moved_y)),
        ("axes_1", "ylim", [0, 60], (4710 + moved_x, 1942 + moved_y)),
        ("axes_1", "position", frame, (4810, 1842)),
    ):
        current = c.post(url, data=raw)
        assert current.status_code in (200, 201), current.json
        fid, panel = current.json["id"], current.json["imported_chart"]
        chart = panel["chart"]
        edits = [*panel["overrides"], dict(gid=gid, prop=prop, value=value)]
        hot = _render(c, chart, edits, file=fid)
        saved = post_origin_copy(c, fid, panel, chart=chart, patches=edits, render=hot)
        assert saved.status_code == 201, saved.json
        raw = read_origin_copy(saved.json)
        reopened = c.post(url, data=raw)
        assert reopened.status_code == 201, reopened.json
        page = reopened.json["imported_chart"]
        cold = _render(c, page["chart"], page["overrides"], file=reopened.json["id"])
        for state in (hot, cold):
            root = ET.fromstring(state["svg"])
            shaft, head = next(g for g in root.iter() if g.get("id") == "axes_1.lines_0")
            assert shaft.get("clip-path") == head.get("clip-path")
            tip = [float(v) for v in re.findall(r"-?[\d.]+", head.get("d"))[:2]]
            assert tip == pytest.approx([v * 0.12 for v in native_tip], abs=0.12)
            caption = root.find(".//*[@id='fig.texts_0']/{http://www.w3.org/2000/svg}text")
            assert caption.text == "60"
            assert [float(caption.get(k)) for k in ("x", "y")] == pytest.approx(
                [4177 * 0.12, 4114 * 0.12], abs=0.35
            )


def _compare_dial_ticks(svg, expected):
    root = ET.fromstring(svg)
    labels = [
        next(g.iter("{http://www.w3.org/2000/svg}text"))
        for g in root.iter()
        if re.fullmatch(r"axes_1\.xticklabels_\d+", g.get("id", ""))
    ]
    note = root.find(".//*[@id='fig.texts_0']/{http://www.w3.org/2000/svg}text")
    assert len(labels) == len(expected) - 1
    for label, row in zip([*labels, note], expected, strict=True):
        assert label.text == row["text"]
        style = label.get("style")
        anchor = re.search(r"text-anchor: (\w+)", style)[1]
        x = int(row["x"]) + int(row["advance"]) * {"start": 0, "end": 1, "middle": 0.5}[anchor]
        assert float(label.get("x")) == pytest.approx(x * 0.12, abs=0.45)
        assert float(label.get("y")) == pytest.approx(int(row["y"]) * 0.12, abs=0.45)
        assert float(re.search(r"font-size: ([\d.]+)px", style)[1]) == pytest.approx(
            int(row["height"]) * 0.12, abs=0.08
        )
        assert ("font-weight: 700" in style) == (row["weight"] == "700")
        ink = re.search(r"fill: (#[0-9a-f]{6})", style)
        assert (ink[1] if ink else "#000000") == row["ink"]


def test_dial_tick_group_edits_use_displayed_units_and_survive_native_copy(project):
    c, _ = project
    url = "/api/assets/import?name=Gauge.opju"
    raw = (FIXTURES / "Speedometer.opju").read_bytes()
    with (FIXTURES / "dial-ticks-viewer.tsv").open() as f:
        oracle = list(csv.DictReader(f, delimiter="\t"))
    for case, changes in (
        ("Original", {}),
        ("Step", {"major_step": 20}),
        ("Font", {"fontsize": 24}),
        ("Ink", {"color": "#176641", "weight": "normal"}),
        ("Hidden", {"visible": False}),
        ("Restored", {"visible": True, "length": 5.6}),
        ("Dense", {"major_step": 0.5}),
        ("Decimal", {"major_step": 6.25}),
    ):
        response = c.post(url, data=raw)
        assert response.status_code in (200, 201), response.json
        panel = response.json["imported_chart"]
        chart = panel["chart"]
        edits = [
            *panel["overrides"],
            *(dict(gid="axes_1.xticks", prop=k, value=v) for k, v in changes.items()),
        ]
        hot = _render(c, chart, edits, file=response.json["id"])
        expected = [row for row in oracle if row["case"] == case]
        _compare_dial_ticks(hot["svg"], expected)
        if not changes:
            continue
        result = post_origin_copy(
            c, response.json["id"], panel, chart=chart, patches=edits, render=hot
        )
        assert result.status_code == 201, result.json
        raw = read_origin_copy(result.json)
        reopened = c.post(url, data=raw)
        assert reopened.status_code == 201, reopened.json
        page = reopened.json["imported_chart"]
        assert page["chart"]["model"]["dataset"] == chart["model"]["dataset"]
        previous = chart["model"]["axes"][1]["polar"]["angular_ticks"]["step"]
        assert page["chart"]["model"]["axes"][1]["polar"]["angular_ticks"]["step"] == changes.get(
            "major_step", previous
        )
        cold = _render(c, page["chart"], page["overrides"], file=reopened.json["id"])
        _compare_dial_ticks(cold["svg"], expected)
        assert hot["svg"] == cold["svg"]


@pytest.mark.parametrize("step,case", [(6.25, "Fraction"), (30.0, "Partial")])
def test_dial_fractional_and_partial_tick_intervals(project, step, case):
    c, _ = project
    raw = (FIXTURES / "Speedometer.opju").read_bytes()
    (_, _, (_, start), _), *_ = originchart.select_page(raw, None)
    frame = opju.record_frame(raw, start)
    packets = {}
    originwrite.replace_header_fields(
        raw, packets, frame, [(31, struct.pack("<d", 10), struct.pack("<d", step))]
    )
    response = c.post(
        "/api/assets/import?name=Gauge.opju", data=originwrite._assemble(raw, packets)
    )
    assert response.status_code == 201, response.json
    page = response.json["imported_chart"]
    state = _render(c, page["chart"], page["overrides"], file=response.json["id"])
    with (FIXTURES / "dial-ticks-viewer.tsv").open() as f:
        _compare_dial_ticks(
            state["svg"], [row for row in csv.DictReader(f, delimiter="\t") if row["case"] == case]
        )


@pytest.mark.parametrize(
    "historical_option",
    ["native_angular_ticks", "native_angular_rim", "native_radial_grid", "legacy_head"],
)
def test_archived_pointer_can_save_after_angular_ticks_become_editable(
    project, monkeypatch, historical_option
):
    c, _ = project
    raw = (FIXTURES / "Speedometer.opju").read_bytes()
    url = "/api/assets/import?name=Archive.opju"
    current_reader = originchart.import_selected_page

    def historical(*args, **kwargs):
        if historical_option == "legacy_head":
            result = current_reader(*args, **kwargs)
            for series in result[1]["model"]["series"]:
                series.get("event_span", {}).pop("filled_head", None)
            return result
        return current_reader(*args, **{**kwargs, historical_option: False})

    with monkeypatch.context() as old:
        old.setattr(originchart, "import_selected_page", historical)
        response = c.post(url, data=raw)
    assert response.status_code == 201, response.json
    fid, panel = response.json["id"], response.json["imported_chart"]
    chart = panel["chart"]
    polar = chart["model"]["axes"][1]["polar"]
    if historical_option == "native_angular_ticks":
        assert "angular_ticks" not in polar
    elif historical_option == "native_angular_rim":
        assert "rim" not in polar["angular_ticks"]
    elif historical_option == "native_radial_grid":
        assert "radial_grid" not in polar
    else:
        assert "filled_head" not in chart["model"]["series"][1]["event_span"]
    edits = [*panel["overrides"], dict(gid="axes_1.lines_0", prop="color", value="#903040")]
    hot = _render(c, chart, edits, file=fid)
    result = post_origin_copy(c, fid, panel, chart=chart, patches=edits, render=hot)
    if historical_option != "legacy_head":
        assert result.status_code == 409 and result.json["code"] == "origin_copy_axis_layout", (
            result.json
        )
        upgrade = result.json["params"]
        body = dict(
            id=fid,
            chart=upgrade["chart"],
            chart_source=upgrade["source"],
            origin_source=panel["origin_source"],
            patches=[*edits, *upgrade["patches"]],
        )
        preview = c.post("/api/engine/render", json={**body, "inline_svg": True})
        assert preview.status_code == 200, preview.json
        hot = preview.json
        result = c.post(
            "/api/assets/origin-copy", json={**body, "chart_revision": hot["chart_revision"]}
        )
    assert result.status_code == 201, result.json
    saved = read_origin_copy(result.json)
    reopened = c.post(url, data=saved)
    assert reopened.status_code == 201, reopened.json
    fresh = reopened.json["imported_chart"]
    assert fresh["chart"]["model"]["axes"][1]["polar"]["angular_ticks"]["rim"]["visible"]
    assert fresh["chart"]["model"]["axes"][1]["polar"]["angular_ticks"]["step"] == 10
    assert fresh["chart"]["model"]["series"][1]["style"]["color"].lower() == "#903040"
    if historical_option == "legacy_head":
        assert fresh["chart"]["model"]["series"][1]["event_span"]["filled_head"]
    cold = _render(c, fresh["chart"], fresh["overrides"], file=reopened.json["id"])
    assert cold["svg"] == hot["svg"]


def test_dial_label_background_roundtrips_without_changing_the_font_face(project):
    c, _ = project
    raw = (FIXTURES / "Speedometer.opju").read_bytes()
    for visible in (False, True):
        fid, page = _import(c, raw, "Dial.opju", page="Graph1")
        patches = [
            *page["overrides"],
            dict(gid="axes_1.xticks", prop="bbox_visible", value=visible),
        ]
        hot = _render(c, page["chart"], patches, file=fid)
        labels = ET.fromstring(hot["svg"]).find(".//*[@id='axes_1']")
        white = [p for p in labels.findall(".//{*}path") if p.get("style") == "fill: #ffffff"]
        assert len(white) == (11 if visible else 0)
        result = post_origin_copy(c, fid, page, chart=page["chart"], patches=patches, render=hot)
        assert result.status_code == 201, result.json
        raw = read_origin_copy(result.json)
        (_, _, (_, owner), stop), *_ = originchart.select_page(raw, "Graph1")
        _, begin, end = opju.axis_format_frames(raw, owner, stop)[4]
        # The official Viewer draws bold labels in both cases; bit 5 alone
        # changes the background from transparent to opaque in its EMF.
        assert opju.sparse(raw[begin:end], 0, 27)[26] == (0x28 if visible else 0x08)
        fid, fresh = _import(c, raw, "Reopened.opju", page="Graph1")
        assert _render(c, fresh["chart"], fresh["overrides"], file=fid)["svg"] == hot["svg"]


def test_dial_grid_uses_worksheet_axis_frames_and_native_layer_order(project):
    c, _ = project
    original = (FIXTURES / "Speedometer.opju").read_bytes()
    (_, _, (_, start), stop), *_ = originchart.select_page(original, "Graph1")
    frames = opju.axis_format_frames(original, start, stop)
    packets = {}
    colors = {0: "a44bca", 1: "00a35a", 6: "299c46", 7: "ff66aa"}
    for idx, rgb in colors.items():
        frame, begin, end = frames[idx]
        expanded = opju.sparse(original[begin:end], 0, 366)
        changes = [(362, expanded[362:366], bytes.fromhex(rgb + "01"))]
        if idx == 6:
            # Bit 0 is ancillary; it must neither draw the arc nor be erased by a save.
            changes.append((38, expanded[38:39], bytes([1])))
        originwrite.replace_header_fields(original, packets, (frame, end), changes)
    raw = originwrite._assemble(original, packets)
    fid, page = _import(c, raw, "Dial.opju", page="Graph1")
    chart = page["chart"]
    assert chart["model"]["axes"][1]["gridlines"]["y_minor"]["visible"] is False

    def paths(svg, color):
        return [
            p
            for p in ET.fromstring(svg).findall(".//{*}path")
            if "#" + color in p.get("style", "").lower()
        ]

    hot = _render(c, chart, page["overrides"], file=fid)
    assert [len(paths(hot["svg"], colors[k])) for k in (0, 1, 6, 7)] == [10, 11, 0, 4]
    arcs = paths(hot["svg"], colors[7])
    # Ends of the four independent Viewer paths, in the source page's 600 dpi units.
    for arc, left, right in zip(
        arcs, [3491, 2875, 2258, 1642], [4723, 5339, 5956, 6572], strict=True
    ):
        coords = list(map(float, re.findall(r"-?[\d.]+", arc.get("d"))))
        assert [coords[0], coords[1], coords[-2], coords[-1]] == pytest.approx(
            [v * 0.12 for v in (left, 3798, right, 3798)], abs=0.12
        )
    order = [p.get("style", "") for p in ET.fromstring(hot["svg"]).findall(".//{*}path")]
    white_labels = [i for i, style in enumerate(order) if style == "fill: #ffffff"]
    assert len(white_labels) == 11
    assert max(
        i for i, style in enumerate(order) if any("#" + col in style for col in colors.values())
    ) < min(white_labels)
    assert max(white_labels) < next(i for i, style in enumerate(order) if "fill: #446699" in style)
    for edits, expected in [
        ([("axes_1.yticks", "major_step", 12.5)], (10, 11, 0, 3)),
        ([("axes_1", "grid_x", False), ("axes_1", "grid_y", False)], (10, 0, 0, 0)),
        (
            [("axes_1", "grid_x", True), ("axes_1", "grid_y", True), ("axes_1", "ylim", [0, 43])],
            (10, 11, 0, 3),
        ),
        ([("axes_1.yticks", "major_mode", "auto")], (10, 11, 0, 8)),
    ]:
        chart = page["chart"]
        patches = [*page["overrides"], *(dict(gid=g, prop=p, value=v) for g, p, v in edits)]
        hot = _render(c, chart, patches, file=fid)
        assert tuple(len(paths(hot["svg"], colors[k])) for k in (0, 1, 6, 7)) == expected
        res = post_origin_copy(c, fid, page, chart=chart, patches=patches, render=hot)
        assert res.status_code == 201, res.json
        raw = read_origin_copy(res.json)
        (_, _, (_, owner), stop), *_ = originchart.select_page(raw, "Graph1")
        _, begin, end = opju.axis_format_frames(raw, owner, stop)[6]
        assert opju.sparse(raw[begin:end], 0, 39)[38] == 1
        fid, page = _import(c, raw, "Edited.opju", page="Graph1")
        assert _render(c, page["chart"], page["overrides"], file=fid)["svg"] == hot["svg"]


@pytest.mark.parametrize(
    ("count", "extent", "major", "minor"),
    [
        (0, 50, [], []),
        (1, 50, [], [27.5]),
        (2, 50, [], [25]),
        (4, 50, [20, 40], [10, 30]),
        (6, 17, list(range(2, 17, 2)), list(range(1, 17, 2))),
        (6, 18, [5, 10, 15], [2.5, 7.5, 12.5, 17.5]),
        (11, 50, [10, 20, 30, 40], [5, 15, 25, 35, 45]),
    ],
)
def test_radius_grid_counts_match_viewer_and_switch_to_manual(project, count, extent, major, minor):
    c, _ = project
    raw = (FIXTURES / "Speedometer.opju").read_bytes()
    (_, _, (_, start), stop), *_ = originchart.select_page(raw, "Graph1")
    frame = opju.record_frame(raw, start)
    record = opju.sparse(raw[start : frame[1]], 0, 104)
    packets = {}
    originwrite.replace_header_fields(
        raw,
        packets,
        frame,
        [
            (66, record[66:74], struct.pack("<d", extent)),
            (86, record[86:88], struct.pack("<H", count)),
            (88, record[88:89], bytes([(record[88] & ~3) | 1])),
        ],
    )
    frames = opju.axis_format_frames(raw, start, stop)
    for idx, rgb in ((6, "299c46"), (7, "ff66aa")):
        frame_start, begin, end = frames[idx]
        rec = opju.sparse(raw[begin:end], 0, 366)
        originwrite.replace_header_fields(
            raw,
            packets,
            (frame_start, end),
            [
                (38, rec[38:39], bytes([64])),
                (18, rec[18:19], bytes(1)),
                (362, rec[362:366], bytes.fromhex(rgb + "01")),
            ],
        )
    fid, page = _import(c, originwrite._assemble(raw, packets), "Counted.opju", page="Graph1")
    chart = page["chart"]
    hot = _render(c, chart, page["overrides"], file=fid)
    for color, expected in (("#ff66aa", major), ("#299c46", minor)):
        starts = [
            float(p.get("d").split()[1])
            for p in ET.fromstring(hot["svg"]).findall(".//{*}path")
            if color in p.get("style", "")
        ]
        assert [(492.84 - x) * extent / 369.72 for x in starts] == pytest.approx(
            expected, abs=0.00001
        )
    if count == 4:
        edits = [
            *page["overrides"],
            dict(gid="axes_1.yticks", prop="major_mode", value="step"),
            dict(gid="axes_1.yticks", prop="major_step", value=12.5),
        ]
        hot = _render(c, chart, edits, file=fid)
        res = post_origin_copy(c, fid, page, chart=chart, patches=edits, render=hot)
        assert res.status_code == 201, res.json
        saved = read_origin_copy(res.json)
        fid, page = _import(c, saved, "Manual.opju", page="Graph1")
        assert page["chart"]["model"]["axes"][1]["polar"]["radial_grid"] == dict(
            step=12.5, minor_count=1
        )
        assert _render(c, page["chart"], page["overrides"], file=fid)["svg"] == hot["svg"]


def _dial_tick_source(raw, end, step, count, mode, minor=1):
    (_, _, (_, start), _), *_ = originchart.select_page(raw, None)
    frame = opju.record_frame(raw, start)
    _, first = opju.varint(raw, frame[0] + 1)
    header = bytearray(raw[first : frame[1]])
    flags = opju.sparse(header, 0, 46)[45]
    for offset, payload in (
        (23, struct.pack("<d", end)),
        (31, struct.pack("<d", step)),
        (43, struct.pack("<H", count)),
        (45, bytes([(flags & ~3) | mode])),
        (55, bytes([minor])),
    ):
        originwrite._replace_sparse(header, offset, payload, allow_resize=True, prefix_size=3)
    packet = b"\x80" + opju.encode_varint(len(header)) + header
    return originwrite._assemble(raw, {frame: packet})


def test_native_angular_interval_boundaries_match_viewer_tick_values():
    from matplotlib.figure import Figure

    from tavotto.engine import chartpolar

    raw = (FIXTURES / "Speedometer.opju").read_bytes()
    figure = Figure()
    with (FIXTURES / "dial-tick-intervals.tsv").open() as f:
        for row in csv.DictReader(f, delimiter="\t"):
            source = _dial_tick_source(
                raw, float(row["end"]), float(row["step"]), int(row["count"]), int(row["mode"])
            )
            _, chart, _, _ = originchart.import_view(
                source,
                originchart.select_page(source, None),
                {"tavotto": "test", "matplotlib": "test", "numpy": "test"},
            )
            figure.clear()
            axis = figure.add_subplot(axes_class=chartpolar.WorksheetPolarAxes)
            config = chart["model"]["axes"][1]["polar"]
            chartpolar.configure(axis, config, chart["model"]["dataset"]["columns"])
            labels = row["labels"].split("|") if row["labels"] else []
            assert [label.get_text() for label in axis.get_xticklabels()] == labels, row["case"]


def test_dial_counted_ticks_keep_native_mode_until_switch_to_increment(project):
    c, _ = project
    raw = _dial_tick_source((FIXTURES / "Speedometer.opju").read_bytes(), 100, 10, 8, 1)
    url = "/api/assets/import?name=Counted.opju"
    for changes, mode, step, values in (
        ({"color": "#176641"}, 1, 10, list(range(0, 99, 14))),
        ({"major_mode": "step", "major_step": 25}, 0, 25, list(range(0, 101, 25))),
    ):
        response = c.post(url, data=raw)
        assert response.status_code in (200, 201), response.json
        panel = response.json["imported_chart"]
        edits = [
            *panel["overrides"],
            *(dict(gid="axes_1.xticks", prop=k, value=v) for k, v in changes.items()),
        ]
        hot = _render(c, panel["chart"], edits, file=response.json["id"])
        save = post_origin_copy(
            c, response.json["id"], panel, chart=panel["chart"], patches=edits, render=hot
        )
        assert save.status_code == 201, save.json
        raw = read_origin_copy(save.json)
        start = originchart.select_page(raw, None)[0][2][1]
        layer = opju.sparse(raw[start : opju.record_end(raw, start)], 0, 46)
        assert layer[45] & 3 == mode and opju.uint16(layer, 43) == 8
        assert struct.unpack_from("<d", layer, 31)[0] == step
        response = c.post(url, data=raw)
        panel = response.json["imported_chart"]
        cold = _render(c, panel["chart"], panel["overrides"], file=response.json["id"])
        assert hot["svg"] == cold["svg"]
        root = ET.fromstring(cold["svg"])
        assert [
            int(next(g.iter("{http://www.w3.org/2000/svg}text")).text)
            for g in root.iter()
            if re.fullmatch(r"axes_1\.xticklabels_\d+", g.get("id", ""))
        ] == values


def _compare_dial_rim(svg, case, *, color=None, width_pt=None):
    import math

    import numpy as np
    from matplotlib.bezier import BezierSegment

    with (FIXTURES / "dial-rim-viewer.tsv").open() as f:
        rows = [r for r in csv.DictReader(f, delimiter="\t") if r["case"] == case]
    root = ET.fromstring(svg)
    nodes = {node.get("id"): node for node in root.iter() if node.get("id")}
    paths = nodes.get("axes_1.spine_top")
    arc = paths.find("{*}path") if paths is not None else None
    expected_arc = [r for r in rows if r["type"] == "arc"]
    assert (arc is not None) == bool(expected_arc)

    def pen(node, row):
        assert f"stroke: {color or row['color']}" in node.get("style")
        width = re.search(r"stroke-width: ([\d.]+)", node.get("style"))
        assert float(width[1] if width else 1) == pytest.approx(
            width_pt if width_pt is not None else float(row["width"]) * 0.12, abs=0.061
        )

    def points(node):
        return np.array([float(v) for v in re.findall(r"[-\d.]+", node.get("d"))]).reshape(-1, 2)

    if arc is not None:
        pen(arc, expected_arc[0])
        vertices = points(arc)
        curve = np.concatenate(
            [
                BezierSegment(vertices[i : i + 4])(np.linspace(0, 1, 1025))
                for i in range(0, len(vertices) - 1, 3)
            ]
        )
        for row in expected_arc:
            xy = np.array([int(row["a_x"]), int(row["a_y"])]) * 0.12
            assert np.min(np.linalg.norm(curve - xy, axis=1)) <= 0.24
    axis = nodes["axes_1.xaxis"]
    actual = []
    for use in axis.findall(".//{*}use"):
        mark = nodes[use.get("{http://www.w3.org/1999/xlink}href")[1:]]
        ends = points(mark) + np.array([float(use.get("x")), float(use.get("y"))])
        assert len(ends) == 2
        mid = ends.mean(axis=0)
        angle = math.atan2(3798 * 0.12 - mid[1], mid[0] - 4107 * 0.12)
        actual.append((angle, ends, use))
    expected = sorted((r for r in rows if r["type"] == "tick"), key=lambda r: float(r["angle"]))
    assert len(actual) == len(expected)
    for (_, ends, use), row in zip(sorted(actual, key=lambda r: r[0]), expected, strict=True):
        pen(use, row)
        native = np.array([int(row[k]) for k in ("a_x", "a_y", "b_x", "b_y")]).reshape(2, 2) * 0.12
        error = min(np.max(np.abs(ends - native)), np.max(np.abs(ends - native[::-1])))
        assert error <= 0.14


@pytest.mark.parametrize(
    ("case", "end", "step", "count", "mode", "minor"),
    [
        ("PartialArc", 23.8, 10, 2, 1, 1),
        ("Rounded", 100, 10, 7, 1, 1),
        ("One", 100, 10, 1, 1, 3),
        ("Subdivide", 100, 10, 6, 1, 4),
        ("Dense", 100, 10, 6, 1, 21),
        ("NoMinors", 100, 10, 6, 1, 0),
    ],
)
def test_dial_outer_arc_and_subdivisions_follow_the_native_scale(
    project, case, end, step, count, mode, minor
):
    c, _ = project
    source = _dial_tick_source(
        (FIXTURES / "Speedometer.opju").read_bytes(), end, step, count, mode, minor
    )
    response = c.post("/api/assets/import?name=Rim.opju", data=source)
    assert response.status_code == 201, response.json
    panel = response.json["imported_chart"]
    hot = _render(c, panel["chart"], panel["overrides"], file=response.json["id"])
    _compare_dial_rim(hot["svg"], case)


def test_dial_native_rim_and_short_marks_share_the_editable_pen(project):
    c, _ = project
    raw = (FIXTURES / "Speedometer.opju").read_bytes()
    url = "/api/assets/import?name=Dial.opju"
    for case, gid, change, style in [
        ("Original", "axes_1", {}, True),
        ("Blue", "axes_1", {"spine_top_color": "#2762a9"}, True),
        ("Wide", "axes_1.xticks", {"minor_width": 4}, False),
        ("Off", "axes_1", {"spine_top": False}, True),
        ("BothWays", "axes_1.xticks", {"direction": "inout"}, False),
        ("Reverse", "axes_1.xticks", {"direction": "out"}, False),
        (
            "NoMinors",
            "axes_1.xticks",
            {"major_step": 20, "direction": "in", "minor_visible": False},
            False,
        ),
        ("Step20", "axes_1.xticks", {"minor_visible": True}, False),
    ]:
        response = c.post(url, data=raw)
        assert response.status_code in (200, 201), response.json
        panel = response.json["imported_chart"]
        edits = [*panel["overrides"], *(dict(gid=gid, prop=k, value=v) for k, v in change.items())]
        if case == "BothWays":
            edits.append(dict(gid="axes_1", prop="spine_top", value=True))
        hot = _render(c, panel["chart"], edits, file=response.json["id"])
        _compare_dial_rim(
            hot["svg"], case, color=None if style else "#2762a9", width_pt=None if style else 4
        )
        if not change:
            continue
        saved = post_origin_copy(
            c, response.json["id"], panel, chart=panel["chart"], patches=edits, render=hot
        )
        assert saved.status_code == 201, saved.json
        raw = read_origin_copy(saved.json)
        reopened = c.post(url, data=raw)
        assert reopened.status_code == 201, reopened.json
        page = reopened.json["imported_chart"]
        assert page["chart"]["model"]["dataset"] == panel["chart"]["model"]["dataset"]
        rim = page["chart"]["model"]["axes"][1]["polar"]["angular_ticks"]["rim"]
        if case == "Wide":
            assert rim["linewidth"] == 4
        assert rim["color"].lower() == "#2762a9"
        cold = _render(c, page["chart"], page["overrides"], file=reopened.json["id"])
        assert hot["svg"] == cold["svg"]
