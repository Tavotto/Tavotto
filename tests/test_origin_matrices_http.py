"""Origin HTTP tests for heatmaps, colour scales, matrix labels and cell edits."""

from __future__ import annotations

import base64
import copy
import io
import math
import re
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
from tavotto.engine import opju, originchart, originsave, originwrite
from test_chart_native_api import (
    NS,
    NUMBER,
    _element,
    _native_graph_preview,
    _png,
    _png_on_white,
    _render,
    _values,
    project as _native_project,
)

project = _native_project


def test_origin_matrix_without_scale_replays_palette_on_the_image(project):

    client, _ = project
    raw = (Path(__file__).parent / "fixtures" / "origin" / "flights.opju").read_bytes()
    [(_, _, [layer], stop)], _, _ = opju.read_graphs(raw)
    objects = {
        bytes(h[70:85]).split(b"\0")[0]: opju.record_frame(raw, start)[0]
        for h, start, _ in opju.framed_prefixes(raw, layer, stop, 85)
    }
    # Remove the complete colour-scale object, retaining the following native
    # plot settings. The source still has all 144 cells and all palette bins.
    source = originwrite._assemble(raw, {(objects[b"SPECTRUM1"], objects[b"_226"]): b""})

    def upload(data):
        response = client.post("/api/assets/import?name=matrix.opju", data=data)
        assert response.status_code == 201, response.get_json()
        return response.get_json()

    asset = upload(source)
    panel = asset["imported_chart"]
    assert panel["chart"]["model"]["axes"][0]["mirrored_axis_pens"].keys() == {"x", "y"}
    edits = panel["overrides"] + [{"gid": "axes_0.images_0", "prop": "cmap", "value": "plasma"}]
    hot = _render(client, panel["chart"], edits, file=asset["id"])
    assert not any(e["gid"].startswith("axes_1") for e in hot["manifest"]["elements"])
    saved = post_origin_copy(
        client, asset["id"], panel, chart=panel["chart"], patches=edits, render=hot
    )
    assert saved.status_code == 201, saved.get_json()
    result = saved.get_json()
    copy = upload(read_origin_copy(result))
    reopened = copy["imported_chart"]
    model = reopened["chart"]["model"]
    assert model["dataset"] == panel["chart"]["model"]["dataset"]
    assert model["series"][0]["image_spec"]["palette"] == "plasma"
    assert "colorbar_rect" not in model["series"][0]["image_spec"]
    before, _ = _png(client, panel["chart"], edits, file=asset["id"], expected_size=None)
    after, _ = _png(
        client, reopened["chart"], reopened["overrides"], file=copy["id"], expected_size=None
    )
    assert before["png"] == after["png"]


def test_named_heatmap_preserves_simultaneous_header_cell_and_palette_edits(project):
    client, _ = project
    source = Path(__file__).parent / "fixtures/origin/originlab/HeatmapGroup.opju"
    raw = source.read_bytes()

    upload = partial(import_origin_page, client, "grouped.opju")

    file, panel = upload(raw)
    chart = panel["chart"]
    expected = copy.deepcopy(chart["model"]["dataset"])
    series = chart["model"]["series"][0]
    groups = series["image_spec"]["cell_groups"]
    cols = expected["columns"]
    # Both properties live in one header on disk. The two row properties have
    # separate native owners (a shared text pool and a categorical column).
    cols[groups["label_columns"]["x"]][2] = "kidney 3"
    cols[groups["x"]][2] = "col"
    cols[groups["label_columns"]["y"]][0] = "sample A"
    cols[groups["y"]][1] = "bc"
    rows = expected["grids"][series["grid"]]["values"]
    rows[0][0], rows[-1][-1] = -0.95, 0.05
    response = post_origin_binding(
        client,
        file,
        chart,
        grid_id=series["grid"],
        grid_text="\n".join("\t".join(map(str, row)) for row in rows),
        dataset_text=worksheet_tsv(cols, pad=True),
    )
    assert response.status_code == 200, response.get_json()
    edited = response.get_json()
    assert edited["model"]["dataset"] == expected
    patches = [*panel["overrides"], dict(gid="axes_0.fill_0", prop="cmap", value="viridis")]
    hot = _render(client, edited, patches, file=file)
    result = post_origin_copy(client, file, panel, chart=edited, patches=patches, render=hot)
    assert result.status_code == 201, result.get_json()
    saved = result.get_json()
    native = read_origin_copy(saved)
    cold_file, cold = upload(native)
    assert cold["chart"]["model"]["dataset"] == expected
    assert cold["chart"]["model"]["series"][0]["image_spec"]["palette"] == "viridis"
    hot_png, _ = _png(client, edited, patches, file=file, expected_size=None)
    cold_png, _ = _png(client, cold["chart"], cold["overrides"], file=cold_file, expected_size=None)
    assert hot_png["png"] == cold_png["png"]


def test_shared_origin_cell_refreshes_dependent_graph_pages_atomically(project, monkeypatch):

    client, _ = project
    raw = (
        Path(__file__).parent / "fixtures/origin/originlab/HeatmapGroup_Preview.opju"
    ).read_bytes()
    asset = client.post("/api/assets/import?name=Six.opju&page=Graph4", data=raw).get_json()
    panel, file = asset["imported_chart"], asset["id"]
    chart, edits = panel["chart"], panel["overrides"]
    rows = copy.deepcopy(chart["model"]["dataset"]["grids"]["grid1"]["values"])
    assert rows[1][2] == 990
    rows[1][2] = 1050
    bound = post_origin_binding(
        client,
        file,
        chart,
        grid_id="grid1",
        grid_text="\n".join("\t".join(map(str, row)) for row in rows),
    )
    assert bound.status_code == 200
    changed = bound.get_json()
    hot = _render(client, changed, edits, file=file)
    body = dict(
        id=file,
        chart=changed,
        patches=edits,
        chart_revision=hot["chart_revision"],
        origin_source=panel["origin_source"],
    )
    saved = client.post("/api/assets/origin-copy", json=body)
    assert saved.status_code == 201, saved.get_json()
    receipt = saved.get_json()
    dependent = {"Graph1", "Graph2", "Graph3", "Graph5"}
    assert receipt["sibling_previews"] == dict.fromkeys(dependent, "updated")
    directory = Path(receipt["export_dir"])
    dest = directory / receipt["file"]
    candidate = dest.read_bytes()

    def images(data):
        pointers = opju.preview_directory(data)[2]
        return [data[a:z] for a, z in pointers], {
            name: next(i for i, (a, z) in enumerate(pointers) if layers[-1] < a < z <= stop)
            for name, _, layers, stop in opju.read_graphs(data)[0]
        }

    before, owners = images(raw)
    after, reopened = images(candidate)
    assert owners == reopened and len(before) == len(after) == 8
    assert {i for i, (a, b) in enumerate(zip(before, after, strict=True)) if a != b} == {
        owners[name] for name in dependent | {"Graph4"}
    }
    for name in owners:
        model = originchart.import_page(candidate, chart["model"]["engine"], page=name)[1]["model"]
        assert model["dataset"]["grids"]["grid1"]["values"][1][2] == (
            990 if name == "Graph6" else 1050
        )

    def unavailable(*_):
        raise ValueError("sibling thumbnail unavailable")

    monkeypatch.setattr(originsave, "_origin_page_thumbnail", unavailable)
    refused = client.post("/api/assets/origin-copy", json=body)
    # A thumbnail is a convenience: the edited records are saved without it.
    assert "not_saved" not in noted_origin_copy(refused)
    assert list(directory.iterdir()) == [dest] and dest.read_bytes() == candidate


