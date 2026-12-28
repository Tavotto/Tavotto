"""Origin HTTP tests for ternary, polar, contour and vector plots."""

from __future__ import annotations

import copy
import math
import re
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
from tavotto.engine import opju, originchart, originsave
from test_chart_native_api import (
    NS,
    NUMBER,
    _element,
    _render,
    _values,
    project as _native_project,
)

project = _native_project


def test_ternary_worksheet_captions_and_positioned_legend_survive_native_saves(project, tmp_path):

    client, _ = project
    raw = (Path(__file__).parent / "fixtures/origin/originlab/Ternary0at1node.opju").read_bytes()

    open_page = partial(import_origin_page, client, "Phase.opju", statuses=(200, 201))

    def check_legend(rendered, marker_xy, text_xy, painted):
        # Compare with Windows Origin Viewer's Copy Page, in 1/600 inch from the top left.
        group = ET.fromstring(rendered["svg"]).find(".//*[@id='axes_0.legend']")
        for tag, point in (("use", marker_xy), ("text", text_xy)):
            element = group.find(f".//{NS}{tag}")
            actual = [float(element.get(k)) for k in ("x", "y")]
            assert actual == pytest.approx([v * 0.12 for v in point], abs=0.8)
        frame = group.find(f".//{NS}path")
        if painted is None:
            assert _values(_element(rendered, "axes_0.legend"))["frameon"] is False
        else:
            fill, pen, width = painted
            assert all(
                value in frame.get("style")
                for value in (f"fill: {fill}", f"stroke: {pen}", f"stroke-width: {width}")
            )
            assert "Q" not in frame.get("d")

    file, page = open_page(raw)
    data = page["chart"]["model"]["dataset"]
    original = _render(client, page["chart"], page["overrides"], file=file)
    check_legend(original, (4930, 327), (5187, 391), ("#ffffff", "#000000", 0.5))
    for headers, detached, expected, style, geometry in (
        (
            {
                "Book1_A": {"label": "Alpha", "unit": "mol"},
                "Book1_C": {"label": "Gamma", "unit": "g", "comment": "Measured"},
            },
            [],
            ["B", "Gamma (g)", "Alpha (mol)", "Measured"],
            dict(
                fontsize=30.5,
                facecolor="#e7efc9",
                edgecolor="#9b2456",
                frame_linewidth=2.5,
                loc_frac=[0.51, 0.32],
            ),
            ((3597, 1401), (3952, 1489), ("#e7efc9", "#9b2456", 2.5)),
        ),
        (
            {"Book1_A": {"label": "", "unit": ""}, "Book1_C": {"label": "Delta", "comment": ""}},
            [dict(gid="fig.texts_3", prop="text", value="Gamma (g)")],
            ["B", "Gamma (g)", "A", "Delta"],
            dict(fontsize=18, facecolor="none", edgecolor="none", loc_frac=[0.25, 0.7]),
            ((1777, 3361), (1987, 3413), None),
        ),
    ):
        chart = page["chart"]
        response = post_origin_binding(client, file, chart, depth_headers=headers)
        assert response.status_code == 200, response.get_json()
        updated = response.get_json()
        patches = [
            *page["overrides"],
            *detached,
            *(dict(gid="axes_0.legend", prop=k, value=v) for k, v in style.items()),
        ]
        hot = _render(client, updated, patches, file=file)
        names = ["fig.texts_2", "fig.texts_3", "fig.texts_4", "axes_0.legend.texts_0"]
        assert [_values(_element(hot, name))["text"] for name in names] == expected
        response = post_origin_copy(client, file, page, chart=updated, patches=patches, render=hot)
        assert response.status_code == 201, response.get_json()
        saved = response.get_json()
        contents = read_origin_copy(saved)
        (_, _, [layer], stop), _, records, _ = originchart.select_page(contents, None)
        notes = originchart._texts(contents, layer, stop, {}, {})
        assert notes["ZF"][0] == ("Gamma (g)" if detached else "%(?Z)")
        assert notes["XB"][0] == "%(?X)" and notes["Legend"][0] == r"\l(1) %(1)"
        assert opju.worksheet_labels(contents, records["Book1_C"].labels)[1:] == (
            headers["Book1_C"]["label"],
            "g",
            headers["Book1_C"]["comment"],
        )
        file, page = open_page(contents)
        assert page["chart"]["model"]["dataset"] == data
        cold = _render(client, page["chart"], page["overrides"], file=file)
        assert [_values(_element(cold, name))["text"] for name in names] == expected
        check_legend(cold, *geometry)
        assert m.pdfbackend.compare_svg_preview_pixels(
            hot["svg"].encode(), cold["svg"].encode(), 1600, tmp_path
        )


def test_legacy_ternary_layout_with_literal_vertex_titles_can_save_a_native_style(
    project, monkeypatch
):
    client, _ = project
    raw = (Path(__file__).parent / "fixtures/origin/originlab/Ternary0at1node.opju").read_bytes()
    reader = originsave.origin_render
    with monkeypatch.context() as mp:
        mp.setattr(
            originsave,
            "origin_render",
            lambda *a, **kw: reader(*a, **{**kw, "native_header_captions": False}),
        )
        response = client.post("/api/assets/import?name=Legacy.opju", data=raw)
    assert response.status_code == 201
    asset = response.get_json()
    page = asset["imported_chart"]
    assert all("caption_parts" not in t for t in page["chart"]["model"]["texts"])
    patches = page["overrides"] + [dict(gid="axes_0.lines_0", prop="color", value="#1D67A3")]
    hot = _render(client, page["chart"], patches, file=asset["id"])
    response = post_origin_copy(
        client, asset["id"], page, chart=page["chart"], patches=patches, render=hot
    )
    assert response.status_code == 201, response.get_json()
    receipt = response.get_json()
    saved = read_origin_copy(receipt)
    opened = client.post("/api/assets/import?name=Current.opju", data=saved)
    assert opened.status_code == 201
    current = opened.get_json()["imported_chart"]
    assert current["chart"]["model"]["texts"][2]["caption_parts"][0]["column"] == "Book1_B"
    assert current["chart"]["model"]["series"][0]["style"]["color"].lower() == "#1d67a3"


