"""Cross-check worksheet-driven rings against Origin Viewer 10.4 vector draws."""

import csv
import math
import re
import struct
import xml.etree.ElementTree as ET
from hashlib import sha256
from pathlib import Path

import pytest

from support.origin_http import post_origin_binding, post_origin_copy, read_origin_copy
from tavotto.engine import opju, originchart, originpie, originwrite
from test_chart_native_api import _render, project as _native_project

project = _native_project
FIXTURES = Path(__file__).parent / "fixtures/origin/originlab"
DEVICE_PT = 72 / 600


def _reference(name, case):
    with (FIXTURES / f"sunburst-{name}-viewer.tsv").open(encoding="utf-8") as file:
        return [row for row in csv.DictReader(file, delimiter="\t") if row["case"] == case]


def _compare(svg, case):
    root = ET.fromstring(svg)
    assert root.get("viewBox") == "0 0 650.52 561.84"
    sectors = _reference("sectors", "Source" if case == "Offset" else case)
    groups = [g for g in root.iter() if re.fullmatch(r"axes_0\.patches_\d+", g.get("id", ""))]
    assert len(groups) == len(sectors) == (63 if case == "Merged" else 64)
    for group in groups:
        path = group.find("{*}path")
        style = path.get("style")
        assert "stroke: #ffffff" in style and "stroke-width: 0.5" in style
        color = re.search(r"fill: (#[a-f0-9]{6})", style)[1]
        outer, inner = (
            [float(v) for v in re.findall(r"[-\d.]+", edge)] for edge in path.get("d").split(" L ")
        )
        endpoints = [*outer[:2], *outer[-2:], *inner[:2], *inner[-2:]]
        fields = ("x0", "y0", "x1", "y1", "inner_x1", "inner_y1", "inner_x0", "inner_y0")
        [native] = [
            row
            for row in sectors
            if row["fill"] == color
            and endpoints == pytest.approx([float(row[k]) * DEVICE_PT for k in fields], abs=0.25)
        ]
        sectors.remove(native)

    labels = {
        t.text: t for g in root.iter() if ".ring_" in g.get("id", "") for t in g.findall("{*}text")
    }
    assert len(labels) == len(groups)
    if case == "Merged":
        assert "C2 | 10.1" in labels and "C2 | 10.2" not in labels
        return
    ticks = [t.text for t in root.findall(".//{*}text") if t.text not in labels]
    assert ticks == "10.00 12.04 14.08 16.12 18.16 20.20 22.24 24.28 26.32 28.36 30.40".split()
    reference = _reference("labels", case)
    assert len(reference) == (64 if case in ("Source", "Offset") else 2)
    for row in reference:
        text = labels[row["text"]]
        style = text.get("style")
        ink = re.search(r"fill: (#[a-f0-9]{6})", style)
        assert (ink[1] if ink else "#000000") == row["ink"]
        assert ("font-weight: 700" in style) == bool(int(row["bold"]))
        em = float(row["size"]) * DEVICE_PT
        assert float(re.search(r"font-size: ([\d.]+)px", style)[1]) == pytest.approx(em, abs=0.25)
        turn = re.search(r"rotate\(([-\d.]+)", text.get("transform", ""))
        rotation = float(row["rotation"])
        assert abs(((float(turn[1]) if turn else 0) - rotation + 180) % 360 - 180) <= 1
        angle = math.radians(rotation)
        dx = float(text.get("x")) - float(row["x"]) * DEVICE_PT
        dy = float(text.get("y")) - float(row["y"]) * DEVICE_PT
        # Native DriverString records every character origin; the SVG anchors at
        # the run midpoint. Bound its last glyph by one em and compare baselines.
        remaining = (
            dx * math.cos(angle)
            + dy * math.sin(angle)
            - float(row["advance_to_last"]) * DEVICE_PT / 2
        )
        assert 0 <= remaining <= em / 2
        assert abs(dy * math.cos(angle) - dx * math.sin(angle)) <= 0.5


def _open(client, raw, name, page_name="Graph1"):
    response = client.post(
        "/api/assets/import", query_string=dict(name=name, page=page_name), data=raw
    )
    # Reimporting the same declarative SVG can reuse the existing asset.
    assert response.status_code in (200, 201), response.json
    page = response.json["imported_chart"]
    assert page["origin_source"]["sha256"] == sha256(raw).hexdigest()
    return response.json["id"], page