def test_edit_native_heatmap_grid_keeps_other_cells_and_rejects_resize(project):
    client, _ = project
    raw = (Path(__file__).parent / "fixtures/origin/flights.opju").read_bytes()
    asset = client.post("/api/assets/import?name=flights.opju", data=raw).get_json()
    panel = asset["imported_chart"]
    chart = panel["chart"]
    grid_id = chart["model"]["series"][0]["grid"]
    values = copy.deepcopy(chart["model"]["dataset"]["grids"][grid_id]["values"])
    values[0][0], values[-1][-1] = 500, 120

    def save_grid(rows):
        edited = post_origin_binding(
            client,
            asset["id"],
            chart,
            grid_id=grid_id,
            grid_text="\n".join("\t".join(map(str, row)) for row in rows),
        )
        assert edited.status_code == 200, edited.get_json()
        state = edited.get_json()
        assert (
            state["binding"] == chart["binding"]
            and state["model"]["series"] == chart["model"]["series"]
        )
        hot = _render(client, state, panel["overrides"], file=asset["id"])
        return post_origin_copy(
            client, asset["id"], panel, chart=state, patches=panel["overrides"], render=hot
        )

    saved = save_grid(values)
    assert saved.status_code == 201, saved.get_json()
    result = saved.get_json()
    folder = Path(result["export_dir"])
    dest = folder / result["file"]
    native = dest.read_bytes()
    reopened = client.post("/api/assets/import?name=updated.opju", data=native)
    assert reopened.status_code == 201
    cold = reopened.get_json()["imported_chart"]["chart"]["model"]
    assert cold["dataset"]["grids"][grid_id]["values"] == values
    assert cold["axes"] == chart["model"]["axes"] and cold["series"] == chart["model"]["series"]
    # A rectangular rebind is legal in Tavotto; a resized native matrix needs
    # different worksheet dimensions. A declined native copy publishes nothing.
    existing = set(folder.iterdir())
    refused = save_grid(values[1:])
    noted_origin_copy(refused, ("grid1", "cells", "unsupported"))
    assert set(folder.iterdir()) == existing and dest.read_bytes() == native


@pytest.mark.parametrize("fixture", ["flights", "originlab/HeatmapGroup"])
def test_native_matrix_missing_cells_keep_their_colour_and_can_be_refilled(project, fixture):
    client, _ = project
    raw = (Path(__file__).parent / "fixtures/origin" / (fixture + ".opju")).read_bytes()
    expected = None
    for step in range(2):
        asset = client.post(f"/api/assets/import?name=matrix{step}.opju", data=raw).get_json()
        panel = asset["imported_chart"]
        chart = panel["chart"]
        (image,) = chart["model"]["series"]
        assert image["image_spec"]["missing_color"] == "#0000A0"
        grid = image["grid"]
        values = copy.deepcopy(chart["model"]["dataset"]["grids"][grid]["values"])
        if step:
            assert values == expected
            values[0][1] = 1.5
        else:
            values[0][:3] = [None, None, 0]
        expected = values
        table = "\n".join("\t".join("NA" if v is None else str(v) for v in row) for row in values)
        response = post_origin_binding(client, asset["id"], chart, grid_id=grid, grid_text=table)
        assert response.status_code == 200, response.get_json()
        revised = response.get_json()
        edits = [*panel["overrides"], dict(gid="axes_1.colorbar", prop="cmap", value="plasma")]
        hot = _render(client, revised, edits, file=asset["id"])
        saved = post_origin_copy(
            client, asset["id"], panel, chart=revised, patches=edits, render=hot
        )
        assert saved.status_code == 201, saved.get_json()
        result = saved.get_json()
        raw = read_origin_copy(result)
    asset = client.post("/api/assets/import?name=refilled.opju", data=raw).get_json()
    cold = asset["imported_chart"]["chart"]["model"]
    assert cold["dataset"]["grids"][grid]["values"] == expected