@pytest.mark.parametrize("archived", [None, "native_ternary_grid", "native_base_ticks"])
def test_ternary_ticks_edit_and_reopen_independently(project, monkeypatch, archived):
    client, _ = project
    raw = (Path(__file__).parent / "fixtures/origin/originlab/Ternary0at1node.opju").read_bytes()
    with monkeypatch.context() as old:
        if archived:
            reader = originsave.origin_render
            old.setattr(
                originsave,
                "origin_render",
                lambda *a, **kw: reader(*a, **{**kw, archived: False}),
            )
        asset = client.post("/api/assets/import?name=Phase.opju", data=raw).get_json()
    page = asset["imported_chart"]
    body = dict(id=asset["id"], chart=page["chart"], origin_source=page["origin_source"])
    body["patches"] = [*page["overrides"], dict(gid="axes_0.lines_0", prop="markersize", value=9)]

    def render():
        r = client.post("/api/engine/render", json={**body, "inline_svg": True})
        assert r.status_code == 200, r.get_json()
        body["chart_revision"] = r.get_json()["chart_revision"]
        return ET.fromstring(r.get_json()["svg"])

    if archived:
        render()
        response = client.post("/api/assets/origin-copy", json=body)
        assert (
            response.status_code == 409 and response.get_json()["code"] == "origin_copy_axis_layout"
        ), response.get_json()
        upgrade = response.get_json()["params"]
        assert upgrade["chart"]["model"]["dataset"] == page["chart"]["model"]["dataset"]
        assert any(
            p["gid"] == "axes_0.zticks" and p["prop"] == "major_step" for p in upgrade["patches"]
        )
        body.update(
            chart=upgrade["chart"],
            chart_source=upgrade["source"],
            patches=body["patches"] + upgrade["patches"],
        )

    def geometry(svg):
        def group(gid):
            return svg.find(f".//*[@id='{gid}']")

        return (
            [
                path.get("d")
                for path in group("axes_0.xaxis").iter(f"{NS}path")
                if path.get("clip-path") and path.get("d")
            ],
            [(t.text, t.get("x"), t.get("y")) for t in group("axes_0.zaxis").iter(f"{NS}text")],
            [(t.get("x"), t.get("y")) for t in group("axes_0.lines_0").iter(f"{NS}use")],
        )

    original = geometry(render())
    assert all(original) and len(original[2]) == 32
    body["patches"].extend(
        dict(gid="axes_0.yticks", prop=k, value=v)
        for k, v in (
            ("major_step", 0.25),
            ("minor_visible", False),
            ("format", "%.1f"),
            ("fontsize", 14),
            ("color", "#234c80"),
        )
    )

    def slope(svg):
        return list(svg.find(".//*[@id='axes_0.yaxis']").iter(f"{NS}text"))

    hot = render()
    assert geometry(hot) == original
    assert [t.text for t in slope(hot)] == ["0.0", "0.3", "0.5", "0.8", "1.0"]
    assert float(slope(hot)[0].get("y")) == pytest.approx(508.2, abs=0.12)
    response = client.post("/api/assets/origin-copy", json=body)
    assert response.status_code == 201, response.get_json()
    receipt = response.get_json()
    saved = read_origin_copy(receipt)
    asset = client.post("/api/assets/import?name=Edited.opju", data=saved).get_json()
    page = asset["imported_chart"]
    body = dict(id=asset["id"], chart=page["chart"], patches=page["overrides"])
    cold = render()
    assert geometry(cold) == original

    def label_geometry(svg):
        return [
            (t.text, t.get("x"), t.get("y"), t.get("transform"), t.get("style")) for t in slope(svg)
        ]

    assert label_geometry(cold) == label_geometry(hot)

    # Edit the base on the already saved native copy. The fit of all four
    # other elements (X, Y, point series and legend) must survive the reload.
    def stationary(svg):
        def paths(gid):
            node = svg.find(f".//*[@id='{gid}']")
            return [
                (el.tag, tuple(el.get(k) for k in ("x", "y", "d", "style")), el.text)
                for el in node.iter()
                if el.tag in (f"{NS}text", f"{NS}path", f"{NS}use")
            ]

        return [
            paths(gid)
            for gid in ("axes_0.xaxis", "axes_0.yaxis", "axes_0.lines_0", "axes_0.legend")
        ]

    body.update(origin_source=page["origin_source"])
    body["patches"] = [
        *body["patches"],
        *(
            dict(gid="axes_0.zticks", prop=k, value=v)
            for k, v in (
                ("major_step", 0.2),
                ("minor_visible", False),
                ("fontsize", 14),
                ("color", "#24668b"),
                ("weight", "bold"),
                ("style", "italic"),
                ("format", "%.2f"),
            )
        ),
    ]
    still = stationary(cold)

    def base_labels(svg):
        return [
            (t.text, t.get("x"), t.get("y"), t.get("style"))
            for t in svg.find(".//*[@id='axes_0.zaxis']").iter(f"{NS}text")
        ]

    hot = render()
    assert stationary(hot) == still
    assert [t[0] for t in base_labels(hot)] == ["0.00", "0.20", "0.40", "0.60", "0.80", "1.00"]
    assert float(base_labels(hot)[0][2]) == pytest.approx(527.16, abs=0.2)
    response = client.post("/api/assets/origin-copy", json=body)
    assert response.status_code == 201, response.get_json()
    receipt = response.get_json()
    saved = read_origin_copy(receipt)
    asset = client.post("/api/assets/import?name=Base.opju", data=saved).get_json()
    page = asset["imported_chart"]
    body = dict(id=asset["id"], chart=page["chart"], patches=page["overrides"])
    cold = render()
    assert base_labels(cold) == base_labels(hot)
    assert stationary(cold) == still
    # Viewer independently measures the two lower title baselines at 556.92 pt
    # with a 14 pt base label. The upper vertex stays where the source placed it.
    for i, note in enumerate(page["chart"]["model"]["texts"]):
        if note.get("font_cell_edge"):
            expected = 556.92 if note["font_cell_edge"] == "top" else 73.68
            actual = cold.find(f".//*[@id='fig.texts_{i}']/{NS}text")
            assert float(actual.get("y")) == pytest.approx(expected, abs=0.35)

    if archived is None:
        body["origin_source"] = page["origin_source"]
        body["patches"].append(
            dict(gid="axes_0.zticks", prop="fontfamily", value="Times New Roman")
        )
        hot = render()
        assert all("Times New Roman" in label[3] for label in base_labels(hot))
        directory = Path(receipt["export_dir"])
        before = set(directory.iterdir())
        refused = client.post("/api/assets/origin-copy", json=body)
        noted_origin_copy(refused, ("axes_0.zticks", "fontfamily", "unsupported"))
        assert set(directory.iterdir()) == before