@pytest.mark.parametrize(
    ("name", "label", "requested", "shown"),
    [
        ("csunburst", "ring_1_label_0", 15, 15.6),
        ("gradSunburst", "ring_1_label_0", 15, 15.4),
        ("PieCat", "sector_label_0", 17.5, 18),
    ],
)
def test_sector_font_size_requires_a_representable_preview(project, name, label, requested, shown):
    client, root = project
    raw = (FIXTURES / f"{name}.opju").read_bytes()
    page_name = next(iter(originchart._project_pages(raw)))
    fid, original = _open(client, raw, "Original.opju", page_name)
    gid = "axes_0." + label
    chart = original["chart"]

    def save(edit):
        patches = [*original["overrides"], edit]
        hot = _render(client, chart, patches, file=fid)
        response = post_origin_copy(client, fid, original, chart=chart, patches=patches, render=hot)
        return hot, response

    before = set(root.rglob("*.opju"))
    wanted, rejected = save(dict(gid=gid, prop="fontsize", value=requested))
    assert rejected.status_code == 409 and rejected.json["code"] == "origin_copy_sector_size"
    assert set(root.rglob("*.opju")) == before
    suggested = rejected.json["params"]["patches"]
    assert suggested == [dict(gid=gid, prop="fontsize", value=shown)]
    hot, saved = save(suggested[0])
    assert hot["svg"] != wanted["svg"]
    assert saved.status_code == 201, saved.json
    candidate = read_origin_copy(saved.json)
    assert (
        candidate != raw and next(root.rglob(sha256(raw).hexdigest() + ".opju")).read_bytes() == raw
    )
    fid, cold = _open(client, candidate, "Reopened.opju", page_name)
    reopened = _render(client, cold["chart"], cold["overrides"], file=fid)
    assert reopened["svg"] == hot["svg"]


@pytest.mark.parametrize("case", ["Edited", "Merged", "Recolored", "Annular"])
def test_hierarchical_worksheet_edits_and_native_label_owners(project, case):
    client, _ = project
    fid, page = _open(client, (FIXTURES / "csunburst.opju").read_bytes(), "Original.opju")
    assert page["omissions"] == []
    chart = page["chart"]
    model = chart["model"]
    series = model["series"][0]
    if case == "Annular":
        series["pie"].update(hole_fraction=0.25, ring_gap=0.1)
    if case == "Edited":
        _compare(_render(client, chart, page["overrides"], file=fid)["svg"], "Source")
    columns = {key: values.copy() for key, values in model["dataset"]["columns"].items()}
    middle, leaf = series["pie"]["subcategories"]
    if case != "Merged":
        columns[series["x"]][0], columns[middle][0], columns[series["y"]][0] = "A2", "B4", 28
    else:
        columns[leaf][0] = "C2"
    rows = [columns.keys(), *zip(*columns.values(), strict=True)]
    bound = post_origin_binding(
        client, fid, chart, dataset_text="\n".join("\t".join(map(str, row)) for row in rows)
    )
    assert bound.status_code == 200, bound.json
    edits = page["overrides"].copy()
    if case != "Merged":
        edits.extend(
            [
                dict(gid="axes_0.ring_1_label_1", prop="text", value="Branch"),
                dict(gid="axes_0.ring_3_label_0", prop="text", value="Observation"),
                dict(gid="axes_0.ring_3_label_0", prop="color", value="#a53474"),
                dict(gid="axes_0.ring_3_label_0", prop="fontsize", value=18),
                dict(gid="axes_1.colorbar", prop="outline_width", value=2),
            ]
        )
    if case == "Recolored":
        edits.append(dict(gid="axes_1.colorbar", prop="cmap", value="viridis"))
    hot = _render(client, bound.json, edits, file=fid)
    _compare(hot["svg"], case)
    save = post_origin_copy(client, fid, page, chart=bound.json, patches=edits, render=hot)
    assert save.status_code == 201, save.json
    copy = read_origin_copy(save.json)
    reopened_id, cold = _open(client, copy, "Reopened.opju")
    assert cold["chart"]["model"]["dataset"]["columns"] == columns
    if case == "Annular":
        pie = cold["chart"]["model"]["series"][0]["pie"]
        assert (pie["hole_fraction"], pie["ring_gap"]) == (0.25, 0.1)
    _compare(_render(client, cold["chart"], cold["overrides"], file=reopened_id)["svg"], case)


