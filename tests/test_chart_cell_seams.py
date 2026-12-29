"""Touching heatmap cells must not show a pale seam in vector viewers."""

import io
import re
from pathlib import Path

import matplotlib
import pytest
from matplotlib.figure import Figure
from matplotlib.patches import Rectangle

from tavotto import app
from tavotto.engine import chartcells, chartlooks, originsave
from test_chart_native_api import _render, project as _native_project
from test_origin_plot_visibility import _open, _view

project = _native_project


def _cells(style, cell_gaps=(0, 0)):
    figure = Figure()
    ax = figure.add_axes((0, 0, 1, 1))
    ax.set(xlim=(0, 2), ylim=(0, 2))
    cells = chartcells.draw(
        ax,
        [[1.0, 2.0], [3.0, 4.0]],
        (0, 2, 0, 2),
        {},
        matplotlib.colormaps["viridis"],
        matplotlib.colors.Normalize(1, 4),
        dict(style),
        cell_gaps=list(cell_gaps),
    )
    cells.set_gid("cells")
    ax.add_patch(Rectangle((0, 0), 0, 0))
    out = io.BytesIO()
    with matplotlib.rc_context({"svg.fonttype": "none"}):
        figure.savefig(out, format="svg")
    svg = out.getvalue().decode()
    group = svg[svg.index('id="cells"') :]
    return cells, group[: group.index("</g>")]


def test_opaque_touching_cells_are_stroked_in_their_own_colour():
    cells, svg = _cells({"linewidth": 0})
    assert svg.count("stroke-width: 0.25") == 4
    for colour in ("#440154", "#fde725"):
        assert f"fill: {colour}; stroke: {colour}" in svg
    assert cells.touching
    # Only while painting: the border facts stay what the project states.
    assert not any(cells.get_linewidth())


@pytest.mark.parametrize(
    ("style", "gaps"),
    [
        ({"linewidth": 0, "alpha": 0.5}, (0, 0)),
        ({"linewidth": 2, "edgecolor": "#ff0000"}, (0, 0)),
        ({"linewidth": 0}, (0.1, 0.1)),
    ],
    ids=["translucent", "bordered", "spaced"],
)
def test_other_cells_keep_their_own_pen(style, gaps):
    cells, svg = _cells(style, gaps)
    assert "stroke-width: 0.25" not in svg
    # Translucent cells still meet, so SVG viewers are still told to keep hard edges.
    assert cells.touching == (style.get("alpha") == 0.5)


@pytest.mark.parametrize("orientation", ["vertical", "horizontal"])
@pytest.mark.parametrize("alpha", [None, 0.5])
def test_colour_scale_blocks_meet_without_a_seam(alpha, orientation):
    figure = Figure()
    ax = figure.add_axes((0, 0, 0.5, 1))
    image = ax.imshow([[1.0, 2.0]], alpha=alpha)
    box = (0.7, 0.1, 0.1, 0.8) if orientation == "vertical" else (0.55, 0.45, 0.4, 0.1)
    cbar = figure.colorbar(image, cax=figure.add_axes(box), orientation=orientation)
    # 与产品一样保持矢量色段；matplotlib 默认超过 50 段就栅格化。
    cbar.n_rasterize = 1000
    cbar.solids.set_rasterized(False)
    chartcells.seal_scale(cbar, 1)
    # 改色表、重建色段之后仍要补；半透明叠细线会变深，只关抗锯齿。
    image.set_clim(0, 5)
    out = io.BytesIO()
    figure.savefig(out, format="svg")
    assert cbar.solids.touching
    assert ("stroke-width: 0.25" in out.getvalue().decode()) == (alpha is None)


def test_the_strips_of_a_colour_filled_waterfall_meet(project):
    client, _ = project
    raw = (Path(__file__).parent / "fixtures/origin/originlab/waterfallcolorfill.opju").read_bytes()
    svg = _view(client, _open(client, raw, "strips", "Graph1"))["svg"]
    groups = re.findall(r'<g id="axes_0\.fill_\d+"[^>]*>', svg)
    assert groups and all('shape-rendering="crispEdges"' in g for g in groups)
    assert "stroke-width: 0.25" in svg[svg.index(groups[0]) :][:2000]