def test_origin_ternary_phase_keeps_three_components_and_native_vertex_titles(project):
    client, _ = project
    fixture = Path(__file__).parent / "fixtures/origin/originlab/Ternary0at1node.opju"
    original = fixture.read_bytes()

    open_page = partial(import_origin_page, client, "Phase.opju")

    def point_centres(view):
        svg = ET.fromstring(view["svg"])
        points = svg.find(".//*[@id='axes_0.lines_0']").findall(".//{*}use")
        return [(float(p.get("x")), float(p.get("y"))) for p in points]

    file_id, page = open_page(original)
    chart = page["chart"]
    (series,) = chart["model"]["series"]
    assert (series["x"], series["y"], series["ternary"]) == (
        "Book1_A",
        "Book1_B",
        {"z": "Book1_C", "x_vertex": "left"},
    )
    view = _render(client, chart, page["overrides"], file=file_id)
    source = point_centres(view)
    assert len(source) == 32
    # Measured from the original Windows Viewer EMF at 600 units per inch.
    for actual, expected in zip(
        source[:3], ((3160, 4039), (2960, 2697), (1613, 3724)), strict=True
    ):
        assert actual == pytest.approx([v * 0.12 for v in expected], abs=0.061)
    columns = copy.deepcopy(chart["model"]["dataset"]["columns"])
    for key, values in (
        ("Book1_A", [1, 0, 0, 0.19]),
        ("Book1_B", [0, 1, 0, 0.26]),
        ("Book1_C", [0, 0, 1, 0.27]),
    ):
        columns[key][:4] = values
    dataset = worksheet_tsv(columns)
    edit = post_origin_binding(client, file_id, chart, dataset_text=dataset)
    assert edit.status_code == 200, edit.get_json()
    chart = edit.get_json()
    title = next(
        el["gid"]
        for el in view["manifest"]["elements"]
        if el["role"] == "text"
        and any(prop["prop"] == "text" and prop["value"] == "B" for prop in el["editable"])
    )
    patches = page["overrides"] + [
        {"gid": "axes_0.lines_0", "prop": "color", "value": "#940E67"},
        {"gid": "axes_0.lines_0", "prop": "markersize", "value": 11},
        {"gid": title, "prop": "text", "value": "Beta"},
        {"gid": "axes_0.legend.texts_0", "prop": "text", "value": "Phase mix"},
    ]
    hot = _render(client, chart, patches, file=file_id)
    points = point_centres(hot)
    for actual, expected in zip(
        points[:4], ((1200, 4200), (3150, 823), (5100, 4200), (3367, 2980)), strict=True
    ):
        assert actual == pytest.approx([v * 0.12 for v in expected], abs=0.061)
    assert points[4:] == source[4:]
    result = post_origin_copy(client, file_id, page, chart=chart, patches=patches, render=hot)
    assert result.status_code == 201, result.get_json()
    result = result.get_json()
    copy_id, reopened = open_page(read_origin_copy(result))
    assert reopened["chart"]["model"]["dataset"]["columns"] == columns
    cold = _render(client, reopened["chart"], reopened["overrides"], file=copy_id)
    assert point_centres(cold) == points
    assert sorted(
        t.text for t in ET.fromstring(cold["svg"]).findall(".//{*}text") if t.text
    ) == sorted(["0.00", "0.25", "0.50", "0.75", "1.00"] * 2 + ["A", "C", "Beta", "Phase mix"])

    def title_xy(view):
        element = ET.fromstring(view["svg"]).find(f".//*[@id='{title}']/{NS}text")
        return [float(element.attrib[key]) for key in ("x", "y")]

    # Displacements in the Windows Viewer's EMF, including a second drag
    # after reopening the first copy. Its text origin is measured in 1/600 inch.
    for target, native_delta in (([0.52, 0.18], (194, 269)), ([0.57, 0.17], (325, -52))):
        before = title_xy(cold)
        edits = [*reopened["overrides"], dict(gid=title, prop="pos_frac", value=target)]
        for attempt in range(2):
            hot = _render(client, reopened["chart"], edits, file=copy_id)
            response = post_origin_copy(
                client, copy_id, reopened, chart=reopened["chart"], patches=edits, render=hot
            )
            result = response.get_json()
            if attempt == 0:
                assert (
                    response.status_code == 409 and result["code"] == "origin_copy_title_position"
                )
                (nearest,) = result["params"]["patches"]
                assert (nearest["gid"], nearest["prop"]) == (title, "pos_frac")
                edits.append(nearest)
            else:
                assert response.status_code == 201, result
        copy_id, reopened = open_page(read_origin_copy(result))
        cold = _render(client, reopened["chart"], reopened["overrides"], file=copy_id)
        after = title_xy(cold)
        assert after == title_xy(hot)
        assert [v - u for u, v in zip(before, after, strict=True)] == pytest.approx(
            [v * 0.12 for v in native_delta], abs=0.061
        )
        assert point_centres(cold) == points
    assert fixture.read_bytes() == original


@pytest.mark.parametrize("archived", [None, "native_vertex_titles", "native_vertex_anchors"])
def test_ternary_title_baselines_follow_the_displayed_font_on_native_reopen(
    project, monkeypatch, archived
):

    client, _ = project
    raw = (Path(__file__).parent / "fixtures/origin/originlab/Ternary0at1node.opju").read_bytes()

    upload = partial(import_origin_page, client, "Phase.opju")

    with monkeypatch.context() as old:
        if archived:
            read = originchart.import_selected_page
            old.setattr(
                originchart,
                "import_selected_page",
                lambda *a, **kw: read(*a, **{**kw, archived: False}),
            )
        file, imported = upload(raw)
    chart = imported["chart"]
    if archived == "native_vertex_anchors":
        # Exact ordinate stored before the introduction of relative anchors.
        assert chart["model"]["texts"][2]["y"] == 78.4351165803269
        assert all("font_cell_anchor" not in t for t in chart["model"]["texts"])
    titles = {
        t["text"]: f"fig.texts_{i}"
        for i, t in enumerate(chart["model"]["texts"])
        if t["text"] in ("A", "B", "C")
    }
    assert titles.keys() == {"A", "B", "C"}
    applied = [
        *imported["overrides"],
        dict(gid=titles["B"], prop="text", value="Beta"),
        dict(gid="axes_0.lines_0", prop="markersize", value=9),
    ]
    body = dict(id=file, chart=chart, origin_source=imported["origin_source"])

    def draw(payload):
        r = client.post("/api/engine/render", json={**payload, "inline_svg": True})
        assert r.status_code == 200, r.get_json()
        return r.get_json()

    def positions(view):
        svg = ET.fromstring(view["svg"])
        return {
            name: float(svg.find(f".//*[@id='{gid}']/{NS}text").attrib["y"])
            for name, gid in titles.items()
        }

    # Absolute EMF text baselines from separate Windows Viewer Copy Page runs.
    # The three native copies have the same worksheet and differ only in the label point size.
    for size, lower, top in ((12, 555.48, 75.84), (33, 574.44, 71.52), (44, 584.4, 69.0)):
        edits = [*applied, *(dict(gid=gid, prop="fontsize", value=size) for gid in titles.values())]
        body["patches"] = edits
        hot = draw(body)
        if archived:
            old_positions = positions(hot)
            r = client.post(
                "/api/assets/origin-copy", json={**body, "chart_revision": hot["chart_revision"]}
            )
            assert r.status_code == 409 and r.get_json()["code"] == "origin_copy_axis_layout", (
                r.get_json()
            )
            upgraded = r.get_json()["params"]
            assert upgraded["patches"] == []
            assert upgraded["chart"]["model"]["dataset"] == chart["model"]["dataset"]
            body.update(chart=upgraded["chart"], chart_source=upgraded["source"])
            hot = draw(body)
            assert (positions(hot) == old_positions) == (archived == "native_vertex_anchors")
            assert sum("font_cell_anchor" in t for t in upgraded["chart"]["model"]["texts"]) == 3
            archived = None
        expected = {"A": lower, "C": lower, "B": top}
        assert positions(hot) == pytest.approx(expected, abs=0.2)
        r = client.post(
            "/api/assets/origin-copy", json={**body, "chart_revision": hot["chart_revision"]}
        )
        assert r.status_code == 201, r.get_json()
        result = r.get_json()
        saved = read_origin_copy(result)
        other, reopened = upload(saved)
        cold = _render(client, reopened["chart"], reopened["overrides"], file=other)
        assert positions(cold) == positions(hot)
        assert any(t["text"] == "Beta" for t in reopened["chart"]["model"]["texts"])
        assert reopened["chart"]["model"]["series"][0]["style"]["markersize"] == 9