@pytest.mark.parametrize(
    "hole,spacing,native_radii",
    [
        (20, 2500, [(360.11, 856.66), (831.75, 1328.31), (1303.40, 1800.07)]),
        (20, 50_000, [(360, 1800)] * 3),
        (40, 0, [(720.14, 1080.16), (1079.99, 1440.18), (1440.17, 1800.07)]),
    ],
)
def test_import_native_hole_and_overlap(project, hole, spacing, native_radii):
    client, _ = project
    source = _ring_source(hole, spacing)
    fid, page = _open(client, source, "Rings.opju")
    (_, _, (layer,), _), *_ = originchart.select_page(source, "Graph1")
    chart = page["chart"]
    pie = chart["model"]["series"][0]["pie"]
    assert (pie["hole_fraction"], pie.get("ring_gap", 0)) == (hole / 100, -spacing / 50_000)
    root = ET.fromstring(_render(client, chart, page["overrides"], file=fid)["svg"])
    bounds = opju.layer_bounds(opju.sparse(source, layer, 370))
    cx, cy = (bounds[0] + bounds[2]) / 2, (bounds[1] + bounds[3]) / 2
    for i in range(64):
        path = root.find(f".//*[@id='axes_0.patches_{i}']/{{*}}path")
        outer, inner = path.get("d").split(" L ")
        measured = []
        for arc in (inner, outer):
            x, y = map(float, re.findall(r"[-\d.]+", arc)[:2])
            measured.append(math.hypot(x / DEVICE_PT - cx, y / DEVICE_PT - cy))
        assert measured == pytest.approx(native_radii[0 if i < 4 else 1 if i < 16 else 2], abs=2)


def _ring_source(hole, spacing):
    source = (FIXTURES / "csunburst.opju").read_bytes()
    (_, _, (layer,), stop), *_ = originchart.select_page(source, "Graph1")
    changes = {}
    for _, start, _ in opju.plot_headers(source, layer, stop):
        originwrite.replace_header_fields(
            source,
            changes,
            opju.record_frame(source, start),
            [
                (165, b"\0", bytes([hole])),
                (278, bytes(4), struct.pack("<i", spacing)),
            ],
        )
    return originwrite._assemble(source, changes)


def test_saved_panel_retains_its_displayed_ring_spacing(project, monkeypatch):
    client, _ = project
    raw = _ring_source(0, -5000)
    reader = originpie.read_hierarchy

    def archived_reader(*args, **kwargs):
        result = reader(*args, **kwargs)
        del result[0]["pie"]["ring_gap"]
        return result

    with monkeypatch.context() as old:
        old.setattr(originpie, "read_hierarchy", archived_reader)
        fid, page = _open(client, raw, "Earlier.opju")
    chart = page["chart"]
    hot = _render(client, chart, page["overrides"], file=fid)
    save = post_origin_copy(client, fid, page, chart=chart, patches=page["overrides"], render=hot)
    assert save.status_code == 201, save.json
    saved = read_origin_copy(save.json)
    reopened, cold = _open(client, saved, "Copy.opju")
    assert "ring_gap" not in cold["chart"]["model"]["series"][0]["pie"]
    _compare(_render(client, cold["chart"], cold["overrides"], file=reopened)["svg"], "Source")


def test_native_copy_requires_exact_radius_units(project):
    client, _ = project
    fid, page = _open(client, _ring_source(25, -5000), "Rings.opju")
    chart = page["chart"]
    chart["model"]["series"][0]["pie"]["hole_fraction"] = 0.255
    hot = _render(client, chart, page["overrides"], file=fid)
    response = post_origin_copy(
        client, fid, page, chart=chart, patches=page["overrides"], render=hot
    )
    assert response.status_code == 409
    assert response.json["code"] == "origin_copy_unavailable"