def test_origin_flights_real_import_and_verified_native_copy(project):
    from PIL import ImageChops

    client, _ = project
    raw = (Path(__file__).parent / "fixtures" / "origin" / "flights.opju").read_bytes()

    def upload(data):
        result = client.post("/api/assets/import?name=flights.opju", data=data)
        # Restoring the visibility bit can reproduce a previously imported
        # file byte for byte, which the asset store returns with HTTP 200.
        assert result.status_code in (200, 201), result.get_json()
        return result.get_json()

    asset = upload(raw)
    panel = asset["imported_chart"]
    chart = panel["chart"]

    def title_preview(text):
        patches = [*panel["overrides"], dict(gid="axes_1.title", prop="text", value=text)]
        return _png(client, chart, patches, file=asset["id"], expected_size=None)[1]

    # Compare the glyphs above the colour scale, independent of the installed face.
    titles = ImageChops.difference(title_preview("测量"), title_preview("温度"))
    assert titles.crop((320, 7, 379, 33)).getbbox()
    styled = _render(
        client,
        chart,
        panel["overrides"]
        + [
            {"gid": "axes_0.images_0", "prop": "cmap", "value": "plasma"},
            {"gid": "axes_1.title", "prop": "text", "value": "Passengers (k)"},
        ],
        file=asset["id"],
    )
    assert "Passengers (k)" in styled["svg"]
    fields = {
        e["gid"]: {f["prop"]: f.get("value") for f in e["editable"]}
        for e in styled["manifest"]["elements"]
    }
    assert fields["axes_0.images_0"]["cmap"] == fields["axes_1.colorbar"]["cmap"] == "plasma"
    edits = [
        {"gid": "axes_0.xticklabels_11", "prop": "text", "value": "1960*"},
        {"gid": "axes_0.xticks", "prop": "rotation", "value": 45},
    ]

    def save_and_upload(asset, edits):
        panel = asset["imported_chart"]
        chart = panel["chart"]
        patches = panel["overrides"] + edits
        hot = _render(client, chart, patches, file=asset["id"])
        saved = post_origin_copy(
            client, asset["id"], panel, chart=chart, patches=patches, render=hot
        )
        assert saved.status_code == 201, saved.get_json()
        output = saved.get_json()
        return upload(read_origin_copy(output))

    copied = save_and_upload(asset, edits)
    panel = copied["imported_chart"]
    assert panel["chart"]["model"]["dataset"] == chart["model"]["dataset"]
    assert panel["chart"]["model"]["series"] == chart["model"]["series"]
    assert all(e in panel["overrides"] for e in edits)

    # The source palette name shrinks then grows, exercising nested record and
    # directory relocation on a file already saved by Tavotto.
    for gid, cmap in (("axes_1.colorbar", "plasma"), ("axes_0.images_0", "coolwarm")):
        copied = save_and_upload(copied, [{"gid": gid, "prop": "cmap", "value": cmap}])
        panel = copied["imported_chart"]
        model = panel["chart"]["model"]
        assert all(e in panel["overrides"] for e in edits)
        assert model["dataset"] == chart["model"]["dataset"]
        spec = model["series"][0]["image_spec"]
        original_spec = chart["model"]["series"][0]["image_spec"]
        for field in ("extent", "colorbar_rect", "colorbar_title", "levels"):
            assert spec[field] == original_spec[field]
        assert spec["palette"] == cmap
        if cmap == "plasma":
            assert [spec["under"], *spec["colors"], spec["over"]] == [
                "#0D0887",
                "#260591",
                "#4C02A1",
                "#6E00A8",
                "#8D0BA5",
                "#AA2395",
                "#C13B82",
                "#D5536F",
                "#E66C5C",
                "#F3874A",
                "#FCA338",
                "#FDC527",
                "#F6E826",
                "#F0F921",
            ]
        else:
            assert (spec["under"], spec["over"]) == ("#3B4CC0", "#B40426")
        cold = _render(client, panel["chart"], panel["overrides"], file=copied["id"])
        for owner in ("axes_0.images_0", "axes_1.colorbar"):
            obj = next(e for e in cold["manifest"]["elements"] if e["gid"] == owner)
            assert next(f["value"] for f in obj["editable"] if f["prop"] == "cmap") == cmap

    hidden_edit = {"gid": "axes_1.colorbar", "prop": "visible", "value": False}
    hidden = save_and_upload(copied, [hidden_edit])
    hidden_panel = hidden["imported_chart"]
    assert hidden_edit in hidden_panel["overrides"]
    assert hidden_panel["chart"]["model"] == panel["chart"]["model"]
    shown = save_and_upload(hidden, [{**hidden_edit, "value": True}])
    assert hidden_edit not in shown["imported_chart"]["overrides"]
    # Layouts from the previous reader showed an extant colour scale even
    # when its native flag hid it. Saving that canvas must preserve its view.
    hidden_panel["overrides"].remove(hidden_edit)
    restored = save_and_upload(hidden, [])
    assert hidden_edit not in restored["imported_chart"]["overrides"]


def test_colour_mapped_line_keeps_worksheet_pen_scale_and_width_on_native_save(project):
    client, _ = project
    raw = (Path(__file__).parent / "fixtures/origin/originlab/ColormapLine.opju").read_bytes()

    open_page = partial(import_origin_page, client, "mapped.opju")

    def strokes(svg):
        trace = ET.fromstring(svg).find(".//*[@id='axes_0.collections_0']")
        return [re.search(r"stroke: (#[0-9a-f]{6})", path.attrib["style"])[1] for path in trace]

    file, panel = open_page(raw)
    chart = panel["chart"]
    original = _render(client, chart, panel["overrides"], file=file)
    from tavotto.engine import chartrecipe

    gid = "axes_0.collections_0"
    actual = _element(original, gid)["data_fingerprint"]["parts"]
    expected = chartrecipe.chart_fingerprints(
        chart["model"], {"series:plot1": {"primary_gid": gid}}
    )
    assert {part["part"]: part["digest"] for part in expected} == actual
    svg = ET.fromstring(original["svg"])
    scale_svg = svg.find(".//*[@id='axes_1']")
    assert [e.text for e in scale_svg.iter() if e.tag.endswith("text")] == [
        "−1.000",
        "−0.7500",
        "−0.5000",
        "−0.2500",
        "0.000",
        "0.2500",
        "0.5000",
        "0.7500",
        "1.000",
    ]
    assert len(scale_svg.find(".//*[@id='axes_1.colorbar.solids']")) == 72
    initial = strokes(original["svg"])
    assert len(initial) == 499 and initial[:8] == ["#ff0000"] * 7 + ["#ff0e00"]
    cols = copy.deepcopy(chart["model"]["dataset"]["columns"])
    cols["Book1_C"][100:106] = [-2, 2, -1, 1, 0, 0.25]
    response = post_origin_binding(
        client,
        file,
        chart,
        dataset_text="\n".join(
            "\t".join(map(str, row)) for row in (cols.keys(), *zip(*cols.values(), strict=True))
        ),
    )
    assert response.status_code == 200, response.get_json()
    edited = response.get_json()
    colors = strokes(_render(client, edited, panel["overrides"], file=file)["svg"])
    assert colors[:100] == initial[:100] and colors[106:] == initial[106:]
    scale = chart["model"]["series"][0]["stroke_scale"]
    assert colors[100:106] == [
        c.lower()
        for c in (
            "#000000",
            "#C0C0C0",
            "#FF0000",
            "#0000FF",
            scale["colors"][36],
            scale["colors"][45],
        )
    ]
    patches = [
        *panel["overrides"],
        dict(gid="axes_0.collections_0", prop="linewidth", value=3),
        dict(gid="axes_1.colorbar", prop="cmap", value="viridis"),
    ]
    hot = _render(client, edited, patches, file=file)
    response = post_origin_copy(client, file, panel, chart=edited, patches=patches, render=hot)
    assert response.status_code == 201, response.get_json()
    saved = response.get_json()
    cold_file, cold = open_page(read_origin_copy(saved))
    restored = cold["chart"]["model"]
    assert restored["dataset"]["columns"] == cols
    assert restored["series"][0]["style"]["linewidth"] == 3
    assert restored["series"][0]["stroke_scale"]["palette"] == "viridis"
    replay = _render(client, cold["chart"], cold["overrides"], file=cold_file)
    assert strokes(hot["svg"]) == strokes(replay["svg"])
    assert strokes(hot["svg"]) != colors


