"""A worksheet row sets one map location and the consecutive Y columns form its stack."""

from io import BytesIO
from pathlib import Path
from xml.etree import ElementTree as ET

import numpy as np
import pytest
from PIL import Image

from support.origin_http import (
    post_origin_binding,
    post_origin_copy,
    read_origin_copy,
    worksheet_tsv,
)
from tavotto.engine import chartbars, opju, originbarmap, originchart
from test_chart_native_api import NUMBER, _render, project as _native_project

project = _native_project
FIXTURES = Path(__file__).parent / "fixtures/origin/originlab"
COLORS = ["#f14040", "#1a6fdf", "#37ad6b"]


def _rects(svg, colors, labels):
    root = ET.fromstring(svg)
    texts = [e.text for e in root.findall(".//{*}text")]
    assert all(label in texts for label in [*labels, "Longitude", "Latitude"])
    result = []
    for i, color in enumerate(colors):
        series = []
        for j in range(10):
            p = root.find(f".//*[@id='axes_0.barseries_{i}.bar_{j}']/{{*}}path")
            assert color in p.get("style") and "stroke: #000000" in p.get("style")
            xy = np.array(NUMBER.findall(p.get("d")), dtype=float).reshape(-1, 2)
            series.append([*xy.min(0), *xy.max(0)])
        result.append(series)
    return np.array(result)


def _geometry(rects, data, normalized, *, xlim=(-125, -65), ylim=(26, 46)):
    xs, ys, *values = (np.array(data["Book1_" + k]) for k in "ABCDE")
    totals = np.sum(values, axis=0)
    left, top, width, height = 138.24, 68.4, 526.08, 424.32
    cx = left + (xs - xlim[0]) * width / (xlim[1] - xlim[0])
    cy = top + (ylim[1] - ys) * height / (ylim[1] - ylim[0])
    heights = np.array(values) * 0.15 * height / (totals if normalized else totals.max())
    bottom = cy + heights.sum(0) / 2
    for rect, h in zip(rects, heights, strict=True):
        assert rect == pytest.approx(
            np.column_stack([cx - 0.01 * width, bottom - h, cx + 0.01 * width, bottom]), abs=2e-6
        )
        bottom -= h


def _check_authored_graph(raw, rects):
    # This independent reference is the Origin author's own saved Graph1 thumbnail.
    (_, _, layers, end), *_ = originchart.select_page(raw, "Graph1")
    [(start, stop)] = opju.graph_preview_spans(sorted(opju.preview_directory(raw)[2]), layers, end)
    with Image.open(BytesIO(raw[start:stop])) as image:
        pixels = np.asarray(image.convert("RGB"), dtype=int)
    h, w, _ = pixels.shape
    projected = rects * [w / 771.84, h / 590.76, w / 771.84, h / 590.76]
    palette = [np.frombuffer(bytes.fromhex(c[1:]), dtype=np.uint8) for c in COLORS]
    for row in projected.transpose(1, 0, 2):
        cx = round((row[0, 0] + row[0, 2]) / 2 - 0.5)
        middle = pixels[:, cx]
        lo, hi = round(row[:, 1].min()) - 2, round(row[:, 3].max()) + 2
        ink = np.flatnonzero(np.ptp(middle[lo:hi], axis=1) > 45) + lo
        assert [ink.min(), ink.max() + 1] == pytest.approx([row[-1, 1], row[0, 3]], abs=0.8)
        cy = round((row[-1, 1] + row[0, 3]) / 2 - 0.5)
        horizontal = np.flatnonzero(np.ptp(pixels[cy, cx - 4 : cx + 5], axis=1) > 45) + cx - 4
        if not len(horizontal):
            horizontal = (
                np.flatnonzero(np.ptp(pixels[cy + 1, cx - 4 : cx + 5], axis=1) > 45) + cx - 4
            )
        assert (horizontal.min() + horizontal.max() + 1) / 2 == pytest.approx(
            (row[0, 0] + row[0, 2]) / 2, abs=0.5
        )
        for rect, color in zip(row, COLORS, strict=True):
            if rect[3] - rect[1] >= 2:
                y = int((rect[1] + rect[3]) / 2)
                closest = min(range(3), key=lambda i: np.linalg.norm(middle[y] - palette[i]))
                assert COLORS[closest] == color