def test_literal_captions_keep_their_own_font_weight(project):
    client, _ = project
    source = (FIXTURES / "csunburst.opju").read_bytes()
    (_, _, (layer,), stop), *_ = originchart.select_page(source, "Graph1")
    locations = {}
    notes = originchart._texts(source, layer, stop, locations, {})
    changes = {}
    for key, literal in (("PIE_1", b"PlainRoot"), ("PIE_3_6", rb"\b(BoldLeaf)")):
        span = locations[key][0]
        changes[span] = originwrite._rewrite_text(
            source[slice(*span)], {(0, len(notes[key][0].encode())): literal}
        )
    fid, page = _open(client, originwrite._assemble(source, changes), "Weights.opju")
    assert page["omissions"] == []
    svg = ET.fromstring(_render(client, page["chart"], page["overrides"], file=fid)["svg"])
    # Viewer drew the first string in regular Arial and the other in bold Arial.
    labels = {t.text: t.get("style") for t in svg.findall(".//{*}text")}
    assert "font-weight: 700" not in labels["PlainRoot"]
    assert "font-weight: 700" in labels["BoldLeaf"]


def test_native_label_distance_uses_ring_thickness(project):
    client, _ = project
    source = (FIXTURES / "csunburst.opju").read_bytes()
    (_, _, (layer,), stop), *_ = originchart.select_page(source, "Graph1")
    changes = {}
    for _, start, end in opju.plot_headers(source, layer, stop):
        packet = bytearray(source[start:end])
        originwrite._replace_sparse(packet, 148, struct.pack("<h", 25), allow_resize=True)
        changes[opju.record_frame(source, start)] = (
            b"\x80" + opju.encode_varint(len(packet)) + packet
        )
    fid, page = _open(client, originwrite._assemble(source, changes), "Offset.opju")
    _compare(_render(client, page["chart"], page["overrides"], file=fid)["svg"], "Offset")


def _gradient_reference(part, case):
    with (FIXTURES / f"gradient-{part}-viewer.tsv").open(encoding="utf-8") as stream:
        return [r for r in csv.DictReader(stream, delimiter="\t") if r["case"] == case]


def _gradient_sectors(root, reference):
    wedges = [g for g in root.iter() if re.fullmatch(r"axes_0\.patches_\d+", g.get("id", ""))]
    assert len(reference) == len(wedges)
    for group, row in zip(wedges, reference, strict=True):
        path = group.find("{*}path")
        assert group.get("id") == "axes_0.patches_" + row["sector"]
        assert "fill: " + row["fill"] in path.get("style")
        outer, inner = (
            list(map(float, re.findall(r"[-\d.]+", arc))) for arc in path.get("d").split(" L ")
        )
        keys = ("x0", "y0", "x1", "y1", "inner_x1", "inner_y1", "inner_x0", "inner_y0")
        assert [*outer[:2], *outer[-2:], *inner[:2], *inner[-2:]] == pytest.approx(
            [float(row[key]) * DEVICE_PT for key in keys], abs=0.25
        )


def _gradient_labels(root, labels):
    for row in labels:
        gid = f"axes_0.ring_{row['depth']}_label_{row['row']}"
        text = root.find(f".//*[@id='{gid}']/{{*}}text")
        assert text is not None and text.text == row["text"]
        style = text.get("style")
        ink = re.search(r"fill: (#[a-f0-9]{6})", style)
        assert (ink[1] if ink else "#000000") == row["ink"]
        size = float(re.search(r"font-size: ([\d.]+)px", style)[1])
        assert size == pytest.approx(float(row["size"]) * DEVICE_PT, abs=0.25)
        turn = re.search(r"rotate\(([-\d.]+)", text.get("transform", ""))
        angle = int(row["rotation"])
        assert abs(((float(turn[1]) if turn else 0) - angle + 180) % 360 - 180) <= 1
        dx = float(text.get("x")) - float(row["x"]) * DEVICE_PT
        dy = float(text.get("y")) - float(row["y"]) * DEVICE_PT
        angle = math.radians(angle)
        assert abs(dy * math.cos(angle) - dx * math.sin(angle)) <= 0.5
        along = dx * math.cos(angle) + dy * math.sin(angle) - float(row["advance"]) * DEVICE_PT / 2
        assert 0 <= along <= size / 2