def test_polar_matrix_cells_and_horizontal_scale_reopen_from_native_copy(project):
    import json

    client, _ = project
    fixtures = Path(__file__).parent / "fixtures/origin"
    content = (fixtures / "originlab/PolarHeatmap.opju").read_bytes()
    viewer = json.loads((fixtures / "polar-heatmap-viewer.json").read_text())

    open_graph = partial(import_origin_page, client, "Polar.opju")

    def cells(replay, names):
        svg = ET.fromstring(replay["svg"])
        assert svg.find(".//*[@id='axes_0.spine_inner']") is None
        text = [t.text for t in svg.iter(NS + "text")]
        assert text == [*names, *viewer["scale_labels"]]
        paths = svg.find(".//*[@id='axes_0.fill_0']")
        return [(p.get("d"), p.get("style")) for p in paths]

    asset_id, page = open_graph(content)
    chart = page["chart"]
    before = _render(client, chart, page["overrides"], file=asset_id)
    names = viewer["angular_labels"].copy()
    unit = 72 / viewer["units_per_inch"]
    assert list(map(float, ET.fromstring(before["svg"]).get("viewBox").split())) == pytest.approx(
        [0, 0, *(v * unit for v in viewer["page"])]
    )
    for (path, style), (ix, iy, ox, oy, rgb) in zip(
        cells(before, names), viewer["sectors"], strict=True
    ):
        # Viewer enumerates the two ends of the sector's leading radial edge.
        assert [float(v) for v in NUMBER.findall(path)[:4]] == pytest.approx(
            [v * unit for v in (ix, iy, ox, oy)], abs=0.14
        )
        assert "C" in path and f"fill: {rgb.lower()}" in style

    grid = copy.deepcopy(chart["model"]["dataset"]["grids"]["grid1"]["values"])
    grid[0][0], grid[3][6], grid[-1][-1] = None, 10.5, 7.0
    names[2] = "Gene α"
    label_key = chart["model"]["axes"][0]["polar"]["sector_column"]
    response = post_origin_binding(
        client,
        asset_id,
        chart,
        dataset_text="\n".join([label_key, *names]),
        grid_id="grid1",
        grid_text="\n".join("\t".join("" if v is None else str(v) for v in row) for row in grid),
    )
    assert response.status_code == 200, response.get_json()
    bound = response.get_json()
    patches = [*page["overrides"], dict(gid="axes_1.colorbar", prop="cmap", value="viridis")]
    hot = _render(client, bound, patches, file=asset_id)
    painted = cells(hot, names)
    assert "fill: #800000" in painted[0][1]
    response = post_origin_copy(client, asset_id, page, chart=bound, patches=patches, render=hot)
    assert response.status_code == 201, response.get_json()
    receipt = response.get_json()
    cold_id, cold = open_graph(read_origin_copy(receipt))
    assert cold["chart"]["model"]["dataset"] == bound["model"]["dataset"]
    assert cells(_render(client, cold["chart"], cold["overrides"], file=cold_id), names) == painted