def test_the_preview_asks_for_hard_edges_on_an_origin_heatmap(tmp_path):
    from tavotto import app

    (tmp_path / "p").mkdir()
    app.open_project(str(tmp_path / "p"))
    raw = (Path(__file__).parent / "fixtures/origin/origin104/default-matrix.opju").read_bytes()
    with app.app.test_request_context():
        svg = originsave.origin_render(app._origin_host(), raw, None, "Heatmap")[4]
    assert svg.count(b'shape-rendering="crispEdges"') == 4  # 格子、色条与两端色块


def _cell_paths(pdf_path):
    """Return the fill colour, stroke colour, pen width and bounds of each filled path."""
    import ctypes

    import pypdfium2
    import pypdfium2.raw as raw

    def colour(getter, obj):
        rgba = [ctypes.c_uint() for _ in range(4)]
        assert getter(obj, *rgba)
        return tuple(v.value for v in rgba)

    found = []
    with pypdfium2.PdfDocument(pdf_path) as pdf:
        page = pdf[0]
        for obj in page.get_objects(filter=[raw.FPDF_PAGEOBJ_PATH], max_depth=4):
            fill, stroke, width = ctypes.c_int(), ctypes.c_int(), ctypes.c_float()
            assert raw.FPDFPath_GetDrawMode(obj, fill, stroke)
            assert raw.FPDFPageObj_GetStrokeWidth(obj, width)
            if fill.value and stroke.value:
                found.append(
                    (
                        colour(raw.FPDFPageObj_GetFillColor, obj),
                        colour(raw.FPDFPageObj_GetStrokeColor, obj),
                        round(width.value, 3),
                    )
                )
        page.close()
    return found


def test_an_exported_origin_heatmap_strokes_each_cell_in_its_own_colour(tmp_path):
    from tavotto import app
    from tavotto.engine import chartprofile

    (tmp_path / "p").mkdir()
    app.open_project(str(tmp_path / "p"))
    client = app.app.test_client()
    # An 8 x 8 triangle heatmap saved by an earlier Origin: 36 touching cells.
    raw = (Path(__file__).parent / "fixtures/origin/originlab/triHeatmap.opju").read_bytes()
    response = client.post("/api/assets/import?name=cells.opju", data=raw)
    assert response.status_code == 201, response.get_json()
    file, panel = response.get_json()["id"], response.get_json()["imported_chart"]
    body = {"id": file, "chart": panel["chart"], "patches": panel["overrides"], "inline_svg": True}
    manifest = client.post("/api/engine/render", json=body).get_json()["manifest"]
    cells = next(e for e in manifest["elements"] if e["gid"] == "axes_0.fill_0")
    # The border width the editor offers stays what the project states.
    assert {f["prop"]: f["value"] for f in cells["editable"]}["linewidth"] == 0
    exported = client.post(
        "/api/export",
        json={
            "scope": "original",
            "filename": "Cells",
            "formats": ["pdf"],
            "original": {
                "figure_id": file,
                "source_kind": "vector",
                "w_mm": manifest["size_mm"][0],
                "h_mm": manifest["size_mm"][1],
                "chart": panel["chart"],
                "chart_render_profile": chartprofile.NATIVE_PROFILE,
                "overrides": panel["overrides"],
            },
        },
    )
    result = exported.get_json()
    assert exported.status_code == 200 and result["status"] == "done", result
    paths = _cell_paths(Path(result["export_dir"]) / result["outputs"][0]["name"])
    sealed = [(fill, stroke) for fill, stroke, width in paths if width == 0.25]
    assert len(sealed) == 36 + 72  # 36 个格子，色条 72 段
    assert all(fill == stroke for fill, stroke in sealed)


def test_a_refinement_is_left_out_one_version_at_a_time(monkeypatch):
    monkeypatch.setattr(chartlooks, "ORDER", ("first", "second", "third"))
    with chartlooks.without() as applied:
        assert chartlooks.applies("third") and chartlooks.applies("first")
    assert chartlooks.former(applied) == [["third"], ["first", "third"]]
    with chartlooks.without(["third"]) as applied:
        assert not chartlooks.applies("third") and chartlooks.applies("second")
    assert applied == {"second"}
    with pytest.raises(ValueError):
        chartlooks.applies("fourth")
    with pytest.raises(ValueError), chartlooks.without(["fourth"]):
        pass