# Viewer 10.4 drew these keys for its substitute face, whose line is 1.33 em. Origin 2027
# draws them for the legend's own Arial (1.149 em), around the same centre: on this page
# a solid swatch is 34 px of 1600 there, and the Viewer height would make it 37.
VIEWER_KEY = 1.149 / 1.33


def _gradient_page(svg, case):
    root = ET.fromstring(svg)
    reference = _gradient_reference("sectors", case)
    assert len(reference) == 64
    _gradient_sectors(root, reference)
    labels = _gradient_reference("labels", case)
    assert len(labels) == {"Original": 62, "Edited": 1, "Moved": 0}[case]
    _gradient_labels(root, labels)
    legend = root.find(".//*[@id='axes_0.legend']")
    samples = [p for p in legend.findall(".//{*}path") if "fill: #" in p.get("style", "")]
    keys = _gradient_reference("legend", case)
    assert len(keys) == 4
    for label, swatch, row in zip(legend.findall(".//{*}text"), samples, keys, strict=True):
        assert label.text == row["text"] and "fill: " + row["fill"] in swatch.get("style")
        xy = list(map(float, re.findall(r"[-\d.]+", swatch.get("d"))))
        measured = [
            min(xy[::2]),
            min(xy[1::2]),
            max(xy[::2]),
            max(xy[1::2]),
            float(label.get("x")),
            float(label.get("y")),
        ]
        expected = {
            k: float(row[k]) * DEVICE_PT for k in ("left", "top", "right", "bottom", "x", "y")
        }
        trim = (expected["bottom"] - expected["top"]) * (1 - VIEWER_KEY) / 2
        expected["top"] += trim
        expected["bottom"] -= trim
        assert measured == pytest.approx(
            list(expected.values()), abs=1.2 if case == "Edited" else 0.5
        )


def test_inherited_colors_order_and_live_legend_in_native_copy(project):
    client, _ = project
    original = (FIXTURES / "gradSunburst.opju").read_bytes()
    fid, page = _open(client, original, "Gradient.opju")
    assert page["omissions"] == []
    model = page["chart"]["model"]
    _gradient_page(_render(client, page["chart"], page["overrides"], file=fid)["svg"], "Original")
    series = model["series"][0]
    primary, weight = series["x"], series["y"]
    leaf = series["pie"]["subcategories"][-1]
    assert series["pie"]["sector_order"][leaf][:4] == [0, 2, 3, 1]
    series["pie"].update(hole_fraction=0.25, ring_gap=0.1)
    series["pie"]["colors"][:2] = ["#345B9C", "#777777"]
    columns = {key: v.copy() for key, v in model["dataset"]["columns"].items()}
    columns[weight] = [i + 11 for i in range(48)]
    columns[primary] = ["Winter" if name == "Q1" else name for name in columns[primary]]
    columns[leaf] = ["Week 3" if name == "W3" else name for name in columns[leaf]]
    rows = [columns.keys(), *zip(*columns.values(), strict=True)]
    bound = post_origin_binding(
        client, fid, page["chart"], dataset_text="\n".join("\t".join(map(str, r)) for r in rows)
    )
    assert bound.status_code == 200, bound.json
    edits = [
        *page["overrides"],
        dict(gid="axes_0.legend", prop="fontsize", value=19.8),
        dict(gid="axes_0.legend.texts_3", prop="text", value="Last quarter"),
    ]
    for prop, value in (("text", "Third week"), ("color", "#731526"), ("fontsize", 15.4)):
        edits.append(dict(gid="axes_0.ring_3_label_2", prop=prop, value=value))
    hot = _render(client, bound.json, edits, file=fid)
    _gradient_page(hot["svg"], "Edited")
    response = post_origin_copy(client, fid, page, chart=bound.json, patches=edits, render=hot)
    assert response.status_code == 201, response.json
    data = read_origin_copy(response.json)

    def palettes(raw):
        (_, _, (layer,), stop), *_ = originchart.select_page(raw, "Graph1")
        return [
            originpie._root_colors(opju.plot_settings(raw, end, stop))[0]
            for _, _, end in opju.plot_headers(raw, layer, stop)
        ]

    root, *dormant = palettes(data)
    assert root == series["pie"]["colors"]
    assert dormant == palettes(original)[1:]
    fid, cold = _open(client, data, "Reopened.opju")
    assert cold["chart"]["model"]["dataset"]["columns"] == columns
    _gradient_page(_render(client, cold["chart"], cold["overrides"], file=fid)["svg"], "Edited")