@pytest.mark.parametrize(
    ("name", "spec_key", "left_marks", "count", "gap"),
    [
        ("ColormapLine", "stroke_scale", False, 9, 4.44),
        ("HeatmapGroup", "image_spec", True, 11, 5.28),
    ],
)
def test_origin_colour_scale_edges_survive_palette_and_native_copy(
    project, name, spec_key, left_marks, count, gap
):
    client, _ = project
    path = Path(__file__).parent / "fixtures/origin/originlab" / (name + ".opju")
    original = path.read_bytes()

    open_page = partial(import_origin_page, client, "scale.opju")

    file, panel = open_page(original)
    spec = panel["chart"]["model"]["series"][0][spec_key]
    assert spec["colorbar_rect"][2] == pytest.approx(29.76)
    style = spec["colorbar_style"]
    assert style["label_pad"] == pytest.approx(gap)
    assert style["outline_visible"] and style["outline_width"] == 1
    assert style["edges"]["left"]["visible"] is left_marks
    assert style["edges"]["right"]["visible"] and style["edges"]["right"]["labels"]
    assert style["edges"]["right"]["direction"] == ("in" if left_marks else "out")
    for visible, width, length in [(False, 3.0, 16.0), (True, 2.0, 6.0)]:
        chart = panel["chart"]
        edits = panel["overrides"] + [
            dict(gid="axes_1.colorbar", prop="outline_visible", value=visible),
            dict(gid="axes_1.colorbar", prop="outline_width", value=width),
            dict(gid="axes_1.yticks", prop="length", value=length),
            dict(gid="axes_1.colorbar", prop="cmap", value="viridis"),
        ]
        hot = _render(client, chart, edits, file=file)
        root = ET.fromstring(hot["svg"]).find(".//*[@id='axes_1']")
        assert len([e for e in root.iter() if e.tag.endswith("text")]) == count
        assert len([e for e in root.iter() if e.tag.endswith("use")]) == count * (1 + left_marks)
        _, pixels = _png(client, chart, edits, file=file, expected_size=None)
        saved = post_origin_copy(client, file, panel, chart=chart, patches=edits, render=hot)
        assert saved.status_code == 201, saved.get_json()
        receipt = saved.get_json()
        file, panel = open_page(read_origin_copy(receipt))
        spec = panel["chart"]["model"]["series"][0][spec_key]
        style = spec["colorbar_style"]
        assert spec["palette"] == "viridis"
        assert style["outline_visible"] is visible and style["outline_width"] == width
        assert all(edge["length"] == length for edge in style["edges"].values())
        _, replay = _png(client, panel["chart"], panel["overrides"], file=file, expected_size=None)
        assert replay.tobytes() == pixels.tobytes()
    assert path.read_bytes() == original
    if name == "ColormapLine":
        edits = panel["overrides"] + [dict(gid="axes_1.colorbar", prop="outline_width", value=0)]
        hot = _render(client, panel["chart"], edits, file=file)
        exports = list(m.project_export_dir().glob("*.opju"))
        response = post_origin_copy(
            client, file, panel, chart=panel["chart"], patches=edits, render=hot
        )
        noted_origin_copy(response, ("axes_1.colorbar", "outline_width", "unsupported"))
        assert list(m.project_export_dir().glob("*.opju")) == exports


def test_archived_origin_colour_scale_previews_geometry_before_native_save(project, monkeypatch):
    client, root = project
    original = (Path(__file__).parent / "fixtures/origin/originlab/ColormapLine.opju").read_bytes()
    read = originsave.origin_render
    with monkeypatch.context() as mp:
        mp.setattr(
            originsave,
            "origin_render",
            lambda *a, **kw: read(*a, **{**kw, "native_colorbar_style": False}),
        )
        asset = client.post("/api/assets/import?name=old.opju", data=original).get_json()
    panel = asset["imported_chart"]
    chart = panel["chart"]
    scale = chart["model"]["series"][0]["stroke_scale"]
    assert "colorbar_style" not in scale and scale["colorbar_rect"][2] == pytest.approx(31.92)
    edits = panel["overrides"] + [dict(gid="axes_0.collections_0", prop="linewidth", value=3)]

    def save():
        hot = _render(client, chart, edits, file=asset["id"])
        return post_origin_copy(client, asset["id"], panel, chart=chart, patches=edits, render=hot)

    asset_bytes = (root / asset["id"]).read_bytes()
    before = save()
    assert before.status_code == 409 and before.get_json()["code"] == "origin_copy_axis_layout", (
        before.get_json()
    )
    assert not list(m.project_export_dir().glob("*.opju"))
    suggestion = before.get_json()["params"]["scales"]["plot1"]
    assert suggestion["colorbar_rect"][2] == pytest.approx(29.76)
    scale.update(suggestion)
    after = save()
    assert after.status_code == 201, after.get_json()
    assert (root / asset["id"]).read_bytes() == asset_bytes


def test_shared_tick_length_keeps_independently_styled_colour_scale_edges(project):
    client, _ = project
    raw = (Path(__file__).parent / "fixtures/origin/originlab/HeatmapGroup.opju").read_bytes()
    response = client.post("/api/assets/import?name=edges.opju", data=raw)
    assert response.status_code == 201
    asset = response.get_json()
    chart = asset["imported_chart"]["chart"]
    edges = chart["model"]["series"][0]["image_spec"]["colorbar_style"]["edges"]
    edges["right"].update(direction="out", length=16, color="#AB330E", width=2.5)
    defaults = asset["imported_chart"]["overrides"]
    hot = _render(
        client,
        chart,
        [*defaults, dict(gid="axes_1.yticks", prop="length", value=11)],
        file=asset["id"],
    )
    for edge in edges.values():
        edge["length"] = 11
    cold = _render(client, chart, defaults, file=asset["id"])

    def tick_styles(svg):
        root = ET.fromstring(svg)
        axis = root.find(".//*[@id='axes_1.yaxis']")
        definitions = {el.get("id"): el.get("d") for el in root.iter() if el.get("d")}
        return [
            (definitions[el.attrib["{http://www.w3.org/1999/xlink}href"][1:]], el.attrib["style"])
            for el in axis.iter()
            if el.tag.endswith("}use")
        ]

    a, b = tick_styles(hot["svg"]), tick_styles(cold["svg"])
    assert a == b and len(a) == 22
    assert all("L 11 0" in path for path, _ in a)  # Left inward and right outward both point right.
    assert all("#fafafa" in pen for _, pen in a[::2])
    assert all("#ab330e" in pen and "stroke-width: 2.5" in pen for _, pen in a[1::2])