@pytest.mark.parametrize("sample", ["originlab/triHeatmap", "origin104/default-matrix"])
def test_a_panel_saved_before_the_seams_were_closed_opens_edits_and_saves(
    project, monkeypatch, sample
):
    client, _ = project
    raw = (Path(__file__).parent / f"fixtures/origin/{sample}.opju").read_bytes()
    producer = app._chart_scaffold_via_worker
    with monkeypatch.context() as former:
        former.setattr(
            app,
            "_chart_scaffold_via_worker",
            lambda *args, **kwargs: producer(
                *args,
                **{**kwargs, "former_looks": ["cell_seams", "scale_seams", "scale_end_seams"]},
            ),
        )
        page = "Heatmap" if sample.endswith("matrix") else "Graph1"
        panel = _open(client, raw, "former", page)
        before = _view(client, panel)
    assert "crispEdges" not in before["svg"]
    reopened = _view(client, panel)
    assert reopened["svg"] == before["svg"]
    copied = client.post(
        "/api/assets/origin-copy", json={**panel, "chart_revision": reopened["chart_revision"]}
    )
    assert copied.status_code == 201, copied.get_json()
    # An edited panel is a new drawing, so it takes the current look.
    panel["patches"].append(dict(gid="axes_0", prop="facecolor", value="#FAFAFA"))
    assert "crispEdges" in _view(client, panel)["svg"]


@pytest.mark.parametrize(
    "former_looks",
    [["box_ink"], ["volume_seams", "box_ink"]],
    ids=["box-ink", "volume-seams"],
)
def test_a_volume_panel_saved_before_the_newer_ink_opens_edits_and_saves(
    project, monkeypatch, former_looks
):
    client, _ = project
    raw = (Path(__file__).parent / "fixtures/origin/originlab/3Dgradbars.opju").read_bytes()
    producer = app._chart_scaffold_via_worker
    with monkeypatch.context() as former:
        former.setattr(
            app,
            "_chart_scaffold_via_worker",
            lambda *args, **kwargs: producer(*args, **{**kwargs, "former_looks": former_looks}),
        )
        panel = _open(client, raw, "former", "Graph3")
        before = _view(client, panel)
    reopened = _view(client, panel)
    assert reopened["svg"] == before["svg"]
    copied = client.post(
        "/api/assets/origin-copy", json={**panel, "chart_revision": reopened["chart_revision"]}
    )
    assert copied.status_code == 201, copied.get_json()
    # 改过图就按新画法重画
    panel["patches"].append(dict(gid="axes_0", prop="facecolor", value="#FAFAFA"))
    assert _view(client, panel)["svg"] != before["svg"]


def test_polar_heatmap_sectors_are_sealed_with_their_own_colour(project):
    client, _ = project
    raw = (Path(__file__).parent / "fixtures/origin/originlab/PolarHeatmap.opju").read_bytes()
    svg = _view(client, _open(client, raw, "sectors", "Graph1"))["svg"]
    group = svg[svg.index('<g id="axes_0.fill_0"') :]
    first = group[group.index("<path") : group.index("/>", group.index("<path"))]
    fill = re.search(r"fill: (#[0-9a-f]{6})", first).group(1)
    assert f"stroke: {fill}" in first and "stroke-width: 0.25" in first


@pytest.mark.parametrize("hard_edges", [False, True])
def test_the_hairline_follows_the_opacity_and_the_pen_in_force(hard_edges):
    figure = Figure()
    ax = figure.add_axes((0, 0, 1, 1))
    tiles = ax.fill_between([0, 1], [1, 1], 0, color="#336699", linewidth=0)
    chartcells.seal_on_draw(tiles, 0.25, look="strip_seams", hard_edges=hard_edges)

    def painted():
        out = io.BytesIO()
        figure.savefig(out, format="svg")
        svg = out.getvalue().decode()
        return svg[svg.index('id="FillBetweenPolyCollection') :].split("</g>")[0]

    assert "stroke-width: 0.25" in painted()
    # 只在落笔时补：属性面板与存回读到的仍是原来的线宽。
    assert list(tiles.get_linewidth()) == [0]
    tiles.set_alpha(0.5)
    assert "stroke" not in painted()
    tiles.set_alpha(1)
    assert "stroke-width: 0.25" in painted()
    tiles.set_linewidth(2)
    tiles.set_edgecolor("red")
    assert "stroke: #ff0000" in painted() and "stroke-width: 2" in painted()