def test_inherited_sunburst_viewport_keeps_rows_and_legend_attached(project):
    client, _ = project
    fid, page = _open(client, (FIXTURES / "gradSunburst.opju").read_bytes(), "Gradient.opju")
    chart = page["chart"]
    # Coordinates of the independently measured Viewer page, in its 600-dpi units.
    width, height = 6432, 4923
    position = [720 / width, (height - 4450) / height, 4650 / width, 3850 / height]
    edits = [*page["overrides"], dict(gid="axes_0", prop="position", value=position)]
    hot = _render(client, chart, edits, file=fid)
    _gradient_page(hot["svg"], "Moved")
    response = post_origin_copy(client, fid, page, chart=chart, patches=edits, render=hot)
    assert response.status_code == 201, response.json
    data = read_origin_copy(response.json)
    copy_id, cold = _open(client, data, "Moved.opju")
    assert chart["model"]["series"] == cold["chart"]["model"]["series"]
    _gradient_page(_render(client, cold["chart"], cold["overrides"], file=copy_id)["svg"], "Moved")


def _visible_ring_labels(root):
    return {
        (m[1], m[2])
        for group in root.iter()
        if (m := re.fullmatch(r"axes_0\.ring_(\d+)_label_(\d+)", group.get("id", "")))
        and group.find("{*}text") is not None
    }


def _measured_owners(case):
    return {
        (r["depth"], row)
        for r in _gradient_reference("visible-owners", case)
        for row in r["rows"].split()
    }


def _regroup_copy(client, fid, page, key, edits, *, caption=None):
    chart = page["chart"]
    model = chart["model"]
    columns = {name: list(values) for name, values in model["dataset"]["columns"].items()}
    for row, value in edits.items():
        columns[key][row] = value
    rows = [columns.keys(), *zip(*columns.values(), strict=True)]
    bound = post_origin_binding(
        client, fid, chart, dataset_text="\n".join("\t".join(map(str, row)) for row in rows)
    )
    assert bound.status_code == 200, bound.json
    patches = list(page["overrides"])
    if caption:
        patches.append(dict(gid="axes_0.ring_2_label_13", prop="text", value=caption))
    hot = _render(client, bound.json, patches, file=fid)
    response = post_origin_copy(client, fid, page, chart=bound.json, patches=patches, render=hot)
    assert response.status_code == 201, response.json
    data = read_origin_copy(response.json)
    cid, cold = _open(client, data, "Regrouped.opju")
    assert cold["omissions"] == [] and cold["chart"]["model"]["dataset"]["columns"] == columns
    return cid, cold, hot["svg"], data