@pytest.mark.parametrize("change", ["visible", "hidden", "stale_thumbnail"])
def test_origin_matrix_edits_refresh_only_the_authored_cell(project, change):
    from PIL import Image, ImageChops

    client, _ = project
    raw = (Path(__file__).parent / "fixtures/origin/originlab/triHeatmap.opju").read_bytes()
    if change == "stale_thumbnail":
        # A real project directory with the right dimensions but an out-of-date graph.
        other = (Path(__file__).parent / "fixtures/origin/originlab/HeatmapLabel.opju").read_bytes()
        alternative, _ = _native_graph_preview(other)
        raw, _ = originwrite.refresh_page_preview(raw, None, [], lambda _: alternative)
    before, worksheet = _native_graph_preview(raw)
    asset = client.post("/api/assets/import?name=Matrix.opju", data=raw).get_json()
    panel = asset["imported_chart"]
    chart = panel["chart"]
    values = copy.deepcopy(chart["model"]["dataset"]["grids"]["grid1"]["values"])
    values[0][1] = 0.60  # This address is masked by the native triangle.
    if change != "hidden":
        values[1][0] = -0.25
    result = post_origin_binding(
        client,
        asset["id"],
        chart,
        grid_id="grid1",
        grid_text="\n".join("\t".join(map(str, row)) for row in values),
    )
    assert result.status_code == 200, result.get_json()
    chart = result.get_json()
    hot = _render(client, chart, panel["overrides"], file=asset["id"])
    result = post_origin_copy(
        client, asset["id"], panel, chart=chart, patches=panel["overrides"], render=hot
    )
    assert result.status_code == 201, result.get_json()
    receipt = result.get_json()
    saved = read_origin_copy(receipt)
    after, sheet = _native_graph_preview(saved)
    assert sheet == worksheet and saved != raw
    if change == "visible":
        assert receipt["preview"] == "updated"
        original, edited = (Image.open(io.BytesIO(data)) for data in (before, after))
        assert edited.size == original.size == (200, 152)
        assert ImageChops.difference(original, edited).getbbox() == (34, 31, 49, 44)
        assert original.getpixel((37, 34)) == (218, 50, 76)
        assert edited.getpixel((37, 34)) == (119, 126, 191)
    else:
        assert after == before
        assert receipt["preview"] == ("unchanged" if change == "hidden" else "retained")


def test_heatmap_numeric_and_label_sheets_round_trip_independently(project):
    from PIL import ImageChops

    client, _ = project
    source = Path(__file__).parent / "fixtures/origin/originlab/HeatmapLabel.opju"

    upload = partial(import_origin_page, client, "Marked.opju")

    file, panel = upload(source.read_bytes())
    chart = panel["chart"]
    grid = chart["model"]["dataset"]["grids"]["grid1"]
    assert len(grid["labels"]) == 6 and all(len(row) == 8 for row in grid["labels"])
    assert sum(bool(text) for row in grid["labels"] for text in row) == 37
    assert grid["labels"][0] == ["***", "**", "***", "***", "***", "***", "", "***"]
    assert grid["values"][0][0] == 1
    revised = copy.deepcopy(grid)
    labels = revised["labels"]
    labels[0][0], labels[0][6], labels[1][0], labels[5][6] = "SIG", "测量", "", "last"
    revised["values"][0][0] = 0.01

    def table(rows):
        return "\n".join("\t".join(map(str, row)) for row in rows)

    def bind(rows):
        response = post_origin_binding(
            client,
            file,
            panel["chart"],
            grid_id="grid1",
            grid_text=table(revised["values"]),
            grid_labels=table(rows),
        )
        assert response.status_code == 200, response.get_json()
        return response.get_json()

    chart = bind(labels)
    assert chart["model"]["dataset"]["grids"]["grid1"] == revised
    hot = _render(client, chart, panel["overrides"], file=file)
    doc = ET.fromstring(hot["svg"])
    captions = [e.text for e in doc.iter() if e.tag.endswith("}text")]
    assert all(captions.count(s) == 1 for s in ("SIG", "测量", "last"))
    result = post_origin_copy(
        client, file, panel, chart=chart, patches=panel["overrides"], render=hot
    )
    assert result.status_code == 201, result.get_json()
    saved = result.get_json()
    assert saved["preview"] == "updated"
    candidate = read_origin_copy(saved)
    before, sheet = _native_graph_preview(source.read_bytes())
    after, saved_sheet = _native_graph_preview(candidate)
    assert before != after and saved_sheet == sheet
    cold_file, cold = upload(candidate)
    assert cold["chart"]["model"]["dataset"] == chart["model"]["dataset"]

    def preview(state):
        return _png(client, state, panel["overrides"], file=file, expected_size=None)

    hot_png, pixels = preview(chart)
    assert (
        _png(client, cold["chart"], cold["overrides"], file=cold_file, expected_size=None)[0]["png"]
        == hot_png["png"]
    )
    # An SVG can contain the intended strings but paint the same two missing glyphs.
    other = copy.deepcopy(labels)
    other[0][6] = "温度"
    _, changed = preview(bind(other))
    # Row one, column seven in this project's 400 px preview.
    cell = (248, 52, 280, 84)
    assert ImageChops.difference(pixels, changed).crop(cell).getbbox()