@pytest.mark.parametrize(("linewidth", "stroked"), [(2, True), (0.12, False)])
def test_translucent_tiles_keep_only_a_pen_wider_than_the_hairline(linewidth, stroked):
    figure = Figure()
    ax = figure.add_axes((0, 0, 1, 1))
    tiles = ax.fill_between([0, 1], [1, 1], 0, color="#336699", linewidth=linewidth, alpha=0.5)
    chartcells.seal_on_draw(tiles, 0.25, look="strip_seams", hard_edges=True)
    out = io.BytesIO()
    figure.savefig(out, format="svg")
    svg = out.getvalue().decode()
    group = svg[svg.index('id="FillBetweenPolyCollection') :].split("</g>")[0]
    assert ("stroke: #336699" in group) == stroked
    assert ("stroke-width: 2" in group) == stroked
    assert list(tiles.get_linewidth()) == [linewidth]


@pytest.mark.parametrize(
    ("name", "page", "target", "linewidth"),
    [
        ("originlab/waterfallcolorfill", "Graph1", r"axes_0\.fill_\d+", 0.12),
        ("originlab/PolarHeatmap", "Graph1", r"axes_0\.fill_0", 0),
        ("origin104/default-matrix", "Heatmap", r"axes_0\.(fill|image|heatmap)_0", None),
    ],
    ids=["strips", "sectors", "colour-scale"],
)
def test_editing_opacity_reseals_and_saving_adds_nothing(project, name, page, target, linewidth):
    client, _ = project
    raw = (Path(__file__).parent / f"fixtures/origin/{name}.opju").read_bytes()
    panel = _open(client, raw, "edited", page)
    view = _view(client, panel)
    fields = {
        element["gid"]: {f["prop"]: f.get("value") for f in element["editable"]}
        for element in view["manifest"]["elements"]
        if re.fullmatch(target, element["gid"])
    }
    assert fields
    if linewidth is not None:
        assert all(f["linewidth"] == linewidth for f in fields.values())

    def seals(alpha):
        patches = panel["patches"] + [
            {"gid": gid, "prop": "alpha", "value": alpha} for gid in fields
        ]
        svg = _render(client, panel["chart"], patches, file=panel["id"])["svg"]
        # 格子、色带、扇区与色条的补缝线都是 0.25pt 的同色描边。
        return len(re.findall(r"stroke: (#\w+); stroke-width: 0\.25\b", svg))

    opaque = seals(1.0)
    assert opaque > seals(0.5)
    assert seals(1.0) == opaque
    response = client.post(
        "/api/assets/origin-copy", json={**panel, "chart_revision": view["chart_revision"]}
    )
    assert response.status_code == 201, response.get_json()
    saved = response.get_json()
    assert saved["preview"] == "unchanged" and not saved["widened_columns"]
    assert set(saved) == {"export_dir", "file", "preview", "sibling_previews", "widened_columns"}


@pytest.mark.parametrize("orientation", ["vertical", "horizontal"])
@pytest.mark.parametrize("cap", [True, False])
def test_the_ends_of_a_colour_scale_meet_its_blocks(orientation, cap):
    figure = Figure()
    ax = figure.add_axes((0, 0, 0.5, 1))
    image = ax.imshow([[1.0, 2.0]])
    box = (0.7, 0.1, 0.1, 0.8) if orientation == "vertical" else (0.55, 0.45, 0.4, 0.1)
    cbar = figure.colorbar(
        image,
        cax=figure.add_axes(box),
        orientation=orientation,
        extend="both",
        extendrect=not cap,
    )
    cbar.n_rasterize = 1000
    cbar.solids.set_rasterized(False)
    chartcells.seal_scale(cbar, 1)
    out = io.BytesIO()
    figure.savefig(out, format="svg")
    svg = out.getvalue().decode()
    for index in range(2):
        group = svg[svg.index(f'id="tavotto.colorbar.end_1_{index}"') :].split("</g>")[0]
        assert "stroke-width: 0.25" in group
    # 裁剪框的抗锯齿会在首末色段外缘透出白底。
    blocks = svg[svg.index('id="QuadMesh') :].split("</g>")[0]
    assert "clip-path" not in blocks
    # 落笔之后属性照旧。
    assert cbar.solids.get_clip_on()
    assert all(patch.get_linewidth() == 0 for patch in cbar._extend_patches)


def test_the_ends_of_an_imported_colour_scale_are_sealed(project):
    client, _ = project
    raw = (Path(__file__).parent / "fixtures/origin/originlab/TriContourNoLine.opju").read_bytes()
    svg = _view(client, _open(client, raw, "ends", "Graph1"))["svg"]
    ends = re.findall(r'<g id="tavotto\.colorbar\.end_1_\d"[^>]*>', svg)
    assert len(ends) == 2 and all('shape-rendering="crispEdges"' in g for g in ends)