def test_radial_bubbles_match_viewer_and_reopen_with_linked_weights(project):
    import json

    client, _ = project
    fixtures = Path(__file__).parent / "fixtures/origin"
    source = (fixtures / "originlab/RadialBub.opju").read_bytes()
    reference = json.loads((fixtures / "radial-bubble-viewer.json").read_text())
    pt = 72 / reference["units_per_inch"]

    open_graph = partial(import_origin_page, client, "radial.opju")

    def snapshot(render, labels):
        svg = ET.fromstring(render["svg"])
        points = svg.find(".//*[@id='axes_0.scatter_0']")
        guides = svg.find(".//*[@id='axes_0.scatter_1']")
        assert len(points) == 80 and len(guides) == 4
        legend = svg.find(".//*[@id='axes_0.legend']")
        swatches = [
            p.get("style")[6:]
            for p in legend.iter(NS + "path")
            if re.fullmatch(r"fill: #[0-9a-f]{6}", p.get("style", ""))
        ]
        assert len(swatches) == 8
        for row, path in enumerate(points):
            assert f"fill: {swatches[row // 10]};" in path.get("style")
        text = [t.text for t in svg.iter(NS + "text")]
        assert all(t in text for t in labels)
        return points

    aid, asset = open_graph(source)
    chart = asset["chart"]
    before = _render(client, chart, asset["overrides"], file=aid)
    disks = snapshot(before, ["52.0", "89.7", "127.3", "165.0", *(f"c{i}" for i in range(1, 9))])
    for path, (cx, cy, diameter, rgb, alpha) in zip(disks, reference["disks"], strict=True):
        coords = [float(n) for n in NUMBER.findall(path.attrib["d"])]
        xs, ys = coords[::2], coords[1::2]
        assert (min(xs) + max(xs)) / 2 == pytest.approx(cx * pt, abs=0.08)
        assert (min(ys) + max(ys)) / 2 == pytest.approx(cy * pt, abs=0.08)
        assert max(xs) - min(xs) == pytest.approx(diameter * pt, abs=0.21)
        assert f"fill: #{rgb}" in path.attrib["style"]
        assert float(re.search(r"fill-opacity: ([\d.]+)", path.attrib["style"])[1]) == alpha / 255

    # Alter the range of diameters; the four labels come from the live column.
    columns = copy.deepcopy(chart["model"]["dataset"]["columns"])
    weights = columns["Book1_C@2"]
    weights[weights.index(max(weights))] = 230
    weights[weights.index(min(weights))] = 24
    rows = [list(columns), *zip(*columns.values(), strict=True)]
    reply = post_origin_binding(
        client, aid, chart, dataset_text="\n".join("\t".join(map(str, row)) for row in rows)
    )
    assert reply.status_code == 200, reply.get_json()
    chart = reply.get_json()
    overrides = asset["overrides"] + [
        dict(gid="axes_0.legend.texts_2", prop="text", value="Petals"),
        dict(gid="axes_0.scatter_0", prop="alpha", value=0.6),
        dict(gid="axes_0.scatter_0", prop="cmap", value="plasma"),
        dict(gid="axes_0.scatter_0", prop="edgecolor", value="#8e193f"),
        dict(gid="axes_0.scatter_0", prop="size", value=300),
        dict(gid="axes_0", prop="ylim", value=[0.25, 9.75]),
    ]
    hot = _render(client, chart, overrides, file=aid)
    captions = ["24.0", "92.7", "161.3", "230.0", "Petals"]
    expected = snapshot(hot, captions)
    reply = post_origin_copy(client, aid, asset, chart=chart, patches=overrides, render=hot)
    assert reply.status_code == 201, reply.get_json()
    receipt = reply.get_json()
    saved = read_origin_copy(receipt)
    records = opju.read_graphs(saved)[2]
    assert [
        v for short in "BCDEFGHI" for v in opju._column(saved, records["Book1_" + short], 80)
    ] == weights
    other, reopened = open_graph(saved)
    assert reopened["chart"]["model"]["axes"][0]["ylim"] == [0.25, 9.75]
    assert reopened["chart"]["model"]["dataset"]["columns"] == columns
    cold = _render(client, reopened["chart"], reopened["overrides"], file=other)
    props = _values(_element(cold, "axes_0.scatter_0"))
    assert (props["cmap"], props["edgecolor"]) == ("plasma", "#8e193f")
    colors = reopened["chart"]["model"]["series"][0]["point_scale"]["colors"]
    assert len(colors) == 14 and (colors[0], colors[-1]) == ("#240691", "#F5E926")
    assert [p.attrib for p in snapshot(cold, captions)] == [p.attrib for p in expected]


@pytest.mark.usefixtures("point_density_reader")
def test_ternary_density_dots_follow_the_worksheet_and_reopen_as_native_objects(project):
    from tavotto.engine import chartrecipe

    client, _ = project
    raw = (Path(__file__).parent / "fixtures/origin/originlab/TerDensity.opju").read_bytes()

    def open_page(content):
        response = client.post("/api/assets/import?name=density.opju", data=content)
        assert response.status_code == 201, response.get_json()
        asset = response.get_json()
        page = asset["imported_chart"]
        assert "density_estimate" in page["omissions"]
        return asset["id"], page

    asset, original = open_page(raw)
    chart = original["chart"]
    model = chart["model"]
    gid = "axes_0.scatter_0"
    before = _render(client, chart, original["overrides"], file=asset)
    # Baselines and strip corners from Viewer Copy Page, in 600 dpi page coordinates.
    for index, expected in enumerate(("Si", "Ca", "Al"), 3):
        note = _element(before, f"fig.texts_{index}")
        assert _values(note)["text"] == expected
        assert note["anchor"][1] * 4923 == pytest.approx(401 if index == 3 else 4038, abs=5)
    assert _element(before, "axes_1.colorbar")["bbox"] == pytest.approx(
        [1736 / 6432, 4235 / 4923, 2910 / 6432, 149 / 4923], abs=0.0003
    )
    assert _values(_element(before, "axes_1.title"))["text"] == "Increasing Density →"
    assert _element(before, "axes_1.title")["anchor"][1] * 4923 == pytest.approx(4611, abs=4)
    # The native frame is painted on top of the dense cluster at the vertex.
    order = [node.get("id") for node in ET.fromstring(before["svg"]).iter()]
    assert order.index(gid) < order.index("axes_0.lines_0")
    parts = _element(before, gid)["data_fingerprint"]["parts"]
    assert parts["array"]["shape"] == [1422]
    assert parts["offsets"]["shape"] == [1422, 2]
    for item in chartrecipe.chart_fingerprints(model, {"series:plot1": {"primary_gid": gid}}):
        assert parts[item["part"]] == item["digest"]
    columns = copy.deepcopy(model["dataset"]["columns"])
    columns["Book1_A"][0] = 0.25
    table = [
        "\t".join(columns),
        *["\t".join(map(str, row)) for row in zip(*columns.values(), strict=True)],
    ]
    response = post_origin_binding(client, asset, chart, dataset_text="\n".join(table))
    assert response.status_code == 200, response.get_json()
    edited = response.get_json()
    data_view = _render(client, edited, original["overrides"], file=asset)
    changed = _element(data_view, gid)["data_fingerprint"]["parts"]
    assert changed["array"] != parts["array"]
    assert changed["offsets"] != parts["offsets"]
    assert changed["sizes"] == parts["sizes"]
    edits = [
        dict(gid=gid, prop="size", value=30),
        dict(gid="axes_0.xticks", prop="fontsize", value=16),
        dict(gid="axes_0.yticks", prop="fontsize", value=18),
        dict(gid="axes_0.zticks", prop="fontsize", value=14),
        dict(gid="axes_0.lines_4", prop="linewidth", value=1.5),
        dict(gid="axes_0.lines_4", prop="color", value="#175b87"),
        dict(gid="axes_1.colorbar", prop="cmap", value="viridis"),
        dict(gid="axes_1.title", prop="text", value="Relative density"),
    ]
    overrides = original["overrides"] + edits
    hot = _render(client, edited, overrides, file=asset)
    # Changing the palette must not revive the horizontal scale's hidden numbers.
    for view in (before, hot):
        assert _values(_element(view, "axes_1.colorbar"))["tick_fontsize"] == 8
        assert not any(el["gid"].startswith("axes_1.xtick") for el in view["manifest"]["elements"])
    saved = post_origin_copy(client, asset, original, chart=edited, patches=overrides, render=hot)
    assert saved.status_code == 201, saved.get_json()
    receipt = saved.get_json()
    fresh, cold = open_page(read_origin_copy(receipt))
    assert cold["chart"]["model"]["dataset"]["columns"] == columns
    reopened = _render(client, cold["chart"], cold["overrides"], file=fresh)
    assert reopened["svg"] == hot["svg"]
    for patch in edits:
        assert _values(_element(reopened, patch["gid"]))[patch["prop"]] == patch["value"]