def test_triangle_heatmap_binds_hidden_values_and_derives_visible_labels_after_native_save(project):
    client, _ = project
    source = Path(__file__).parent / "fixtures/origin/originlab/triHeatmap.opju"

    upload = partial(import_origin_page, client, "Triangle.opju")

    def painted_cells(svg):
        root = ET.fromstring(svg)
        paths = root.find(".//*[@id='axes_0.fill_0']").findall(NS + "path")
        texts = [
            (float(t.get("x")), float(t.get("y")), t.text)
            for t in root.iter(NS + "text")
            if t.get("x") and t.get("y")
        ]
        result = []
        for path in paths:
            vertices = list(map(float, NUMBER.findall(path.get("d"))))
            xs, ys = vertices[::2], vertices[1::2]
            (label,) = [s for x, y, s in texts if min(xs) < x < max(xs) and min(ys) < y < max(ys)]
            result.append((label, path.get("style")))
        return result

    file, panel = upload(source.read_bytes())
    chart, edits = panel["chart"], panel["overrides"]
    grid = chart["model"]["dataset"]["grids"]["grid1"]
    assert set(grid) == {"values"}
    values = copy.deepcopy(grid["values"])
    assert len(values) == 8 and all(len(row) == 8 for row in values)
    native = painted_cells(_render(client, chart, edits, file=file)["svg"])
    # Reference text transcribed row by row from OriginLab's published graphic.
    assert [label for label, _ in native] == (
        "1 0.79 1 -0.38 -0.15 1 -0.03 0.04 0.03 1 0.2 0.09 -0.15 0.01 1 "
        "-0.17 -0.21 0.23 0.27 -0.13 1 -0.01 -0.04 0.13 0.02 0.27 0.04 1 "
        "-0.38 -0.26 0.37 0.36 -0.08 0.83 -0 1"
    ).split()
    values[1][0], values[0][1] = -0.25, 0.60
    bound = post_origin_binding(
        client,
        file,
        chart,
        grid_id="grid1",
        grid_text="\n".join("\t".join(map(str, row)) for row in values),
    )
    assert bound.status_code == 200, bound.get_json()
    chart = bound.get_json()
    edits = [
        *edits,
        {"gid": "axes_0", "prop": "spine_top", "value": True},
        {"gid": "axes_0.xlabel", "prop": "fontsize", "value": 20.4},
    ]
    hot = _render(client, chart, edits, file=file)
    updated = painted_cells(hot["svg"])
    assert len(updated) == 36 and updated[1][0] == "-0.25" and updated[1][1] != native[1][1]
    assert updated[:1] + updated[2:] == native[:1] + native[2:]
    saved = post_origin_copy(client, file, panel, chart=chart, patches=edits, render=hot)
    assert saved.status_code == 201, saved.get_json()
    result = saved.get_json()
    assert result["preview"] == "retained"  # Axis edits also changed artwork outside the cells.
    new_file, reopened = upload(read_origin_copy(result))
    assert reopened["chart"]["model"]["dataset"]["grids"]["grid1"] == {"values": values}
    cold = _render(client, reopened["chart"], reopened["overrides"], file=new_file)
    assert painted_cells(cold["svg"]) == updated
    assert _values(_element(cold, "axes_0"))["spine_top"] is True
    assert _values(_element(cold, "axes_0.xlabel"))["fontsize"] == pytest.approx(20.4)
    assert (
        _png(client, chart, edits, file=file, expected_size=None)[0]["png"]
        == _png(
            client, reopened["chart"], reopened["overrides"], file=new_file, expected_size=None
        )[0]["png"]
    )


def test_wafer_matrix_and_worksheet_boundary_match_origin_viewer_before_and_after_save(project):
    import hashlib

    client, _ = project
    raw = (Path(__file__).parent / "fixtures/origin/originlab/WaferMap.opju").read_bytes()

    def open_native(name, packet):
        return import_origin_page(client, f"{name}.opju", packet)

    def check_image(asset, chart, edits, expected):
        result = client.post(
            "/api/engine/preview_png", json=dict(id=asset, chart=chart, patches=edits, w=1500)
        )
        assert result.status_code == 200, result.get_json()
        image = _png_on_white(result.data)

        def sample(x, y):
            return image.getpixel(
                (round(x * image.width / 771.84), round(y * image.height / 590.76))
            )

        # Hashes from the independent Windows Viewer's Copy Page of each OPJU.
        # Probe in physical page coordinates, including masked and exterior cells.
        offsets = [(1 + 9 * i / 7 - 0.35) * 482.52 / 10.29 for i in range(8)]
        cells = bytes(c for y in offsets for x in offsets for c in sample(88.8 + x, 58.08 + y))
        guide = bytes(c for i in range(30) for c in sample(610, 54.12 + 482.52 * (i + 0.5) / 30))
        assert hashlib.sha256(cells).hexdigest() == expected
        assert (
            hashlib.sha256(guide).hexdigest()
            == "180d744f40b4d908af9de81bd5bfef365c678fe052bfcbcb536dfb218b08d9c4"
        )
        return result.data

    asset, panel = open_native("wafer", raw)
    chart = panel["chart"]
    overrides = panel["overrides"]
    model = chart["model"]
    image, boundary = model["series"]
    assert image["image_spec"]["cell_gaps"] == [0.12, 0.12]
    assert boundary["region"] == {"shape": "polygon_exterior"}
    grid = copy.deepcopy(model["dataset"]["grids"]["grid1"]["values"])
    assert sum(value is None for row in grid for value in row) == 12 and grid[1][5] == 0
    check_image(
        asset, chart, overrides, "909c03fb7c15dd7a314a2b36ef32a18b028f9550ccb498ab0cb56372559c971b"
    )
    grid[3][2], grid[0][0], grid[4][4] = None, 3, 0
    columns = {
        key: [(value - 5.5) * 0.84 + 5.5 for value in values]
        for key, values in model["dataset"]["columns"].items()
    }
    assert set(columns) == {"FUNC_A", "FUNC_B"} and len(columns["FUNC_A"]) == 100
    table = worksheet_tsv(columns)
    response = post_origin_binding(
        client,
        asset,
        chart,
        dataset_text=table,
        grid_id="grid1",
        grid_text="\n".join("\t".join("NA" if v is None else str(v) for v in row) for row in grid),
    )
    assert response.status_code == 200, response.get_json()
    edited = response.get_json()
    edits = [
        *overrides,
        *[
            dict(gid="axes_0.fill_1", prop=prop, value=value)
            for prop, value in (
                ("edgecolor", "#801030"),
                ("facecolor", "#F2EADE"),
                ("linewidth", 2),
            )
        ],
    ]
    hot = _render(client, edited, edits, file=asset)
    digest = "b134b6784ca8655e1c8d2e71a5079444dbbd952b46405aff8f20f1d6ab56abe6"
    pixels = check_image(asset, edited, edits, digest)
    saved = post_origin_copy(client, asset, panel, chart=edited, patches=edits, render=hot)
    assert saved.status_code == 201, saved.get_json()
    dest = saved.get_json()
    packet = read_origin_copy(dest)
    cold, reopened = open_native("saved-wafer", packet)
    assert reopened["chart"]["model"]["dataset"] == {
        "columns": columns,
        "grids": {"grid1": {"values": grid}},
    }
    assert pixels == check_image(cold, reopened["chart"], reopened["overrides"], digest)
    old, new = (opju.read_graphs(data)[2]["MBook1"] for data in (raw, packet))
    assert raw[old.start : old.end] == packet[new.start : new.end]