@pytest.mark.parametrize(
    "case,level,edits,count",
    [
        ("Quarters", 0, dict.fromkeys(range(12, 24), "Q1"), 63),
        ("Months", 1, dict.fromkeys(range(4, 8), "Jan"), 59),
        ("AcrossLabel", 1, {13: "Mar"}, 65),
        ("OnlyLeaf", 2, dict.fromkeys(range(48), "All weeks"), 28),
    ],
)
def test_regrouped_native_sectors_and_row_owners(project, case, level, edits, count):
    client, _ = project
    source = (FIXTURES / "gradSunburst.opju").read_bytes()
    fid, page = _open(client, source, "Original.opju")
    series = page["chart"]["model"]["series"][0]
    key = [series["x"], *series["pie"]["subcategories"]][level]
    cid, cold, hot, saved = _regroup_copy(
        client, fid, page, key, edits, caption="Moved month" if case == "AcrossLabel" else None
    )
    reference = _gradient_reference("regroup", case)
    assert len(reference) == count
    for svg in (hot, _render(client, cold["chart"], cold["overrides"], file=cid)["svg"]):
        root = ET.fromstring(svg)
        _gradient_sectors(root, reference)
        legend = root.find(".//*[@id='axes_0.legend']")
        assert [t.text for t in legend.findall(".//{*}text")] == (
            ["Q1", "Q3", "Q4", "@@@"] if case == "Quarters" else ["Q1", "Q2", "Q3", "Q4"]
        )
        assert _visible_ring_labels(root) == _measured_owners(case)
        if case == "AcrossLabel":
            labels = _gradient_reference("labels", case)
            assert len(labels) == 1
            _gradient_labels(root, labels)
    if case == "Months":
        # A merged file can lack the five cached captions that its split restores.
        (_, _, (start,), stop), *_ = originchart.select_page(saved, "Graph1")
        locations = {}
        originchart._texts(saved, start, stop, locations, {}, sector_labels=True)
        removed = {}
        for name in ["PIE_2_5", *(f"PIE_3_{row + 1}" for row in edits)]:
            word, header = locations[name]
            first, _ = opju.record_frame(saved, header[0])
            assert saved[word[1] : word[1] + 4] == b"\n\0\0\0"
            removed[first, word[1] + 4] = b""
        uncached = _open(client, originwrite._assemble(saved, removed), "Uncached.opju")
        for source_id, merged in [(cid, cold), uncached]:
            restored_id, restored, _, _ = _regroup_copy(
                client, source_id, merged, key, dict.fromkeys(edits, "Feb")
            )
            _gradient_page(
                _render(client, restored["chart"], restored["overrides"], file=restored_id)["svg"],
                "Original",
            )


@pytest.mark.parametrize("case,percent", [("Root0", 0), ("Root3", 3)])
def test_root_plot_controls_visibility_on_every_ring(project, case, percent):
    client, _ = project
    fid, page = _open(client, (FIXTURES / "gradSunburst.opju").read_bytes(), "Original.opju")
    pie = page["chart"]["model"]["series"][0]["pie"]
    assert pie["min_label_percent"] == 0.5
    pie["min_label_percent"] = percent
    # The root palette and threshold are edits to the same native plot record.
    pie["colors"][0] = "#335577"
    key = pie["subcategories"][0]
    cid, cold, hot, _ = _regroup_copy(client, fid, page, key, {})
    reopened = cold["chart"]["model"]["series"][0]["pie"]
    assert reopened["min_label_percent"] == percent and reopened["colors"][0] == "#335577"
    for svg in (hot, _render(client, cold["chart"], cold["overrides"], file=cid)["svg"]):
        assert _visible_ring_labels(ET.fromstring(svg)) == _measured_owners(case)


@pytest.mark.parametrize("case", ["Weights", "Decimal"])
def test_native_label_threshold_boundary_after_editing_weights(project, case):
    client, _ = project
    fid, page = _open(client, (FIXTURES / "gradSunburst.opju").read_bytes(), "Original.opju")
    weight = page["chart"]["model"]["series"][0]["y"]
    weights = [4, 4.9, 4.99, 5, 5.01, 5.1, 5.99, 6, *([20] * 39)]
    if case == "Decimal":
        # Origin compares with the stored float, which is just above 0.3%.
        percent = struct.unpack("<f", struct.pack("<f", 0.3))[0]
        page["chart"]["model"]["series"][0]["pie"]["min_label_percent"] = percent
        weights = [2.99, 2.9999999, 3, 3.00000005, 3.000001, 3.01, *([20] * 41)]
    weights.append(1000 - sum(weights))
    cid, cold, hot, _ = _regroup_copy(client, fid, page, weight, dict(enumerate(weights)))
    for svg in (hot, _render(client, cold["chart"], cold["overrides"], file=cid)["svg"]):
        assert _visible_ring_labels(ET.fromstring(svg)) == _measured_owners(case)