def test_bubble_worksheet_data_and_palette_roundtrip_native_file(project):
    from tavotto.engine import chartmodel, chartrecipe, opju

    client, _ = project
    raw = (Path(__file__).parent / "fixtures/origin/originlab/MatrixBubble.opju").read_bytes()

    open_page = partial(import_origin_page, client, "bubbles.opju")

    def disks(svg, gid):
        group = ET.fromstring(svg).find(f".//*[@id='{gid}']")
        return [
            (p.attrib["d"], re.search(r"fill: (#[0-9a-f]{6})", p.attrib["style"])[1]) for p in group
        ]

    asset, original = open_page(raw)
    chart = original["chart"]
    model = chart["model"]
    (series,) = model["series"]
    scale = series["point_scale"]
    assert model["axes"][0]["category_column"] == series["x"] == "Book2_A@2"
    assert model["axes"][0]["y_category_column"] == series["y"] == "Book2_B@2"
    assert scale["column"] == scale["size_column"] == "Book2_C@2"
    assert scale["size_key"]["values"] == [50, 75, 100, 125, 150]
    assert (scale["levels"][0], scale["levels"][-1]) == (52, 165)
    columns = {k: list(v) for k, v in model["dataset"]["columns"].items()}
    xs, ys = chartmodel.series_coordinates(series, columns)
    assert xs == list(range(1, 11)) * 8 and ys == [y for y in range(1, 9) for _ in range(10)]
    gid = "axes_0.scatter_0"
    guide = "axes_0.scatter_1"
    before = _render(client, chart, original["overrides"], file=asset)
    # The first and last centres were measured in the 6432 × 4923 native page.
    # Inverting the Y axis must leave all eight rows within the selection box.
    assert _element(before, gid)["bbox"] == pytest.approx(
        [993 / 6432, 790 / 4923, (4937 - 993) / 6432, (3954 - 790) / 4923], abs=0.0003
    )
    marks = disks(before["svg"], gid)
    assert len(marks) == 80 and marks[0][1] == "#9bd4b5"
    assert [ink for _, ink in disks(before["svg"], guide)] == [marks[0][1]] * 5
    parts = _element(before, gid)["data_fingerprint"]["parts"]
    for item in chartrecipe.chart_fingerprints(
        model, {"series:" + series["id"]: {"primary_gid": gid}}
    ):
        assert parts[item["part"]] == item["digest"]
    assert columns["Book2_C@2"][0] == 122
    columns["Book2_C@2"][0] = 70
    table = [
        "\t".join(columns),
        *["\t".join(map(str, row)) for row in zip(*columns.values(), strict=True)],
    ]
    reply = post_origin_binding(client, asset, chart, dataset_text="\n".join(table))
    assert reply.status_code == 200, reply.get_json()
    chart = reply.get_json()
    hot = _render(client, chart, original["overrides"], file=asset)
    data_edit = disks(hot["svg"], gid)
    assert data_edit[1:] == marks[1:]
    assert data_edit[0][0] != marks[0][0] and data_edit[0][1] == "#b81e48"
    assert [(d, data_edit[0][1]) for d, _ in disks(before["svg"], guide)] == disks(
        hot["svg"], guide
    )
    overrides = original["overrides"] + [dict(gid="axes_1.colorbar", prop="cmap", value="viridis")]
    hot = _render(client, chart, overrides, file=asset)
    colored = disks(hot["svg"], gid)
    assert [d for d, _ in colored] == [d for d, _ in data_edit]
    assert colored[0][1] != data_edit[0][1]
    assert all(ink == colored[0][1] for _, ink in disks(hot["svg"], guide))
    overrides.append(dict(gid=gid, prop="size", value=300))
    hot = _render(client, chart, overrides, file=asset)
    resized = disks(hot["svg"], gid)
    assert _values(_element(hot, gid))["size"] == 300
    assert [ink for _, ink in resized] == [ink for _, ink in colored]
    assert all(a[0] != b[0] for a, b in zip(resized, colored, strict=True))
    reply = post_origin_copy(client, asset, original, chart=chart, patches=overrides, render=hot)
    assert reply.status_code == 201, reply.get_json()
    receipt = reply.get_json()
    saved = read_origin_copy(receipt)
    records = opju.read_graphs(saved)[2]
    source_weights = [
        value
        for short in "BCDEFGHI"
        for value in opju._column(saved, records["Book2_" + short], opju.MAX_JSON_NODES)
    ]
    assert source_weights == columns[scale["size_column"]]
    fresh, cold = open_page(saved)
    assert cold["chart"]["model"]["dataset"]["columns"] == columns
    new_scale = cold["chart"]["model"]["series"][0]["point_scale"]
    factors = [v * new_scale["diameter_factor"] for v in columns[new_scale["size_column"]]]
    assert sum(d * d for d in factors) / len(factors) == pytest.approx(300)
    assert new_scale["diameter_factor"] < scale["diameter_factor"]
    replay = _render(client, cold["chart"], cold["overrides"], file=fresh)
    for target in (gid, guide):
        assert disks(replay["svg"], target) == disks(hot["svg"], target)