@pytest.mark.parametrize(
    ("name", "normalized"), [("StackedBarMap", False), ("PStackedBarMap", True)]
)
def test_graph_page_source_edits_and_reopen(project, name, normalized):
    client, _ = project

    def upload(raw):
        result = client.post(f"/api/assets/import?name={name}.opju&page=Graph1", data=raw)
        assert result.status_code == 201, result.get_json()
        obj = result.get_json()
        return obj["id"], obj["imported_chart"]

    source = (FIXTURES / (name + ".opju")).read_bytes()
    asset, page = upload(source)
    chart = page["chart"]
    assert page["omissions"] == ["bar_map_appearance"]
    spec = chart["model"]["series"][0]["anchored_stack"]
    assert spec["members"] == ["Book1_C", "Book1_D", "Book1_E"]
    assert spec["anchor_y"] == "Book1_B" and spec["normalize"] is normalized
    rects = _rects(_render(client, chart, page["overrides"], file=asset)["svg"], COLORS, "ABC")
    values = {k: v.copy() for k, v in chart["model"]["dataset"]["columns"].items()}
    _geometry(rects, values, normalized)
    _check_authored_graph(source, rects)
    # Moving the data axes moves the map centres while their page-relative sizes stay fixed.
    xlim, ylim = [-55, -135], [50, 20]
    zoom = [
        *page["overrides"],
        dict(gid="axes_0", prop="xlim", value=xlim),
        dict(gid="axes_0", prop="ylim", value=ylim),
    ]
    changed = _render(client, chart, zoom, file=asset)
    _geometry(_rects(changed["svg"], COLORS, "ABC"), values, normalized, xlim=xlim, ylim=ylim)
    values["Book1_D"][0] = 24
    values["Book1_A"][1] = -100
    tsv = worksheet_tsv(values)
    bound = post_origin_binding(
        client, asset, chart, dataset_text=tsv, depth_headers={"Book1_E": {"label": "Canopy"}}
    )
    assert bound.status_code == 200, bound.get_json()
    chart = bound.get_json()
    edits = [
        *page["overrides"],
        dict(gid="axes_0.barseries_1", prop="facecolor", value="#8044C7"),
        dict(gid="axes_0.legend.texts_1", prop="text", value="Group B"),
    ]
    colors, labels = [COLORS[0], "#8044c7", COLORS[2]], ["A", "Group B", "Canopy"]
    hot = _render(client, chart, edits, file=asset)
    _geometry(_rects(hot["svg"], colors, labels), values, normalized)
    saved = post_origin_copy(client, asset, page, chart=chart, patches=edits, render=hot)
    assert saved.status_code == 201, saved.get_json()
    obj = saved.get_json()
    asset, reopened = upload(read_origin_copy(obj))
    assert reopened["chart"]["model"]["dataset"]["columns"] == values
    third_entry = reopened["chart"]["binding"]["legend"][0]["entries"][2]
    assert third_entry["worksheet_label"]["column"] == "Book1_E"
    assert reopened["chart"]["model"]["column_metadata"]["Book1_E"]["label"] == "Canopy"
    cold = _render(client, reopened["chart"], reopened["overrides"], file=asset)
    _geometry(_rects(cold["svg"], colors, labels), values, normalized)


@pytest.mark.parametrize("caption", ["Control panel", ""])
def test_axes_only_sibling_keeps_native_titles_and_unattached_key(project, caption):
    client, _ = project
    source = (FIXTURES / "PStackedBarMap.opju").read_bytes()

    def upload(raw):
        result = client.post("/api/assets/import?name=Map.opju&page=Graph2", data=raw)
        assert result.status_code == 201, result.get_json()
        obj = result.get_json()
        return obj["id"], obj["imported_chart"]

    asset, page = upload(source)
    chart = page["chart"]
    model = chart["model"]
    assert model["series"] == [] and model["dataset"] == {"columns": {}}
    assert page["omissions"] == ["text_appearance"]
    key = chart["binding"]["legend"][0]
    assert key["axes"] == model["axes"][0]["id"]
    assert key["entries"] == [{"index": 0, "label": "% (1)", "sample": "none"}]
    original = _render(client, chart, page["overrides"], file=asset)
    root = ET.fromstring(original["svg"])
    assert {"X Axis Title", "Y Axis Title", "% (1)"} <= {t.text for t in root.findall(".//{*}text")}
    # The author's preview independently places the two black axis strokes.
    (_, header, layers, end), *_ = originchart.select_page(source, "Graph2")
    [(begin, stop)] = opju.graph_preview_spans(
        sorted(opju.preview_directory(source)[2]), layers, end
    )
    with Image.open(BytesIO(source[begin:stop])) as thumb:
        ink = np.asarray(thumb.convert("L")) < 200
    height, width = ink.shape
    factor = opju.uint16(header, 87) / 72
    sx, sy = width * factor / opju.uint16(header, 35), height * factor / opju.uint16(header, 37)
    x, y, w, h = model["axes"][0]["rect"]
    assert (np.argmax(ink.sum(axis=0)), np.argmax(ink.sum(axis=1))) == pytest.approx(
        (x * sx, (y + h) * sy), abs=1
    )
    patches = [
        *page["overrides"],
        dict(gid="axes_0.xlabel", prop="text", value="Exposure (h)"),
        dict(gid="axes_0", prop="xlim", value=[-5, 45]),
        dict(gid="axes_0.legend.texts_0", prop="text", value=caption),
        dict(gid="axes_0.legend", prop="edgecolor", value="#12825A"),
        dict(gid="axes_0.legend", prop="loc_frac", value=[0.48, 0.21]),
    ]
    hot = _render(client, chart, patches, file=asset)
    copy = post_origin_copy(client, asset, page, chart=chart, patches=patches, render=hot)
    assert copy.status_code == 201, copy.get_json()
    receipt = copy.get_json()
    assert receipt["preview"] == "retained"
    saved = read_origin_copy(receipt)
    (_, saved_header, saved_layers, saved_end), *_ = originchart.select_page(saved, "Graph2")
    # With the alternate paper size active, Viewer moves the right and
    # bottom edges from (288, 476) to (836, 955) on open. Only pin that bit.
    assert header[138] == 0x98
    assert saved_header == header[:138] + b"\x18" + header[139:]
    assert opju.fixed_page_edit(saved, saved_header, (0, saved_layers[0])) is None
    [saved_preview] = opju.graph_preview_spans(
        sorted(opju.preview_directory(saved)[2]), saved_layers, saved_end
    )
    assert saved[slice(*saved_preview)] == source[begin:stop]
    asset, cold = upload(saved)
    refreshed = cold["chart"]["model"]
    assert refreshed["series"] == [] and refreshed["dataset"] == {"columns": {}}
    assert refreshed["axes"][0]["xlim"] == [-5, 45]
    row = cold["chart"]["binding"]["legend"][0]["entries"][0]
    assert row == {"index": 0, "label": caption, "sample": "none"}
    rendered = _render(client, cold["chart"], cold["overrides"], file=asset)
    for result in (hot, rendered):
        nodes = ET.fromstring(result["svg"])
        texts = {t.text for t in nodes.findall(".//{*}text")}
        assert {"Exposure (h)", "Y Axis Title"} <= texts and "% (1)" not in texts
        if caption:
            assert caption in texts

    def sibling(raw):
        return originchart.import_view(raw, originchart.select_page(raw, "Graph1"), model["engine"])

    assert sibling(source) == sibling(saved)