def test_independent_label_visibility_keeps_native_archive_intact(project):
    from tavotto import app
    from tavotto.engine import documentassets

    client, root = project
    source = (FIXTURES / "gradSunburst.opju").read_bytes()
    fid, page = _open(client, source, "Original.opju")
    # This row is already below the threshold. The requested override would
    # otherwise disappear silently as soon as its next weight edit reveals it.
    edits = [*page["overrides"], dict(gid="axes_0.ring_3_label_32", prop="visible", value=False)]
    hot = _render(client, page["chart"], edits, file=fid)
    response = post_origin_copy(client, fid, page, chart=page["chart"], patches=edits, render=hot)
    assert response.status_code == 409 and "minimum percentage" in response.json["params"]["detail"]
    archive = documentassets.source_directory(root / "tavottofile", create=False)
    assert (archive / (page["origin_source"]["sha256"] + ".opju")).read_bytes() == source
    assert not list(app.project_export_dir().glob("*.opju"))


def test_archived_sector_order_accepts_a_regroup_that_matches_its_display(project, monkeypatch):
    client, _ = project
    source = (FIXTURES / "gradSunburst.opju").read_bytes()
    read_order = originpie.read_order

    def archived_order(raw, series, columns, records, notes, locations, layer_box, layout):
        found = {} if layout is None else layout
        read_order(raw, series, columns, records, notes, locations, layer_box, found)
        series["pie"]["sector_order"] = found["radial_source_order"]
        del series["pie"]["global_categories"], series["pie"]["continue_final_ramp"]

    current_labels = originpie.ring_labels

    def archived_labels(*args):
        pie, layout = args[-2:]
        found = {} if layout is None else layout
        policies, names = current_labels(*args[:-1], found)
        del pie["min_label_percent"]
        for depth, row in found.get("cached_hidden_labels", ()):
            policies[depth].setdefault("rows", {}).setdefault(row, {})["visible"] = False
        return policies, names

    with monkeypatch.context() as earlier:
        earlier.setattr(originpie, "read_order", archived_order)
        earlier.setattr(originpie, "ring_labels", archived_labels)
        fid, page = _open(client, source, "Archived.opju")
    key = page["chart"]["model"]["series"][0]["pie"]["subcategories"][0]
    _, _, svg, _ = _regroup_copy(client, fid, page, key, dict.fromkeys(range(4, 8), "Jan"))
    _gradient_sectors(ET.fromstring(svg), _gradient_reference("regroup", "Months"))


def test_native_copy_preserves_source_when_mixed_categories_split(project):
    from tavotto import app
    from tavotto.engine import documentassets

    client, root = project
    source = (FIXTURES / "gradSunburst.opju").read_bytes()
    fid, page = _open(client, source, "Gradient.opju")
    chart = page["chart"]
    model = chart["model"]
    columns = {key: list(values) for key, values in model["dataset"]["columns"].items()}
    leaf = model["series"][0]["pie"]["subcategories"][-1]
    columns[leaf][0] = "New group"
    rows = [columns.keys(), *zip(*columns.values(), strict=True)]
    bound = post_origin_binding(
        client, fid, chart, dataset_text="\n".join("\t".join(map(str, row)) for row in rows)
    )
    assert bound.status_code == 200, bound.json
    hot = _render(client, bound.json, page["overrides"], file=fid)
    response = post_origin_copy(
        client, fid, page, chart=bound.json, patches=page["overrides"], render=hot
    )
    assert response.status_code == 409 and response.json["code"] == "origin_copy_unavailable"
    assert "merging or splitting" in response.json["params"]["detail"]
    archive = documentassets.source_directory(root / "tavottofile", create=False)
    assert (archive / (page["origin_source"]["sha256"] + ".opju")).read_bytes() == source
    assert not list(app.project_export_dir().glob("*.opju"))


def test_stale_radial_order_is_rejected_before_native_copy():
    source = (FIXTURES / "gradSunburst.opju").read_bytes()
    layout = {}
    originchart.import_page(
        source, dict(matplotlib="m", numpy="n", tavotto="t"), page="Graph1", layout=layout
    )
    _, anchors = layout["radial_anchors"]
    frame, bounds, _, _ = anchors[3, 0]
    changes = {}
    originwrite.replace_header_fields(
        source, changes, frame, [(3, struct.pack("<4h", *bounds), struct.pack("<4h", 0, 0, 10, 20))]
    )
    with pytest.raises(opju.OriginFormatError, match="order differs"):
        originchart.import_page(
            originwrite._assemble(source, changes),
            dict(matplotlib="m", numpy="n", tavotto="t"),
            page="Graph1",
        )