def test_polar_line_projects_worksheet_degrees_and_saves_a_native_copy(project):
    from tavotto.engine import chartrecipe

    client, _ = project
    raw = (Path(__file__).parent / "fixtures/origin/originlab/pColormapLine.opju").read_bytes()

    open_page = partial(import_origin_page, client, "polar.opju")

    gid = "axes_0.collections_0"

    def measure(result, chart, maximum=63.05):
        root = ET.fromstring(result["svg"])
        model = chart["model"]
        axis = model["axes"][0]
        assert axis["kind"] == "polar" and axis["polar"]["label_angle_deg"] == 30
        axes = root.find(".//*[@id='axes_0']")
        assert [t.text for t in axes.iter(NS + "text")] == [
            *(f"{a}°" for a in range(0, 360, 30)),
            *({63.05: ["0", "16", "32", "48", "63"], 80: ["0", "20", "40", "60", "80"]}[maximum]),
        ]
        scale = root.find(".//*[@id='axes_1']")
        assert [t.text for t in scale.iter(NS + "text")] == [
            "22.40",
            "27.06",
            "31.71",
            "36.37",
            "41.03",
            "45.69",
            "50.34",
            "55.00",
        ]
        paths = list(root.find(f".//*[@id='{gid}']"))
        xs = model["dataset"]["columns"]["Book1_A"]
        ys = model["dataset"]["columns"]["Book1_B"]
        assert len(paths) == len(xs) - 1 == 360
        assert model["series"][0]["stroke_scale"]["column"] == "Book1_B"
        left, top, width, height = axis["rect"]
        xy = [
            (
                left + width / 2 * (1 + r / maximum * math.cos(math.radians(t))),
                top + height / 2 * (1 - r / maximum * math.sin(math.radians(t))),
            )
            for t, r in zip(xs, ys, strict=True)
        ]
        for path, a, b in zip(paths, xy[:-1], xy[1:], strict=True):
            assert list(map(float, NUMBER.findall(path.get("d")))) == pytest.approx(
                (*a, *b), abs=1e-5
            )
        actual = _element(result, gid)["data_fingerprint"]["parts"]
        expected = chartrecipe.chart_fingerprints(model, {"series:plot1": {"primary_gid": gid}})
        assert {e["part"]: e["digest"] for e in expected} == actual
        return [re.search(r"stroke: (#[0-9a-f]{6})", p.get("style"))[1] for p in paths]

    file, panel = open_page(raw)
    chart = panel["chart"]
    initial = measure(_render(client, chart, panel["overrides"], file=file), chart)
    cols = copy.deepcopy(chart["model"]["dataset"]["columns"])
    cols["Book1_A"][90], cols["Book1_B"][90] = 114, -28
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
    patches = [*panel["overrides"], dict(gid=gid, prop="linewidth", value=3)]
    hot = _render(client, edited, patches, file=file)
    colors = measure(hot, edited)
    assert [i for i, (a, b) in enumerate(zip(initial, colors, strict=True)) if a != b] == [90]
    assert colors[90] == "#fef8bc"
    patches.extend(
        [
            dict(gid="axes_0", prop="ylim", value=[0, 80]),
            dict(gid="axes_1.colorbar", prop="cmap", value="viridis"),
        ]
    )
    hot = _render(client, edited, patches, file=file)
    colors = measure(hot, edited, 80)
    response = post_origin_copy(client, file, panel, chart=edited, patches=patches, render=hot)
    assert response.status_code == 201, response.get_json()
    out = response.get_json()
    cold_file, cold = open_page(read_origin_copy(out))
    restored = cold["chart"]
    assert restored["model"]["dataset"]["columns"] == cols
    assert restored["model"]["series"][0]["style"]["linewidth"] == 3
    assert restored["model"]["axes"][0]["ylim"] == [0, 80]
    assert restored["model"]["series"][0]["stroke_scale"]["palette"] == "viridis"
    assert (
        measure(_render(client, restored, cold["overrides"], file=cold_file), restored, 80)
        == colors
    )


def test_wind_vectors_replay_worksheet_edits_against_origin_viewer(project):
    import hashlib
    import struct

    from tavotto.engine import chartrecipe, opju

    client, _ = project
    raw = (Path(__file__).parent / "fixtures/origin/originlab/WindVectorStick.opju").read_bytes()

    open_page = partial(import_origin_page, client, "wind.opju")

    gid = "axes_0.fill_0"

    def check_render(result, chart, digest, width):
        root = ET.fromstring(result["svg"])
        paths = root.find(f".//*[@id='{gid}']").findall(NS + "path")
        assert len(paths) == 1152
        # Independently hashed from Origin Viewer 10.4 Copy Page EMF+ records.
        # Per worksheet row: tail, tip, the two sorted head corners, RGB.
        page = bytearray()
        for path in paths:
            coords = list(map(float, NUMBER.findall(path.attrib["d"])))
            pts = list(zip(coords[::2], coords[1::2], strict=True))
            assert len(pts) == 7
            assert math.dist(pts[0], pts[3]) == pytest.approx(width, abs=2e-6)
            tail = [(a + b) / 2 for a, b in zip(pts[0], pts[3], strict=True)]
            points = [tail, pts[4], *sorted(pts[5:])]
            grid = [v / 0.12 for point in points for v in point]
            assert all(abs(v - round(v)) < 1e-5 for v in grid)
            ink = re.search(r"fill: #([0-9a-f]{6})", path.attrib["style"])[1]
            page.extend(struct.pack("<8h", *(round(v) for v in grid)) + bytes.fromhex(ink))
        assert hashlib.sha256(page).hexdigest() == digest
        texts = [text.text.replace("−", "-") for text in root.iter(NS + "text")]
        # System date plus time: year/month/day whatever the machine's locale.
        assert texts == [
            *(f"2019/12/{day} 00:00" for day in range(15, 20)),
            "-30",
            "-20",
            "-10",
            "0",
            "10",
            "20",
            "0.03",
            "3.66",
            "ws (mm/s)",
        ]
        expected = chartrecipe.chart_fingerprints(
            chart["model"], {"series:plot1": {"primary_gid": gid}}
        )
        assert {p["part"]: p["digest"] for p in expected} == _element(result, gid)[
            "data_fingerprint"
        ]["parts"]

    asset, source = open_page(raw)
    chart = source["chart"]
    columns = copy.deepcopy(chart["model"]["dataset"]["columns"])
    series = chart["model"]["series"][0]
    scale = series["stroke_scale"]
    vectors = scale["vectors"]
    assert (
        series["x"],
        series["y"],
        vectors["direction"],
        vectors["magnitude"],
        scale["column"],
    ) == ("Book4_A@2", "Book4_B@2", "Book4_C@2", "Book4_D@2", "Book4_D@2")
    before = _render(client, chart, source["overrides"], file=asset)
    check_render(
        before, chart, "dfec10c844a50daa72a57cbad14d0a4f6cc29c644b72990156489b9782cd0427", 0.5
    )
    columns[vectors["direction"]][9] = 90
    columns[vectors["magnitude"]][9] = 2.5
    table = [
        "\t".join(columns),
        *["\t".join(map(str, row)) for row in zip(*columns.values(), strict=True)],
    ]
    reply = post_origin_binding(client, asset, chart, dataset_text="\n".join(table))
    assert reply.status_code == 200, reply.get_json()
    edited = reply.get_json()
    overrides = source["overrides"] + [dict(gid=gid, prop="linewidth", value=1.5)]
    hot = _render(client, edited, overrides, file=asset)
    edited_digest = "b98d96e14065de5177d8fe97c761bb24b6e6909a03a36d79db12b4f64f4cfe49"
    check_render(hot, edited, edited_digest, 1.5)
    response = post_origin_copy(client, asset, source, chart=edited, patches=overrides, render=hot)
    assert response.status_code == 201, response.get_json()
    receipt = response.get_json()
    saved = read_origin_copy(receipt)
    cold_asset, cold = open_page(saved)
    assert cold["chart"]["model"]["dataset"]["columns"] == columns
    check_render(
        _render(client, cold["chart"], cold["overrides"], file=cold_asset),
        cold["chart"],
        edited_digest,
        1.5,
    )
    # The plotted worksheet is a copy. Its source observations remain intact.
    old_records = opju.read_graphs(raw)[2]
    new_records = opju.read_graphs(saved)[2]
    for key in ("Book4_A", "Book4_B", "Book4_C"):
        old, new = old_records[key], new_records[key]
        assert raw[old.start : old.end] == saved[new.start : new.end]