def test_finite_matrix_archived_before_missing_colours_keeps_native_save(project, monkeypatch):

    client, _ = project
    importer = originchart.import_selected_page

    def archived(*args, **kwargs):
        source, chart, patches, omissions = importer(*args, **kwargs)
        chart["model"]["series"][0]["image_spec"].pop("missing_color")
        return source, chart, patches, omissions

    raw = (Path(__file__).parent / "fixtures/origin/flights.opju").read_bytes()
    with monkeypatch.context() as old:
        old.setattr(originchart, "import_selected_page", archived)
        result = client.post("/api/assets/import?name=archived.opju", data=raw)
    assert result.status_code == 201, result.get_json()
    asset = result.get_json()
    panel = asset["imported_chart"]
    edits = [*panel["overrides"], dict(gid="axes_0.images_0", prop="cmap", value="plasma")]
    hot = _render(client, panel["chart"], edits, file=asset["id"])
    saved = post_origin_copy(
        client, asset["id"], panel, chart=panel["chart"], patches=edits, render=hot
    )
    assert saved.status_code == 201, saved.get_json()
    receipt = saved.get_json()
    _, cold, _, _ = originchart.import_page(
        read_origin_copy(receipt),
        panel["chart"]["model"]["engine"],
    )
    assert cold["model"]["series"][0]["image_spec"]["missing_color"] == "#0000A0"