def test_custom_page_pin_needs_a_matching_size_record_and_real_edits():
    from tavotto.engine import originwrite

    raw = (FIXTURES / "PStackedBarMap.opju").read_bytes()
    (_, header, _, _), _, _, props = originchart.select_page(raw, "Graph2")
    span = props["Graph2"]
    edit = opju.fixed_page_edit(raw, header, span)
    assert edit is not None
    assert opju.fixed_page_edit(raw, header, props["Graph1"]) is None
    assert opju.fixed_page_edit(raw, header[:139], span) is None
    assert opju.fixed_page_edit(raw, header[:139] + header[87:91], span) is None
    assert opju.fixed_page_edit(raw, header, (span[0], span[1] - 80)) is None
    plan = originwrite.plan_records(raw, {}, {}, [], [], fixed_page_edit=edit)
    assert plan.apply(raw) == raw


def test_empty_plot_list_requires_its_own_native_terminator():
    raw = (FIXTURES / "PStackedBarMap.opju").read_bytes()
    (_, _, (start,), end), *_ = originchart.select_page(raw, "Graph2")
    assert opju.empty_cartesian_plots(raw, start, end)
    first_axis = opju.AXIS_FORMAT.search(raw, start, end).start()
    damaged = bytearray(raw)
    damaged[first_axis - 8] = 1
    assert not opju.empty_cartesian_plots(damaged, start, end)
    with pytest.raises(opju.OriginFormatError, match="No supported plots"):
        originchart.import_view(bytes(damaged), originchart.select_page(raw, "Graph2"), {})
    (_, _, (start,), end), *_ = originchart.select_page(raw, "Graph1")
    assert not opju.empty_cartesian_plots(raw, start, end)


def test_stack_scaling_zeros_and_widely_separated_observations():
    data = {"a": [0, 1e-300, 1e308], "b": [0, 2e-300, 1e308]}
    result = chartbars.anchored_segments(data, ["a", "b"], 0.3, True)
    assert result["a"][1] == pytest.approx([0, 0.1, 0.15])
    assert result["b"][1] == pytest.approx([0, 0.2, 0.15])
    result = chartbars.anchored_segments(data, ["a", "b"], 0.3, False)
    assert result["a"][1] == pytest.approx([0, 0, 0.15])
    assert result["b"][1] == pytest.approx([0, 0, 0.15])


def test_unresolved_native_column_in_middle_of_bound_range():
    raw = (FIXTURES / "StackedBarMap.opju").read_bytes()
    (_, _, (layer,), stop), ids, records, _ = originchart.select_page(raw, "Graph1")
    record, _, end = next(opju.plot_headers(raw, layer, stop))
    del records["Book1_D"]
    with pytest.raises(opju.OriginFormatError, match="Incomplete bar map component range"):
        originbarmap.read(raw, record, end, stop, ids, records)