def test_xyz_contour_restores_changed_worksheet_palette_and_axes(project):
    from tavotto.engine import chartrecipe

    client, _ = project
    source = Path(__file__).parent / "fixtures/origin/originlab/TriContourNoLine.opju"

    open_page = partial(import_origin_page, client, "surface.opju")

    file, panel = open_page(source.read_bytes())
    chart = panel["chart"]
    model = chart["model"]
    surface = model["series"][0]
    spec = surface["contour_scale"]
    assert (surface["kind"], surface["x"], surface["y"], spec["column"]) == (
        "contour",
        "Book1_A",
        "Book1_B",
        "Book1_C",
    )
    assert len(spec["levels"]) == 89 and len(spec["colors"]) == 88
    assert [model["axes"][0][k] for k in ("xlabel", "ylabel")] == ["A", "B"]
    assert spec["colorbar_title"] == "C" and spec["colorbar_extend"] == "both"
    columns = copy.deepcopy(model["dataset"]["columns"])
    assert all(len(values) == 10201 for values in columns.values())
    for key, value in zip(("Book1_A", "Book1_B", "Book1_C"), (5.447, 5.257, 158), strict=True):
        columns[key][4996] = value
    bound = post_origin_binding(
        client,
        file,
        chart,
        dataset_text="\n".join(
            "\t".join(map(str, row))
            for row in (columns.keys(), *zip(*columns.values(), strict=True))
        ),
    )
    assert bound.status_code == 200, bound.get_json()
    edited = bound.get_json()
    gid = "axes_0.fill_0"
    patches = [
        *panel["overrides"],
        dict(gid="axes_1.colorbar", prop="cmap", value="viridis"),
        dict(gid="axes_0", prop="spine_top_color", value="#5c286b"),
    ]
    hot = _render(client, edited, patches, file=file)
    fingerprint = chartrecipe.chart_fingerprints(
        edited["model"], {"series:plot1": {"primary_gid": gid}}
    )[0]
    assert fingerprint["part"] == "xyz"
    assert _element(hot, gid)["data_fingerprint"]["parts"]["xyz"] == fingerprint["digest"]
    receipt = post_origin_copy(client, file, panel, chart=edited, patches=patches, render=hot)
    assert receipt.status_code == 201, receipt.get_json()
    saved = receipt.get_json()
    other, reopened = open_page(read_origin_copy(saved))
    cold = reopened["chart"]["model"]
    assert cold["dataset"]["columns"] == columns and cold["axes"] == model["axes"]
    assert cold["series"][0]["contour_scale"]["palette"] == "viridis"
    redraw = _render(client, reopened["chart"], reopened["overrides"], file=other)
    for view in (hot, redraw):
        axes = _values(_element(view, "axes_0"))
        assert axes["spine_top_color"] == axes["spine_bottom_color"] == "#5c286b"
        assert _element(view, gid)["data_fingerprint"]["parts"]["xyz"] == fingerprint["digest"]

    assert hot["svg"] == redraw["svg"]


@pytest.mark.parametrize("archived", [False, True])
def test_contour_scale_title_native_save(project, monkeypatch, archived):

    client, _ = project
    raw = (Path(__file__).parent / "fixtures/origin/originlab/TriContourNoLine.opju").read_bytes()

    upload = partial(import_origin_page, client, "surface.opju", statuses=(200, 201))

    with monkeypatch.context() as old:
        if archived:
            reader = originchart.import_selected_page

            def old_reader(*args, **kwargs):
                result = reader(*args, **kwargs)
                del result[1]["model"]["series"][0]["contour_scale"]["colorbar_style"]["title"]
                return result

            old.setattr(originchart, "import_selected_page", old_reader)
        file, panel = upload(raw)
    chart = panel["chart"]
    spec = chart["model"]["series"][0]["contour_scale"]
    gid = "axes_1.title"

    def save(edits):
        patches = [*panel["overrides"], *[dict(gid=gid, prop=k, value=v) for k, v in edits.items()]]
        hot = _render(client, chart, patches, file=file)
        response = post_origin_copy(client, file, panel, chart=chart, patches=patches, render=hot)
        return hot, response

    if archived:
        _, response = save({})
        assert response.status_code == 409, response.get_json()
        upgrade = response.get_json()
        assert upgrade["code"] == "origin_copy_axis_layout"
        spec.update(upgrade["params"]["scales"]["plot1"])
    assert spec["colorbar_title"] == "C"
    assert spec["colorbar_style"]["title"]["fontsize"] == 22

    # Copy Page uses 600 dpi, including its font-height and baseline rounding.
    def baseline(view):
        return float(ET.fromstring(view["svg"]).find(f".//*[@id='{gid}']//{{*}}text").get("y"))

    original = _render(client, chart, panel["overrides"], file=file)
    assert baseline(original) == pytest.approx(434 * 0.12, abs=0.12)
    _, refused = save({"fontsize": 13.125})
    noted_origin_copy(refused, ("axes_1.title", "fontsize", "unsupported"))
    hot, response = save({"text": "Measured height (mm)", "fontsize": 30, "color": "#804020"})
    assert response.status_code == 201, response.get_json()
    receipt = response.get_json()
    saved = read_origin_copy(receipt)
    file, panel = upload(saved)
    chart = panel["chart"]
    spec = chart["model"]["series"][0]["contour_scale"]
    assert spec["colorbar_title"] == "Measured height (mm)"
    assert spec["colorbar_style"]["title"]["color"].lower() == "#804020"
    cold = _render(client, chart, panel["overrides"], file=file)
    assert baseline(cold) == pytest.approx(420 * 0.12, abs=0.12)
    assert hot["svg"] == cold["svg"]
    _, again = save({"fontsize": 12})
    assert again.status_code == 201, again.get_json()
    out = again.get_json()
    file, panel = upload(read_origin_copy(out))
    assert baseline(
        _render(client, panel["chart"], panel["overrides"], file=file)
    ) == pytest.approx(452 * 0.12, abs=0.12)