def test_climate_matrix_uses_viewer_colours_and_keeps_writable_cells(project):
    import hashlib

    import numpy as np
    from PIL import Image

    from tavotto.engine import chartmodel, svgchart

    client, _ = project
    raw = (Path(__file__).parent / "fixtures/origin/originlab/Climate.opju").read_bytes()

    open_page = partial(import_origin_page, client, "Climate.opju")

    def bitmap(chart):
        model = chart["model"]
        spec = model["series"][0]["image_spec"]
        grid = model["dataset"]["grids"]["grid1"]
        assert grid["encoding"] == "float32le"
        values = np.ma.masked_invalid(np.asarray(chartmodel.grid_values(grid), dtype=float))
        assert values.shape == (360, 720)
        palette, norm = svgchart._binned_palette(spec)
        pixels = palette(norm(np.ma.masked_equal(values, spec["masked_value"])), bytes=True)
        return hashlib.sha256(pixels[:, :, :3].tobytes()).hexdigest()

    def drawing_signature(render):
        # Copy Page in Windows Origin Viewer gives a 600 dpi EMF polygon.
        g = ET.fromstring(render["svg"]).find(".//*[@id='axes_0.fill_0']")
        path = g.find(".//{*}path")
        use = g.find(".//{*}use")
        dx, dy = float(use.get("x")), float(use.get("y"))
        xy = list(map(float, NUMBER.findall(path.get("d"))))
        points = [
            struct.pack("<2h", round((x + dx) / 0.12), round((y + dy) / 0.12))
            for x, y in zip(xy[::2], xy[1::2], strict=True)
        ]
        return hashlib.sha256(b"".join(points)).hexdigest()

    def coast_signature(render):
        # Viewer omits the compound shape. Its native simple-outline control
        # draws the exact same rings separately, preserving each pen lift.
        path = ET.fromstring(render["svg"]).find(".//*[@id='axes_0.lines_0']/.//{*}path")
        digest = hashlib.sha256()
        rings = path.get("d").split("M")[1:]
        assert len(rings) == 121
        for ring in rings:
            page_coords = [math.floor(float(v) / 0.12 + 0.5 + 1e-7) for v in NUMBER.findall(ring)]
            digest.update(struct.pack("<I", len(page_coords) // 2))
            digest.update(struct.pack(f"<{len(page_coords)}h", *page_coords))
        return digest.hexdigest()

    file, panel = open_page(raw)
    chart = panel["chart"]
    m = chart["model"]
    assert set(panel["omissions"]) == {"colorbar_style"}
    assert m["series"][0]["image_spec"]["extent"] == [-180, 180, 90, -90]
    assert m["axes"][0]["mirrored_axis_pens"].keys() == {"x", "y"}
    assert [t["text"] for t in m["texts"]] == [
        "Book: MBook1 - air.mon.mean.v501.nc",
        "Sheet: air",
        "Matrix: 2017-01-01 00:00 ",
    ]
    assert m["series"][0]["image_spec"]["colorbar_tick_count"] == 10
    assert bitmap(chart) == "18c30e87ed1f8243d526e8976cfe07bdd619cecb1e3fecd15d53960340109beb"
    lake = m["series"][1]
    assert lake["region"] == {"shape": "polygon"}
    pristine = _render(client, chart, panel["overrides"], file=file)
    assert (
        drawing_signature(pristine)
        == "2396dfbfe173764ae2042dc26d6fed3123a47ea292fc59ced0d72bdbe931ea1c"
    )
    assert (
        coast_signature(pristine)
        == "e78686432be629ea9ac619f75908765c2395d0abba3809d6c37df19aefda4c33"
    )
    columns = m["dataset"]["columns"]
    vertices = [
        (x + 70, y - 40) for x, y in zip(columns[lake["x"]], columns[lake["y"]], strict=True)
    ]
    assert len(vertices) == 52
    vertices.insert(5, (125, 6))
    coast = m["series"][2]
    assert coast["kind"] == "line" and coast["missing_rows"] == "close"
    cols = copy.deepcopy(columns)
    cols[lake["x"]], cols[lake["y"]] = zip(*vertices, strict=True)
    x, y = coast["x"], coast["y"]
    assert len(cols[x]) == 5204 and cols[x].count("") == cols[y].count("") == 120
    # Move one vertex in the second island and grow the second ring. Other
    # native rings and their physical order must survive a length-changing edit.
    j = cols[x].index("") + 2
    cols[x][j] += 0.75
    cols[x].insert(j, cols[x][j] - 0.25)
    cols[y].insert(j, cols[y][j] + 0.5)
    table = worksheet_tsv(cols, pad=True)
    request = dict(file=file, existing_chart=chart, scene_digest=m["scene_digest"], grid_id="grid1")
    bad = client.post("/api/svg/chart/bind", json={**request, "grid_edits": [[360, 0, 12]]})
    assert bad.status_code == 422
    edits = [[0, 0, 20.25], [120, 480, 32.5], [120, 481, None], [359, 719, 6.1], [359, 718, -9999]]
    response = client.post(
        "/api/svg/chart/bind", json={**request, "grid_edits": edits, "dataset_text": table}
    )
    assert response.status_code == 200
    hot = response.get_json()
    assert bitmap(hot) == "2ed7c8886ec7940d13d5be23b5a67163990d60bafe1828fced40ac5b09f586e9"
    overrides = [
        *panel["overrides"],
        {"gid": "axes_0.lines_0", "prop": "color", "value": "#7128A5"},
        {"gid": "axes_0.lines_0", "prop": "linewidth", "value": 1.75},
        {"gid": "axes_0.fill_0", "prop": "edgecolor", "value": "#983A54"},
        {"gid": "axes_0.fill_0", "prop": "facecolor", "value": "#11CC55"},
        {"gid": "axes_0.fill_0", "prop": "linewidth", "value": 5},
        {"gid": "fig.texts_1", "prop": "text", "value": "January air"},
    ]
    paint = _render(client, hot, overrides, file=file)
    assert (
        drawing_signature(paint)
        == "08ed42fedb80e1adca0987a041c5f9225c86d62fd4074c7580e86fd838d694e5"
    )
    assert (
        coast_signature(paint) == "82e973ad616a0c7f0152451933b6c9ad19f16e48653e5439498c4dd53b3c7acf"
    )
    labels = [
        "-53.8",
        "-43.9",
        "-34.0",
        "-24.1",
        "-14.2",
        "-4.2",
        "5.7",
        "15.6",
        "25.5",
        "35.4",
    ]
    assert all(f">{tick}</text>" in paint["svg"] for tick in labels)
    # The actual SVG embeds one source pixel per cell, including cells too small
    # for the initial screen view. Verify its row order and every RGB triplet.
    (image,) = ET.fromstring(paint["svg"]).iter(NS + "image")
    uri = image.attrib["{http://www.w3.org/1999/xlink}href"]
    with Image.open(io.BytesIO(base64.b64decode(uri.split(",", 1)[1]))) as raster:
        assert raster.size == (720, 360)
        assert hashlib.sha256(raster.convert("RGB").tobytes()).hexdigest() == bitmap(hot)
    saved = post_origin_copy(client, file, panel, chart=hot, patches=overrides, render=paint)
    assert saved.status_code == 201, saved.get_json()
    receipt = saved.get_json()
    cold_file, cold = open_page(read_origin_copy(receipt))
    assert cold["chart"]["model"]["dataset"] == hot["model"]["dataset"]
    assert [t["text"] for t in cold["chart"]["model"]["texts"]][1] == "January air"
    assert cold["chart"]["model"]["series"][1]["style"] == {
        "edgecolor": "#983A54",
        "facecolor": "#11CC55",
        "linewidth": 5,
    }
    assert drawing_signature(
        _render(client, cold["chart"], cold["overrides"], file=cold_file)
    ) == drawing_signature(paint)


@pytest.mark.parametrize("had_lake", [False, True])
def test_archived_matrix_keeps_edits_when_adopting_its_new_polygon(project, monkeypatch, had_lake):

    client, _ = project
    raw = (Path(__file__).parent / "fixtures/origin/originlab/Climate.opju").read_bytes()
    importer = originchart.import_selected_page
    with monkeypatch.context() as old:
        old.setattr(
            originchart,
            "import_selected_page",
            lambda *args, **kw: importer(
                *args,
                **{**kw, "native_drawing_polygons": had_lake, "native_drawing_outlines": False},
            ),
        )
        r = client.post("/api/assets/import?name=archived.opju", data=raw)
    assert r.status_code == 201, r.get_json()
    a = r.get_json()
    p = a["imported_chart"]
    chart = p["chart"]
    assert len(chart["model"]["dataset"]["columns"]) == (2 if had_lake else 0)
    r = post_origin_binding(client, a["id"], chart, grid_id="grid1", grid_edits=[[0, 0, 24.5]])
    assert r.status_code == 200, r.get_json()
    hot = r.get_json()
    edits = [*p["overrides"], dict(gid="fig.texts_1", prop="text", value="Saved January")]
    body = dict(
        id=a["id"],
        chart=hot,
        origin_source=p["origin_source"],
        patches=edits,
        chart_revision=_render(client, hot, edits, file=a["id"])["chart_revision"],
    )
    r = client.post("/api/assets/origin-copy", json=body)
    assert r.status_code == 409 and r.get_json()["code"] == "origin_copy_drawing_layout", (
        r.get_json()["code"]
    )
    upgrade = r.get_json()["params"]
    assert upgrade["chart"]["model"]["dataset"]["grids"] == hot["model"]["dataset"]["grids"]
    assert len(upgrade["chart"]["model"]["series"]) == 3
    body.update(
        chart=upgrade["chart"],
        chart_source=upgrade["source"],
        patches=[*edits, *upgrade["patches"]],
    )
    preview = client.post("/api/engine/render", json={**body, "inline_svg": True})
    assert preview.status_code == 200, preview.get_json()
    body["chart_revision"] = preview.get_json()["chart_revision"]
    r = client.post("/api/assets/origin-copy", json=body)
    assert r.status_code == 201, r.get_json()
    out = r.get_json()
    _, reopened, _, _ = originchart.import_page(read_origin_copy(out), hot["model"]["engine"])
    assert reopened["model"]["dataset"] == upgrade["chart"]["model"]["dataset"]
    assert reopened["model"]["texts"][1]["text"] == "Saved January"


def test_origin_polygon_unfilled_triangle_and_visibility_share_the_resized_record():
    from tavotto.engine import opju, originchart, originpolygon, originwrite

    raw = (Path(__file__).parent / "fixtures/origin/originlab/Climate.opju").read_bytes()

    def read(blob):
        (page, ids, records, props) = originchart.select_page(blob, "Graph4")
        _, _, (start,), stop = page
        _, at, _ = next(opju.plot_headers(blob, start, stop))
        drawings, incomplete = originpolygon.read(blob, start, at, layer=1, reserved=records)
        assert not incomplete
        return drawings[0]

    lake, _, _, _, _ = read(raw)
    cols = dict(zip(lake.columns, ([20, 65, 30], [30, 20, 62]), strict=True))
    changes = {}
    originwrite.replace_header_fields(
        raw, changes, opju.record_frame(raw, lake.header[0]), [(40, b"\xca", b"\xda")]
    )
    lake.write(
        raw,
        changes,
        cols,
        {"facecolor": "none"},
        originwrite._encode,
        originwrite.replace_header_fields,
    )
    copy = originwrite._assemble(raw, changes)
    _, xs, ys, style, visible = read(copy)
    assert len(xs) == 3 and xs == cols[lake.columns[0]] and ys == cols[lake.columns[1]]
    assert not visible and style["facecolor"] == "none"
