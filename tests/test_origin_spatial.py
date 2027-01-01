"""Test worksheet-linked 3D curves against independent Origin Viewer graphics calls."""

import copy
import json
import re
import struct
import xml.etree.ElementTree as ET
from pathlib import Path

import numpy as np
import pytest

from support.origin_http import post_origin_copy
from support.originspheres import base_layer
from tavotto.engine import (
    chartmodel,
    chartprofile,
    opju,
    originchart,
    origincolumns,
    originspatial,
    originspatialtitles,
    originworksheet,
    originwrite,
    svgchart,
)
from test_chart_native_api import _render, project as _native_project

FIXTURES = Path(__file__).parent / "fixtures" / "origin" / "originlab"
ENGINE = dict(tavotto="test", matplotlib="test", numpy="test")

project = _native_project


@pytest.mark.parametrize("mode", ["original", "edited", "rotated", "pole"])
def test_orthographic_curves_and_error_endpoints_match_viewer(mode):
    raw = (FIXTURES / "glStackedLineSymb.opju").read_bytes()
    source, chart, edits, _ = originchart.import_page(raw, ENGINE)
    if mode == "edited":
        _, _, records = opju.read_graphs(raw)
        changes = dict(
            originworksheet._rewrite_column(raw, records[key], {5: value})
            for key, value in (("Book1_B", 412), ("Book1_C", 150))
        )
        frame, _ = opju.worksheet_label_packet(raw, records["Book1_B"].labels)
        changes[frame] = raw[slice(*frame)].replace(b"100", b"250")
        source, chart, edits, _ = originchart.import_page(
            originwrite._assemble(raw, changes), ENGINE
        )
    views = {"rotated": (75, 55, 140), "pole": (90, -37, -30)}
    if mode in views:
        edits = [
            *edits,
            *(
                dict(gid="axes_0", prop=key, value=value)
                for key, value in zip(("elev", "azim", "roll"), views[mode], strict=True)
            ),
        ]
    reference = json.loads((FIXTURES / "gl-stacked-viewer.json").read_text())[mode]
    _assert_viewer_geometry(source, chart, edits, reference)


@pytest.mark.parametrize(
    ("mode", "angle"),
    [("normal", 15), ("wide", 30), ("zero", 0), ("rotation", 15), ("no-shear", 15)],
)
def test_perspective_curves_and_error_endpoints_match_viewer(mode, angle):
    def perspective(camera):
        camera[83] = 5
        if mode == "no-shear":
            camera[84] = 0
        struct.pack_into("<d", camera, 89, angle)

    source, chart, edits, _ = originchart.import_page(_with_camera_object(perspective), ENGINE)
    if mode == "rotation":
        edits = [
            *edits,
            dict(gid="axes_0", prop="azim", value=65),
            dict(gid="axes_0", prop="elev", value=42),
        ]
    reference = json.loads((FIXTURES / "gl-perspective-viewer.json").read_text())[mode]
    _assert_viewer_geometry(source, chart, edits, reference)


def _assert_viewer_geometry(source, chart, edits, reference):

    model = chart["model"]
    assert len(model["series"]) == 12
    assert len(model["dataset"]["columns"]) == 18
    assert [
        (chartmodel.legend_caption(entry, model["column_metadata"]), entry["series"])
        for entry in chart["binding"]["legend"][0]["entries"]
    ] == [("DSR", "plot1"), ("SRC", "plot2")]
    view = list(map(float, ET.fromstring(source).get("viewBox").split()))
    result = svgchart.scaffold_fragment(
        model,
        dict(view_box=view, w_pt=view[2], h_pt=view[3]),
        patches=edits,
        legend=chart["binding"]["legend"],
        render_profile=chartprofile.NATIVE_PROFILE,
    )
    root = ET.fromstring(result["fragment"])

    def vertices(path):
        return np.array(
            [
                float(v)
                for v in re.findall(
                    r"[-+]?(?:\d+(?:\.\d*)?|\.\d+)(?:e[+-]?\d+)?", path.get("d"), re.I
                )
            ]
        ).reshape(-1, 2)

    for i, ref in enumerate(reference):
        line = root.find(f".//*[@id='axes_0.lines_{2 * i + 1}']/{{*}}path")
        errors = root.find(f".//*[@id='axes_0.errorbar_{i}.members_1']")
        assert line is not None and errors is not None
        for path in [line, *errors]:
            assert f"stroke: {ref['color']}" in path.get("style")
        # The Windows Viewer tiles a device-pixel viewport. Bound the difference
        # in physical page points across every worksheet row, including both ends.
        np.testing.assert_allclose(vertices(line), ref["vertices"], atol=0.75, rtol=0)
        np.testing.assert_allclose([vertices(p) for p in errors], ref["errors"], atol=0.75, rtol=0)


@pytest.mark.parametrize(("selector", "source"), [(2, "label"), (4, "unit"), (6, "comment")])
def test_waterfall_uses_selected_worksheet_header_even_if_other_rows_are_numeric(selector, source):
    raw = (FIXTURES / "waterfallcolorfill.opju").read_bytes()
    graphs, ids, records = opju.read_graphs(raw)
    _, _, [start], end = graphs[0]
    curves, _ = origincolumns.read_curves(raw, opju.plot_headers(raw, start, end), ids, records)
    changes = {}
    for _, _, y, *_ in curves:
        frame, _ = opju.worksheet_label_packet(raw, records[y].labels)
        _, value, _, _ = opju.worksheet_labels(raw, records[y].labels)
        body = originwrite._literal_runs(
            f"{value}\r\n{int(value) + 1}\r\n{int(value) - 1}\0".encode()
        )
        changes[frame] = opju.encode_varint(len(body)) + body + b"\n"
    layer = opju.record_end(raw, start)
    signature = bytes.fromhex("9e02019c0201")
    at = raw.index(signature, layer, next(opju.plot_headers(raw, start, end))[1]) + len(signature)
    assert raw[at] == 2
    changes[at, at + 1] = bytes([selector])
    _, chart, _, _ = originchart.import_page(originwrite._assemble(raw, changes), ENGINE)
    model = chart["model"]
    assert model["axes"][0]["depth_projection"]["source"] == source
    assert (
        model["column_metadata"]["Book1_C"][source]
        == {"label": "602", "unit": "603", "comment": "601"}[source]
    )


def _with_camera_object(edit, fixture="glStackedLineSymb"):
    raw = (FIXTURES / (fixture + ".opju")).read_bytes()
    [(_, _, [start], stop)], _, _ = opju.read_graphs(raw)
    plot = next(opju.plot_headers(raw, start, stop))[1]
    [end] = [
        end
        for h, _, end in opju.framed_prefixes(raw, opju.record_end(raw, start), plot, 85)
        if bytes(h[70:]).split(b"\0", 1)[0] == b"__O3DGL"
    ]
    length, pos = opju.varint(raw, end + 2)
    at = pos + length
    size, pos = opju.varint(raw, at + 1)
    packed, pos = opju.varint(raw, pos)
    data = bytearray(opju.lz4_object(raw, at, plot, limit=2 << 20))
    assert len(data) == size
    edit(data)
    size = len(data)
    literal = opju.lz4_literal_prefix(size) + data
    block = b"\x81" + opju.encode_varint(size) + opju.encode_varint(len(literal)) + literal
    return originwrite._assemble(raw, {(at, pos + packed): block})


def test_unknown_spatial_projection_is_reported_before_building_the_model():
    raw = _with_camera_object(lambda data: data.__setitem__(83, 255))
    with pytest.raises(opju.OriginFormatError, match="Unsupported Origin 3D projection"):
        originchart.import_page(raw, ENGINE)


@pytest.mark.parametrize(
    ("name", "mode", "bounds"),
    [
        ("orthographic", 6, [(0, 1)] * 3),
        ("custom", 7, [(0.2, 0.72), (0.3, 0.91), (0.1, 0.8)]),
        ("outside-centres", 7, [(0, 1), (0, 1), (0.508, 0.985)]),
    ],
)
def test_volume_cuts_curves_errors_and_partial_symbols_against_viewer(name, mode, bounds):
    def volume(obj):
        obj[83] = mode
        struct.pack_into("<d", obj, 89, 15)
        for pos, pair in zip((460, 476, 153), bounds, strict=True):
            struct.pack_into("<2d", obj, pos, *pair)

    raw = _with_camera_object(volume)
    if mode == 7:
        _, _, records = opju.read_graphs(raw)
        raw = originwrite._assemble(
            raw, dict([originworksheet._rewrite_column(raw, records["Book1_B"], {5: 2200})])
        )
    source, chart, edits, _ = originchart.import_page(raw, ENGINE)
    model = chart["model"]
    camera = model["axes"][0]["depth_projection"]["camera"]
    assert camera["clip_volume"] == [list(pair) for pair in bounds]
    assert len(model["series"]) == 12 and len(model["dataset"]["columns"]) == 18
    view = list(map(float, ET.fromstring(source).get("viewBox").split()))
    result = svgchart.scaffold_fragment(
        model,
        dict(view_box=view, w_pt=view[2], h_pt=view[3]),
        patches=edits,
        legend=chart["binding"]["legend"],
        render_profile=chartprofile.NATIVE_PROFILE,
    )
    root = ET.fromstring(result["fragment"])
    ref = json.loads((FIXTURES / "gl-volume-viewer.json").read_text())[name]

    def segments(path):
        points = []
        last = None
        for op, x, y in re.findall(
            r"([ML])\s*([-+.0-9eE]+)\s+([-+.0-9eE]+)", path.get("d", "") if path is not None else ""
        ):
            pos = (float(x), float(y))
            if op == "L":
                assert last is not None
                points.append([last, pos])
            last = pos
        return points

    base_layer(root)
    for i in range(6):
        owner = root.find(f".//*[@id='axes_0.lines_{2 * i + 1}']")
        errors = root.find(f".//*[@id='axes_0.errorbar_{i}.members_1']")
        np.testing.assert_allclose(
            segments(owner.find("{*}path")), ref["segments"][i], rtol=0, atol=0.75
        )
        for path, expected in zip(errors, ref["errors"][i], strict=True):
            np.testing.assert_allclose(
                segments(path), [expected] if expected else [], rtol=0, atol=0.75
            )
        observed = []
        for glyphs in (g for g in owner.iter() if g.get("id", "").endswith("_glyphs")):
            for node in glyphs:
                if clip := node.get("clip-path"):
                    outline = owner.find(f".//*[@id='{clip[5:-1]}']/{{*}}path")
                    pts = np.array(
                        re.findall(r"[ML]([-+.0-9eE]+) ([-+.0-9eE]+)", outline.get("d")), float
                    )
                    observed.append([*pts.min(axis=0), *pts.max(axis=0)])
                else:
                    matrix = np.fromstring(node.get("transform")[7:-1], sep=" ")
                    center = matrix[4:]
                    radii = 6 * np.linalg.norm(matrix[:4].reshape(2, 2), axis=0)
                    observed.append([*(center - radii), *(center + radii)])
        expected = [box for box in ref["sphere_bounds"][10 * i : 10 * i + 10] if box]
        # SVG painting follows eye depth. Match in page order within each
        # individual worksheet curve, including the slivers with off-volume centres.
        np.testing.assert_allclose(sorted(observed), sorted(expected), rtol=0, atol=0.75)


def test_invalid_native_volume_bounds_fail_before_drawing():
    def invalid(b):
        b[83] = 6
        struct.pack_into("<2d", b, 476, 0.75, 0.25)

    with pytest.raises(opju.OriginFormatError, match="clipping volume"):
        originchart.import_page(_with_camera_object(invalid), ENGINE)


def test_layer_depth_source_after_counted_axis_dialog_settings():
    raw = (FIXTURES / "glStackedLineSymb.opju").read_bytes()
    [(_, _, [layer], end)], _, _ = opju.read_graphs(raw)
    start = opju.record_end(raw, layer)
    size, pos = opju.varint(raw, start + 3)
    system = raw.index(b"\x0bSYSTEM", pos, pos + size)
    axis = raw.index(b"\x1dAxesDlgSettings", system, pos + size)
    n, at = opju.varint(raw, axis + len(b"\x1dAxesDlgSettings\x04\x01"))
    after = at + n + 1
    assert raw[after - 1] == 0
    reordered = raw[: pos + 1] + raw[axis:after] + raw[pos + 1 : axis] + raw[after:]
    assert originchart.import_page(reordered, ENGINE) == originchart.import_page(raw, ENGINE)
    damaged = bytearray(reordered)
    damaged[pos + 1 + after - axis - 1] = 1
    with pytest.raises(opju.OriginFormatError, match="layer object settings"):
        opju.depth_settings(damaged, start, end)


def _remove_reference_planes(camera):
    end = 13 + struct.unpack_from("<I", camera, 9)[0]
    assert end == 600 + struct.unpack_from("<I", camera, 596)[0]
    del camera[600:end]
    struct.pack_into("<I", camera, 9, 587)
    struct.pack_into("<I", camera, 596, 0)


def test_empty_native_reference_plane_section_retains_camera_and_worksheet_bindings():
    original = (FIXTURES / "glStackedLineSymb.opju").read_bytes()
    raw = _with_camera_object(_remove_reference_planes)
    old = originchart.import_page(original, ENGINE)
    new = originchart.import_page(raw, ENGINE)
    old_camera = old[1]["model"]["axes"][0]["depth_projection"]["camera"]
    assert len(old_camera["planes"]) == 3
    old_camera["planes"] = []
    # 侧墙边框与剖面共用一支笔，没有剖面时不画
    assert old_camera.pop("side_wall") is True
    grid = old[1]["model"]["axes"][0].pop("spatial_major_grid")
    assert grid["projection"]["faces"] == ["sections"] and not grid["projection"]["depth"]
    assert new == old


def test_zero_plane_length_cannot_hide_an_existing_native_table():
    raw = _with_camera_object(lambda data: struct.pack_into("<I", data, 596, 0))
    with pytest.raises(opju.OriginFormatError, match="plane table"):
        originchart.import_page(raw, ENGINE)


def test_curve_and_error_columns_share_one_worksheet_allocation_budget(monkeypatch):
    raw = (FIXTURES / "glStackedLineSymb.opju").read_bytes()
    _, _, records = opju.read_graphs(raw)
    # Each column plots only ten observations. Origin allocates more rows on disk.
    allocation = sum(record.rows for record in records.values())
    monkeypatch.setattr(opju, "MAX_JSON_NODES", allocation - 1)
    with pytest.raises(opju.OriginFormatError, match="cell budget exceeded"):
        originchart.import_page(raw, ENGINE)
    monkeypatch.setattr(opju, "MAX_JSON_NODES", allocation)
    _, chart, _, _ = originchart.import_page(raw, ENGINE)
    assert len(chart["model"]["dataset"]["columns"]) == len(records)


def test_worksheet_camera_orientation_matches_native_reference_up_at_both_poles():
    from matplotlib.figure import Figure

    from tavotto.engine import chartspatial, originspatial

    controls = json.loads((FIXTURES / "gl-camera-viewer.json").read_text(encoding="utf-8"))
    ax = Figure().add_axes([0, 0, 1, 1], axes_class=chartspatial.SpatialAxes)
    mpl = Figure().add_subplot(projection="3d")
    obj = bytearray(121)
    for control in controls:
        angles = control["native_angles"]
        view = originspatial._view(*angles)
        ax.set_camera(dict(basis=np.eye(3), view=view))
        np.testing.assert_allclose(ax.spatial_basis.T, control["rotation"], atol=5e-7, rtol=0)
        if abs(view["elev"]) < 90:
            mpl.view_init(**view)
            mpl.get_proj()
            np.testing.assert_allclose(
                [mpl._view_u, mpl._view_v, mpl._view_w], control["rotation"], atol=5e-7, rtol=0
            )
        struct.pack_into("<3d", obj, 97, *angles)
        for edits in ({"elev": -90}, {"azim": -135}, {"roll": 32}, {"elev": 67}, {"elev": 90}):
            view.update(edits)
            originspatial.write_view(obj, edits)
            reopened = originspatial._view(*struct.unpack_from("<3d", obj, 97))
            assert reopened == pytest.approx(view, abs=1e-12, rel=0)


@pytest.mark.parametrize(("elev", "azim", "roll"), [(83, 91, 180), (-83, -89, -180)])
def test_native_camera_preserves_the_selected_roll_endpoint(elev, azim, roll):

    view = dict(elev=elev, azim=azim, roll=roll)
    obj = bytearray(121)
    originspatial.write_view(obj, view)
    assert originspatial._view(*struct.unpack_from("<3d", obj, 97)) == view


def test_returning_to_the_source_view_restores_the_native_camera_record():

    raw = (FIXTURES / "glStackedLineSymb.opju").read_bytes()
    fields = {}
    _, chart, _, _ = originchart.import_page(raw, ENGINE, fields=fields)
    view = chart["model"]["axes"][0]["depth_projection"]["camera"]["view"]
    (start, end), _, _ = fields["axes:axis", "roll"]
    original = opju.lz4_object(raw, start, end, limit=originspatial.CAMERA_LIMIT)
    obj = bytearray(original)
    originspatial.write_view(obj, dict(elev=90, azim=-37, roll=-30))
    assert obj != original
    originspatial.write_view(obj, view)
    assert obj == original


def test_perspective_plane_clips_crossings_before_dividing_and_preserves_subpaths():
    from matplotlib.path import Path as MplPath

    from tavotto.engine import chartperspective

    # Homogeneous X = 1; clip distances 1 and 2 therefore map to 1 and 1/2.
    points = np.array([[1, 0, -1], [1, 0, 3], [1, 5, 4], [1, 5, 1.5]])
    path = chartperspective.projected_path(points, [1, 2, 1, 2], [1, 2])
    assert list(path.codes) == [MplPath.MOVETO, MplPath.LINETO, MplPath.MOVETO, MplPath.LINETO]
    np.testing.assert_allclose(path.vertices, [[1, 0], [0.5, 0], [0.5, 2.5], [2 / 3, 10 / 3]])
    ring = np.array([[-1, -1, 0], [1, -1, 2], [1, 1, 2], [-1, 1, 0], [-1, -1, 0]])
    polygon = chartperspective.projected_path(ring, [1, 2, 2, 2, MplPath.CLOSEPOLY], [1, 3])
    assert list(polygon.codes) == [1, 2, 2, 2, MplPath.CLOSEPOLY]
    np.testing.assert_allclose(
        polygon.vertices, [[0, -1], [0.5, -0.5], [0.5, 0.5], [0, 1], [0, -1]]
    )


def test_perspective_plane_hit_coordinates_invert_after_rotation_and_resize():
    from matplotlib.figure import Figure

    from tavotto.engine import chartspatial

    ax = Figure().add_axes([0.1, 0.1, 0.8, 0.8], axes_class=chartspatial.SpatialAxes)
    cam = dict(
        basis=np.eye(3),
        view=dict(elev=50, azim=20, roll=10),
        perspective=dict(distance=2.0, clip=[0.1, 100.0]),
        extent=[1.2, 0.8],
        anchor=[0.4, 0.6],
    )
    ax.set_camera(cam)
    plane = chartspatial._plane(ax, cam, 0.25)
    xy = [[0.12, 0.35], [0.8, 0.9]]
    before = plane.transform(xy)
    ax.view_init(65, 40, 20)
    ax.figure.set_size_inches(4, 3)
    after = plane.transform(xy)
    assert not np.allclose(before, after)
    np.testing.assert_allclose(plane.inverted().transform(after), xy)


def test_perspective_sorts_parallel_planes_from_a_finite_eye():
    from matplotlib.figure import Figure

    from tavotto.engine import chartspatial

    ax = Figure().add_axes([0, 0, 1, 1], axes_class=chartspatial.SpatialAxes)
    camera = dict(
        basis=[[1, 0, 0], [0, 1, 0], [0, 0, 4]], perspective=dict(distance=1, clip=[0.1, 100])
    )
    ax.set_camera(camera)

    # The eye is on the plane at level .75. Either neighbouring plane is
    # closer than a plane on the same side twice as far away.
    def order(level):
        return chartspatial._plane(ax, camera, level).draw_order()

    assert order(0.5) < order(0.625) < order(0.75)
    assert order(1) < order(0.875) < order(0.75)


@pytest.mark.parametrize("name", ["3DXRD", "3DXRDBW"])
def test_xrd_parameter_planes_and_paints_match_viewer(name):
    source, chart, edits, _ = originchart.import_page(
        (FIXTURES / (name + ".opju")).read_bytes(), ENGINE
    )
    model = chart["model"]
    samples = json.loads((FIXTURES / "xrd-viewer.json").read_text())[name]
    assert len(model["series"]) == 2 * len(samples)
    view = list(map(float, ET.fromstring(source).get("viewBox").split()))
    result = svgchart.scaffold_fragment(
        model,
        dict(view_box=view, w_pt=view[2], h_pt=view[3]),
        patches=edits,
        render_profile=chartprofile.NATIVE_PROFILE,
    )
    root = ET.fromstring(result["fragment"])
    for index, sample in enumerate(samples):
        band, line = model["series"][2 * index : 2 * index + 2]
        assert band["kind"] == "band" and band["to_axis_floor"]
        assert line["kind"] == "line" and (line["x"], line["y"]) == (band["x"], band["y"])
        assert model["column_metadata"][line["y"]]["parameter"] == str(index + 1)
        path = root.find(f".//*[@id='axes_0.lines_{index}']/{{*}}path")
        assert sample["ink"] in path.get("style")
        vertices = np.array(
            [
                float(x)
                for x in re.findall(
                    r"[-+]?(?:\d+(?:\.\d*)?|\.\d+)(?:e[-+]?\d+)?", path.get("d"), re.I
                )
            ]
        ).reshape(-1, 2)
        assert len(vertices) == 449
        assert np.max(np.linalg.norm(vertices[[0, 71, 263, 448]] - sample["points"], axis=1)) < 1.0


def test_floor_band_names_follow_the_projected_edge_and_disappear_outside_the_volume():
    raw = (FIXTURES / "3DXRD.opju").read_bytes()
    source, chart, patches, _ = originchart.import_page(raw, ENGINE)
    model = chart["model"]
    group = model["axes"][0]["band_end_labels"]
    # Automatic ink: the project stores no label colour, so each name takes its curve's.
    assert group["color"] == "auto" and group["white_out"] and not group["bold"]
    assert group["items"] == [
        dict(series_end=f"band{i}", text=chr(65 + i), visible=True, ink_series=f"plot{i}")
        for i in range(1, 21)
    ]
    view = list(map(float, ET.fromstring(source).get("viewBox").split()))

    def display(**edits):
        from tavotto.engine import chartmodel

        model["data_digest"] = chartmodel.digest_of(model["dataset"])
        result = svgchart.scaffold_fragment(
            model,
            dict(view_box=view, w_pt=view[2], h_pt=view[3]),
            patches=patches + [dict(gid="axes_0", prop=k, value=v) for k, v in edits.items()],
            render_profile=chartprofile.NATIVE_PROFILE,
        )
        root = ET.fromstring(result["fragment"])
        return {t.text: t for t in root.findall(".//{*}text")}, {
            e["gid"]: e for e in result["manifest"]["elements"]
        }

    def position(ex, ey):
        texts, elements = display()
        assert "axes_0.texts_2" in elements
        assert texts["B"].get("x") and texts["U"].get("x")
        assert float(texts["B"].get("x")) == pytest.approx(ex, abs=1.6)
        assert float(texts["B"].get("y")) == pytest.approx(ey, abs=1.6)
        assert float(texts["U"].get("x")) == pytest.approx(697, abs=1.5)

    # Origin Viewer Copy Page using numeric depth controls. These are the
    # left and lower edges of glyph B. 108 lies above the upper Y limit,
    # while the middle of its last filled edge is still inside the volume.
    position(572.62, 451.56)
    # The local offset rotates with the camera, even though text remains
    # upright. Compare hit boxes with independent Viewer ink centres.
    for angles, first, last in (
        ((44, 60, 88), (370.26, 507.20), (610.45, 531.55)),
        ((90, 80, 90), (235.20, 434.60), (379.70, 557.00)),
        ((140, 35, 8), (407.60, 94.75), (271.65, 208.45)),
    ):
        texts, elements = display(**dict(zip(("azim", "elev", "roll"), angles, strict=True)))
        for i, centre in ((2, first), (21, last)):
            x, y, w, h = elements[f"axes_0.texts_{i}"]["bbox"]
            assert ((x + w / 2) * view[2], (y + h / 2) * view[3]) == pytest.approx(centre, abs=1)
    model["dataset"]["columns"]["Book1_B"][-1] = 36
    position(574.41, 414.47)
    model["dataset"]["columns"]["Book1_B"][-1] = 108
    position(577.54, 336.72)
    texts, elements = display(xlim=[20, 60])
    assert "B" not in texts and "U" not in texts
    assert "axes_0.texts_2" not in elements
    assert (
        "band_end_labels"
        not in originchart.import_page((FIXTURES / "3DXRDBW.opju").read_bytes(), ENGINE)[1][
            "model"
        ]["axes"][0]
    )


def test_xrd_depth_update_preserves_native_formula_mode_and_unedited_parameters():
    from tavotto.engine import chartmodel, originstrings

    raw = (FIXTURES / "3DXRDBW.opju").read_bytes()
    layout = {}
    _, chart, _, _ = originchart.import_page(raw, ENGINE, fields={}, layout=layout)
    model = chart["model"]
    metadata = chartmodel.edited_depth_headers(model, {"Book1_B": {"parameter": "2.75"}})
    cells = originworksheet.depth_header_cells(model, metadata, layout)
    plan = originworksheet.plan(raw, model["dataset"], model["dataset"], layout, depth_cells=cells)
    saved = originwrite._assemble(raw, plan.packets)
    _, reopened, _, _ = originchart.import_page(saved, ENGINE)
    assert reopened["model"]["column_metadata"] == metadata
    _, _, records = opju.read_graphs(saved)
    for name, expected in (("Book1_B", b"=2.75"), ("Book1_C", b"=j-1")):
        cell = originstrings.depth_parameter(saved, records[name])
        assert cell.formula
        _, pos = opju.varint(saved, cell.frame[0])
        size, pos = opju.varint(saved, pos + cell.span[0])
        assert saved[pos : pos + size] == expected
    # The native reference metadata marks this as a formula even after the
    # user changes the depth. Unrecognised expressions must never run.
    assert raw.count(b"=j-1") >= 6
    with pytest.raises(opju.OriginFormatError, match="depth formula"):
        originchart.import_page(raw.replace(b"=j-1", b"=j*i", 1), ENGINE)


@pytest.mark.parametrize(("paint", "alpha", "bands"), [(0, 0, 0), (0, 128, 0), (2, 128, 6)])
def test_xrd_group_brush_controls_sheets_and_their_outlines(paint, alpha, bands):
    raw = (FIXTURES / "3DXRDBW.opju").read_bytes()
    [(_, _, [layer], stop)], _, _ = opju.read_graphs(raw)
    _, start, end = next(opju.plot_headers(raw, layer, stop))
    record = bytearray(raw[start:end])
    originwrite._replace_sparse(record, 28, bytes([paint]), allow_resize=True)
    originwrite._replace_sparse(record, 286, bytes([alpha]), allow_resize=True)
    framed = b"\x80" + opju.encode_varint(len(record)) + record
    changed = originwrite._assemble(raw, {opju.record_frame(raw, start): framed})
    _, chart, _, _ = originchart.import_page(changed, ENGINE)
    series = chart["model"]["series"]
    assert sum(s["kind"] == "band" for s in series) == bands
    assert sum(s["kind"] == "line" for s in series) == 6
    assert all(s["style"].get("alpha", 1) == (255 - alpha) / 255 for s in series)


def test_xrd_column_formula_follows_physical_y_column_when_plots_are_reordered():
    raw = (FIXTURES / "3DXRD.opju").read_bytes()
    [(_, _, [layer], stop)], _, _ = opju.read_graphs(raw)
    plots = list(opju.plot_headers(raw, layer, stop))
    # Exchange the two DataPlots' Y references and keep both worksheet formulas.
    changes = {}
    for target, source in ((plots[0], plots[2]), (plots[2], plots[0])):
        _, start, end = target
        body = bytearray(raw[start:end])
        originwrite._replace_sparse(body, 4, source[0][4:6], allow_resize=True)
        changes[opju.record_frame(raw, start)] = b"\x80" + opju.encode_varint(len(body)) + body
    _, chart, _, _ = originchart.import_page(originwrite._assemble(raw, changes), ENGINE)
    model = chart["model"]
    assert [
        (s["y"], model["column_metadata"][s["y"]]["parameter"])
        for s in model["series"][:6]
        if s["kind"] == "line"
    ] == [("Book1_D", "3"), ("Book1_C", "2"), ("Book1_B", "1")]


def test_spatial_axis_titles_keep_their_native_edges_and_worksheet_owner():

    cases = (
        ("3DXRD", ["2θ (ᵒ)", "Intensity (a.u.)"], [0, 0]),
        ("3DXRDBW", ["2θ (ᵒ)", "Intensity (a.u.)", "Z"], [0, 0]),
        ("glStackedLineSymb", ["A", "100"], [1, 1]),
    )
    for name, expected, sides in cases:
        _, chart, _, _ = originchart.import_page((FIXTURES / (name + ".opju")).read_bytes(), ENGINE)
        titles = chart["model"]["axes"][0]["spatial_titles"]
        assert [t["text"] for t in titles] == expected
        assert titles[1]["sides"] == sides
        if name == "glStackedLineSymb":
            linked = titles[1]["worksheet_label"]
            assert linked == dict(
                column="Book1_B", fallback="B", include_unit=True, prefer_comment=True
            )
            assert chartmodel.caption_part(linked, chart["model"]["column_metadata"]) == "100"
            assert (
                chartmodel.caption_part(linked, {"Book1_B": {"label": "DSR", "unit": "kg"}})
                == "DSR (kg)"
            )


def test_spatial_title_theme_resizes_only_the_addressed_records():

    def change(scene):
        before, _ = originspatialtitles.records(scene)
        untouched = before["XB"].xml
        prefix, _, suffix = before["YL"].xml.partition(b"%(?Y)")
        value = "峰 & <peak> ]]> Δ"
        originspatialtitles.write(scene, {"YL": {"text": value}})
        after, _ = originspatialtitles.records(scene)
        assert after["YL"].values["text"] == value
        assert after["YL"].xml.startswith(prefix)
        assert after["YL"].xml.endswith(suffix)
        assert after["XB"].xml == untouched
        with pytest.raises(opju.OriginFormatError):
            originspatialtitles.write(scene, {"YL": {"text": "bad\x02character"}})
        originspatialtitles.write(
            scene, {"XB": {"visible": False}, "YL": {"rotation": 70, "color": "#FF0000"}}
        )
        assert originspatialtitles.records(scene)[0]["YL"].values["color"] == 1

    _, chart, patches, _ = originchart.import_page(_with_camera_object(change), ENGINE)
    x, y = chart["model"]["axes"][0]["spatial_titles"]
    assert x["visible"] is False
    assert (y["text"], y["rotation"]) == ("峰 & <peak> ]]> Δ", 70)
    assert dict(gid="axes_0.texts_1", prop="color", value="#FF0000") in patches


@pytest.mark.parametrize(
    ("name", "rotated", "centres"),
    [
        ("3DXRD", False, [(327.79, 486.42), (74.90, 336.27)]),
        ("3DXRD", True, [(410.96, 466.98), (161.43, 429.44)]),
        ("3DXRDBW", False, [(256.01, 511.89), (84.97, 259.85), (516.27, 504.51)]),
        ("3DXRDBW", True, [(130.58, 373.14), (108.44, 141.88), (379.44, 510.55)]),
        ("glStackedLineSymb", False, [(185.58, 441.51), (726.23, 229.02)]),
    ],
)
def test_projected_title_anchors_match_windows_viewer(name, rotated, centres):
    from matplotlib.figure import Figure

    from tavotto.engine import chartspatial

    page, chart, _, _ = originchart.import_page((FIXTURES / (name + ".opju")).read_bytes(), ENGINE)
    _, _, w, h = map(float, ET.fromstring(page).get("viewBox").split())
    cfg = chart["model"]["axes"][0]
    projection = cfg["depth_projection"]
    camera = projection["camera"]
    x, y, aw, ah = cfg["rect"]
    fig = Figure(figsize=(w / 72, h / 72), dpi=72)
    ax = fig.add_axes(
        [x / w, 1 - (y + ah) / h, aw / w, ah / h], axes_class=chartspatial.SpatialAxes
    )
    ax.depth_projection = projection
    ax.set_camera(camera)
    ax.set(xlim=cfg["xlim"], ylim=cfg["ylim"])
    titles = chartspatial.add_titles(ax, camera, cfg["spatial_titles"], {}, 1)
    if rotated:
        ax.view_init(elev=42, azim=65, roll=ax.roll)
    # Centres of isolated '+' glyphs in the Windows Viewer's Copy Page, in page points.
    for title, expected in zip(titles, centres, strict=True):
        px, py = title.get_transform().transform(title.get_position())
        assert np.linalg.norm(np.array([px, h - py]) - expected) < 2.0


def test_title_seen_end_on_preserves_its_native_offsets_without_discarding_a_drag():
    from matplotlib.figure import Figure

    from tavotto.engine import chartspatial

    camera = dict(basis=np.eye(3), extent=[1, 1], anchor=[0.5, 0.5])
    ax = Figure().add_axes([0, 0, 1, 1], axes_class=chartspatial.SpatialAxes)
    ax.set_camera(camera)
    spec = dict(
        axis="z",
        sides=[0, 0],
        text="Z",
        rotation=0,
        fontsize=12,
        visible=True,
        tick_gap=0,
        offset_em=[0.25, 0.5],
    )
    [title] = chartspatial.add_titles(ax, camera, [spec], {}, 1)
    transform = title.get_transform()
    anchor = transform.transform(title.get_position())
    assert transform.native_offsets() == pytest.approx(spec["offset_em"])
    target = anchor + [48, -12]
    title.set_position(transform.inverted().transform(target))
    np.testing.assert_allclose(transform.transform(title.get_position()), target)
    assert transform.native_offsets() is None


@pytest.mark.parametrize(
    ("modes", "expected"),
    [
        ((0, 0), [("xy", 1), ("xy", 2)]),
        ((24, 0), [("xz", 0), ("xy", 1)]),
        ((24, 24), [("xz", 0), ("xz", 0)]),
    ],
)
def test_group_projection_changes_the_native_index_origin(modes, expected):
    raw = (FIXTURES / "3DBar2Plane.opju").read_bytes()
    _, _, (start,), stop = opju.read_graphs(raw)[0][0]
    changes = {}
    for (_, at, end), mode in zip(opju.plot_headers(raw, start, stop), modes, strict=True):
        frame = opju.record_frame(raw, at)
        record = bytearray(raw[at:end])
        originwrite._replace_sparse(record, 425, bytes([mode]), allow_resize=True)
        changes[frame] = b"\x80" + opju.encode_varint(len(record)) + record
    raw = originwrite._assemble(raw, changes)
    # Selecting again also accounts for resized native plot packets.
    _, chart, _, _ = originchart.import_selected_page(
        raw, originchart._project_pages(raw)["Graph1"], ENGINE
    )
    assert [
        (p["bar_plane"]["axes"], p["bar_plane"]["position"]) for p in chart["model"]["series"]
    ] == expected


def test_spatial_columns_use_successive_worksheet_steps_and_reject_unconfirmed_row_ranges():
    from tavotto.engine import chartbars

    # In Viewer, a duplicate collapses both sets of bars. Shuffling nonadjacent
    # observations closer together does not change the minimum consecutive step.
    assert chartbars.minimum_row_step([1, 2, 2, 4]) == 0
    assert chartbars.minimum_row_step([1, 3.5, 2, 4, 3]) == 1
    raw = (FIXTURES / "3DBar2Plane.opju").read_bytes()
    _, _, (start,), stop = opju.read_graphs(raw)[0][0]
    changes = {}
    for _, at, end in opju.plot_headers(raw, start, stop):
        record = bytearray(raw[at:end])
        originwrite._replace_sparse(record, 7, struct.pack("<II", 9, 10), allow_resize=True)
        changes[opju.record_frame(raw, at)] = b"\x80" + opju.encode_varint(len(record)) + record
    raw = originwrite._assemble(raw, changes)
    with pytest.raises(opju.OriginFormatError, match="row selection"):
        originchart.import_selected_page(raw, originchart._project_pages(raw)["Graph1"], ENGINE)


@pytest.mark.parametrize(("name", "width"), [("GL3DFloatBar", 0.8), ("2ZsXYZBars", 0.4)])
def test_native_volume_file_io_in_standard_library_host(name, width):
    import subprocess
    import sys

    # The desktop host unpacks the project and prepares the native copy. Plotting
    # dependencies live in the render worker, which may use another interpreter.
    script = """
import sys
from pathlib import Path
sys.path.insert(0, sys.argv[1])
from tavotto.engine import originchart, originwrite
raw = Path(sys.argv[2]).read_bytes()
engine = dict(tavotto='test', numpy='test', matplotlib='test')
fields = {}
_, chart, baseline, _ = originchart.import_page(raw, engine, fields=fields)
patch = dict(gid='series:plot2', prop='bar_width', value=float(sys.argv[3]))
copy = originwrite.prepare(raw, fields, {}, baseline, [*baseline, patch],
                           columns=chart['model']['dataset']['columns'])
_, reopened, _, _ = originchart.import_page(copy, engine)
assert reopened['model']['series'][0]['bar_volume']['width_fraction'] == 0.8
assert {'numpy', 'matplotlib'}.isdisjoint(sys.modules)
"""
    subprocess.run(
        [
            sys.executable,
            "-I",
            "-S",
            "-c",
            script,
            str(Path(__file__).resolve().parents[1] / "src"),
            str(FIXTURES / (name + ".opju")),
            str(width),
        ],
        check=True,
    )


@pytest.mark.parametrize(
    "case",
    [
        "original",
        "rotated",
        "numeric",
        "floating",
        "axis_ticks_and_labels",
        "axis_ticks",
        "screen",
        "axis_titles",
        "axis_labels",
    ],
)
def test_printed_axis_plane_glyphs_match_viewer(case):
    name = "GL3DFloatBar" if case == "floating" else "2ZsXYZBars"
    raw = (FIXTURES / (name + ".opju")).read_bytes()
    if case == "numeric":

        def numeric_labels(scene):
            # The same worksheet coordinates, with the root's label formatter
            # switched from categorical to numeric in the Viewer comparison.
            pattern = bytes.fromhex("00000800000064")
            assert scene.count(pattern) == 1
            scene[scene.index(pattern) + 2] = 0

        raw = _with_camera_object(numeric_labels, name)
    presets = dict(axis_ticks_and_labels=0, axis_ticks=1, screen=3, axis_titles=4, axis_labels=5)
    if case in presets:

        def orientation(scene):
            assert struct.unpack("<III", scene[-12:]) == (1, 4, 2)
            struct.pack_into("<I", scene, len(scene) - 4, presets[case])

        raw = _with_camera_object(orientation, name)
    page, chart, patches, _ = originchart.import_page(raw, ENGINE)
    style = chart["model"]["axes"][0]["depth_projection"]["camera"]["spatial_ticks"]
    assert style == dict(
        length=8,
        minor=dict(length=4, inward=False, outward=True, depth_count=1),
        marks_in_plane=case not in ("screen", "axis_titles", "axis_labels"),
        labels_in_plane=case not in ("screen", "axis_ticks", "axis_titles"),
        inward=False,
        outward=True,
        labels="numeric" if case in ("floating", "numeric") else "worksheet",
    )
    if case == "rotated":
        patches.extend(
            dict(gid="axes_0", prop=key, value=value)
            for key, value in dict(elev=25, azim=-115, roll=20).items()
        )
    box = list(map(float, ET.fromstring(page).get("viewBox").split()))
    result = svgchart.scaffold_fragment(
        chart["model"],
        dict(view_box=box, w_pt=box[2], h_pt=box[3]),
        patches=patches,
        legend=chart["binding"]["legend"],
        render_profile=chartprofile.NATIVE_PROFILE,
    )
    root = ET.fromstring(result["fragment"])
    guides = root.find(".//*[@id='axes_0.artists_0']")
    labels = [g for g in guides if "-label-" in g.get("id", "")]
    # Native draw order for the floating template ends with Y, Z, X titles.
    titles = [1, 2, 0] if case == "floating" else [2, 3]
    labels.extend(root.find(f".//*[@id='axes_0.texts_{i}']") for i in titles)
    reference = json.loads((FIXTURES / "axis-plane-text-viewer.json").read_text())[case]
    for group, expected in zip(labels, reference, strict=True):
        glyphs = group.find(".//{*}path")
        coords = np.asarray(
            re.findall(r"[-+]?(?:\d+(?:\.\d*)?|\.\d+)(?:e[-+]?\d+)?", glyphs.get("d"), re.I), float
        ).reshape(-1, 2)
        actual = [*coords.min(axis=0), *coords.max(axis=0)]
        # Include the curve control points. Glyph metrics vary with the
        # available Arial-compatible face on macOS, Windows and Linux.
        np.testing.assert_allclose(actual, expected, rtol=0, atol=4.0)


def test_archived_xyz_copy_retains_its_label_layout():
    raw = (FIXTURES / "2ZsXYZBars.opju").read_bytes()
    _, chart, patches, _ = originchart.import_page(raw, ENGINE, native_spatial_ticks=False)
    assert "spatial_ticks" not in chart["model"]["axes"][0]["depth_projection"]["camera"]
    assert not any(p["prop"] == "fontfamily" and p["gid"] == "axes_0.texts_2" for p in patches)


@pytest.mark.parametrize(
    "case",
    ["cylinder", "pyramid", "partial_pyramid", "cone", "partial_cone", "negative", "coincident"],
)
def test_floating_column_surface_extents_match_viewer(case, monkeypatch):
    from tavotto.engine import chartmodel, chartvolumes

    raw = (FIXTURES / "GL3DFloatBar.opju").read_bytes()
    pages, _, records = opju.read_graphs(raw)
    _, _, (start,), stop = pages[0]
    _, begin, end = next(opju.plot_headers(raw, start, stop))
    packet = bytearray(raw[begin:end])
    reversed_rows = case in ("negative", "coincident")
    shape = "partial_cone" if reversed_rows else case
    originwrite._replace_sparse(
        packet, 434, bytes([chartmodel.VOLUME_SHAPES.index(shape)]), allow_resize=True
    )
    frame = opju.record_frame(raw, begin)
    changes = {frame: b"\x80" + opju.encode_varint(len(packet)) + packet}
    if reversed_rows:
        for key, edits in (("Book1_C", {0: 18, 2: 17}), ("Book1_D", {0: 14, 2: 17})):
            span, payload = originworksheet._rewrite_column(raw, records[key], edits)
            changes[span] = payload
    source, chart, overrides, _ = originchart.import_page(
        originwrite._assemble(raw, changes), ENGINE
    )
    assert chart["model"]["series"][0]["bar_volume"]["shape"] == shape
    observed = {}
    original_rings = chartvolumes.VolumeBar.rings

    def capture(bar):
        floor, roof, direction = original_rings(bar)

        def bounds(ring):
            return [len(np.unique(ring, axis=0)), *ring.min(0), *ring.max(0)]

        observed[bar.worksheet_interval()] = dict(floor=bounds(floor), roof=bounds(roof))
        return floor, roof, direction

    monkeypatch.setattr(chartvolumes.VolumeBar, "rings", capture)
    view = list(map(float, ET.fromstring(source).get("viewBox").split()))
    svgchart.scaffold_fragment(
        chart["model"],
        dict(view_box=view, w_pt=view[2], h_pt=view[3]),
        patches=overrides,
        legend=chart["binding"]["legend"],
        render_profile=chartprofile.NATIVE_PROFILE,
    )
    reference = json.loads((FIXTURES / "floating-column-shapes.json").read_text())["cases"][case]
    target = next(
        bounds
        for (_, _, bottom, top), bounds in observed.items()
        if (bottom, top)
        == ((17, 17) if case == "coincident" else (18, 14) if case == "negative" else (14, 18))
    )
    for cap in ("floor", "roof"):
        assert target[cap] == pytest.approx(reference[cap], abs=2e-6)


@pytest.mark.parametrize("case", ["Source", "Cells"])
def test_worksheet_cone_tips_follow_the_native_curve(case):
    from matplotlib.figure import Figure
    from matplotlib.path import Path as MplPath

    from tavotto.engine import chartconnections, chartmodel

    raw = (FIXTURES / "3DConLine.opju").read_bytes()
    if case == "Cells":
        _, _, records = opju.read_graphs(raw)
        frame, payload = originworksheet._rewrite_column(raw, records["Book34_B"], {7: 6.3})
        raw = originwrite._assemble(raw, {frame: payload})
    source, chart, edits, _ = originchart.import_page(raw, ENGINE)
    model = chart["model"]
    axes = model["axes"][0]
    columns = model["dataset"]["columns"]
    assert axes["row_tick_labels"] == {"x": "Book34_A"}
    assert [e["series"] for e in chart["binding"]["legend"][0]["entries"]] == [
        "plot1",
        "plot2",
        "plot3",
    ]
    # The top lines own no duplicate data and equal labels stay on distinct rows.
    columns["Book34_A"][5] = columns["Book34_A"][0]
    model["data_digest"] = chartmodel.digest_of(model["dataset"])
    reference = json.loads((FIXTURES / "connected-cones-viewer.json").read_text())[case]
    view = list(map(float, ET.fromstring(source).get("viewBox").split()))
    result = svgchart.scaffold_fragment(
        model,
        dict(view_box=view, w_pt=view[2], h_pt=view[3]),
        patches=edits,
        legend=chart["binding"]["legend"],
        render_profile=chartprofile.NATIVE_PROFILE,
    )
    points = result["facts"]["series_points"]
    probe = Figure(figsize=(10, 8), dpi=100).subplots()
    probe.set_ylim(axes["ylim"])
    for i, samples in enumerate(reference):
        bar, line = model["series"][2 * i : 2 * i + 2]
        assert bar["bar_plane"]["position"] == i + 1
        assert line["bar_anchor"] == {"series": bar["id"], "color": "face"}
        assert line["connection"] == "akima" and line["y"] == bar["y"]
        x, y = chartmodel.series_coordinates(line, columns, axes)
        assert x == list(range(1, 10))
        path = chartconnections.akima(probe).transform_path(MplPath(np.column_stack([x, y])))
        # Viewer data vertices were captured between the original samples.
        expected_x, expected_y = np.array(samples).T
        np.testing.assert_allclose(np.interp(expected_x, *path.vertices.T), expected_y, atol=0.002)
        for tip, knot in zip(points[bar["id"]], points[line["id"]], strict=True):
            assert knot == pytest.approx(tip, abs=1e-8)


def test_fixed_floor_axes_and_worksheet_headers_match_viewer():
    raw = (FIXTURES / "3DConLine.opju").read_bytes()
    page, chart, patches, _ = originchart.import_page(raw, ENGINE)
    axis = chart["model"]["axes"][0]
    floor = axis["depth_projection"]["camera"]["floor_axes"]
    assert floor == {
        "x": ["both", "none"],
        "z": ["both", "line"],
        "x_labels": "worksheet",
        "grid": ["x"],
        "headers": [dict(column=f"Book34_{name}", fallback=name) for name in "BCD"],
        "frame": True,
    }
    assert [e["worksheet_label"]["column"] for e in chart["binding"]["legend"][0]["entries"]] == [
        entry["column"] for entry in floor["headers"]
    ]
    box = list(map(float, ET.fromstring(page).get("viewBox").split()))
    result = svgchart.scaffold_fragment(
        chart["model"],
        dict(view_box=box, w_pt=box[2], h_pt=box[3]),
        patches=patches,
        legend=chart["binding"]["legend"],
        render_profile=chartprofile.NATIVE_PROFILE,
    )
    root = ET.fromstring(result["fragment"])
    guides = root.find(".//*[@id='axes_0.artists_0']")
    # Connected tip lines share their owners' three samples. In Viewer
    # (1726 x 1322) there is no frame, and the 17.5 pt rows sit 48 px apart.
    legend = root.find(".//*[@id='axes_0.legend']")
    assert dict(gid="axes_0.legend", prop="frameon", value=False) in patches
    keys = legend.findall("./{*}g/{*}path")
    assert dict(gid="axes_0.legend", prop="fontsize", value=17.5) in patches
    for key, color, y in zip(keys, ("#a5c400", "#f33e0c", "#00407f"), (299, 347, 395), strict=True):
        assert color in key.get("style")
        xy = (
            np.array(re.findall(r"[-.0-9]+", key.get("d")), float).reshape(-1, 2)
            * [1726, 1322]
            / box[2:]
        )
        assert [*xy.min(0), *xy.max(0)] == pytest.approx([1435, y, 1503, y + 33], abs=3)
    # The floor plane is enabled with no fill: Origin still closes it with a border.
    assert _floor_borders(guides) == 1
    bare = copy.deepcopy(chart["model"])
    bare["axes"][0]["depth_projection"]["camera"]["floor_axes"]["frame"] = False
    bare_root = ET.fromstring(
        svgchart.scaffold_fragment(
            bare,
            dict(view_box=box, w_pt=box[2], h_pt=box[3]),
            patches=patches,
            legend=chart["binding"]["legend"],
            render_profile=chartprofile.NATIVE_PROFILE,
        )["fragment"]
    )
    assert _floor_borders(bare_root.find(".//*[@id='axes_0.artists_0']")) == 0
    labels = [g for g in guides if "-label-" in g.get("id", "")]
    assert len(guides.find(".//*[@id='axes_0.artists_0-major-grid']").findall("./{*}path")) == 9
    assert [(t["axis"], t["sides"]) for t in axis["spatial_titles"] if t["visible"]] == [
        ("x", [0, 1])
    ]
    labels.append(root.find(".//*[@id='axes_0.texts_1']"))
    expected = json.loads((FIXTURES / "connected-cones-viewer.json").read_text())["floor_labels"]
    for group, bounds in zip(labels, expected, strict=True):
        coords = np.asarray(
            re.findall(
                r"[-+]?(?:\d+(?:\.\d*)?|\.\d+)(?:e[-+]?\d+)?",
                group.find(".//{*}path").get("d"),
                re.I,
            ),
            float,
        ).reshape(-1, 2)
        np.testing.assert_allclose([*coords.min(0), *coords.max(0)], bounds, rtol=0, atol=4)
    _, previous, _, _ = originchart.import_page(raw, ENGINE, native_spatial_ticks=False)
    assert "floor_axes" not in previous["model"]["axes"][0]["depth_projection"]["camera"]


def _floor_borders(guides):
    """Unfilled quadrilaterals stroked in the frame pen."""
    styles = (path.get("style", "").replace(" ", "") for path in guides.iter() if path.get("d"))
    return sum(
        "fill:none" in s and "stroke-width:0.5;stroke-linejoin" in s and "#000000" in s
        for s in styles
    )


def test_cleared_depth_name_restores_native_short_name():

    raw = (FIXTURES / "3DConLine.opju").read_bytes()
    layout = {}
    _, chart, _, _ = originchart.import_page(raw, ENGINE, fields={}, layout=layout)
    model = chart["model"]

    def change(raw, model, label, layout):
        headers = chartmodel.edited_depth_headers(model, {"Book34_B": {"label": label}})
        cells = originworksheet.depth_header_cells(model, headers, layout)
        table = model["dataset"]
        plan = originworksheet.plan(raw, table, table, layout, depth_cells=cells)
        return originwrite._assemble(raw, plan.packets)

    renamed = change(raw, model, "Group Label", layout)
    layout = {}
    _, named, _, _ = originchart.import_page(renamed, ENGINE, fields={}, layout=layout)
    assert named["model"]["column_metadata"] == {"Book34_B": {"label": "Group Label"}}
    assert named["binding"] == chart["binding"]
    cleared = change(renamed, named["model"], "", layout)
    _, reopened, _, _ = originchart.import_page(cleared, ENGINE)
    assert reopened == chart


def test_height_coloured_cuboids_match_viewer_geometry_and_texture(monkeypatch):
    from tavotto.engine import chartvolumes

    raw = (FIXTURES / "3Dgradbars.opju").read_bytes()
    source, chart, overrides, _ = originchart.import_page(raw, ENGINE)
    model = chart["model"]
    (axis,) = model["axes"]
    (series,) = model["series"]
    assert (axis["category_column"], axis["y_category_column"], series["y"]) == (
        "Book1_A",
        "Book1_B",
        "Book1_C",
    )
    assert len(series["bar_volume"]["height_colors"]) == 256
    assert axis["gridlines"] == {
        "z_major": dict(visible=True, color="#808080", linewidth=0.5, linestyle="-")
    }
    actual = {}
    original = chartvolumes.VolumeBar._height_face

    def capture(bar, renderer, gc, ring, shade, palette, alpha, **kwargs):
        if np.ptp(np.asarray(ring)[:, 2]) == 0:
            centre, half = bar._bounds()
            row = round((bar.ycentre - 1) * 9 + bar.xcentre - 1)

            class Roof:
                def draw_path(self, gc, path, transform, rgba):
                    actual[row] = (
                        centre * bar.lengths,
                        2 * half * bar.lengths,
                        np.array(rgba[:3]) * 255,
                    )

            original(bar, Roof(), gc, ring, shade, palette, alpha)
        return original(bar, renderer, gc, ring, shade, palette, alpha, **kwargs)

    monkeypatch.setattr(chartvolumes.VolumeBar, "_height_face", capture)
    view = list(map(float, ET.fromstring(source).get("viewBox").split()))
    rendered = svgchart.scaffold_fragment(
        model,
        dict(view_box=view, w_pt=view[2], h_pt=view[3]),
        patches=overrides,
        legend=chart["binding"].get("legend", []),
        render_profile=chartprofile.NATIVE_PROFILE,
    )
    assert len(actual) == 72
    native = json.loads((FIXTURES / "gradient-columns-viewer.json").read_text())
    for row, sample in native.items():
        centre, extent, ink = actual[int(row)]
        np.testing.assert_allclose(centre, sample["centre"], atol=1e-6)
        np.testing.assert_allclose(extent, sample["extent"], atol=1e-6)
        np.testing.assert_allclose(ink, np.array(sample["top_texture_rgb"]) * (193 / 255), atol=2)
    root = ET.fromstring(rendered["fragment"])
    gradients = root.findall(".//{*}linearGradient")
    table = next(g for g in gradients if 2 <= len(g) < 256)
    offsets = [float(stop.get("offset")) for stop in table]
    colors = np.array([list(bytes.fromhex(stop.get("stop-color")[1:])) for stop in table])
    positions = np.linspace(0, 1, 256)
    expanded = np.stack([np.interp(positions, offsets, c) for c in colors.T], axis=1)
    native_colors = [list(bytes.fromhex(c[1:])) for c in series["bar_volume"]["height_colors"]]
    np.testing.assert_array_equal(np.rint(expanded), native_colors)
    assert len(root.findall(".//{*}path")) < 1500


def test_local_height_grid_visibility_and_inherited_pen_write_back_together():

    def edit(scene):
        originspatialtitles.write_grid(
            scene, {"visible": False, "color": "#294C77", "linewidth": 1.5}
        )

    raw = _with_camera_object(edit, "3Dgradbars")
    _, chart, _, _ = originchart.import_page(raw, ENGINE)
    assert chart["model"]["axes"][0]["gridlines"] == {
        "z_major": dict(visible=False, color="#294C77", linewidth=1.5, linestyle="-")
    }


@pytest.mark.parametrize("case", ["original", "duplicate"])
def test_grouped_time_cylinders_match_native_positions_and_widths(case, monkeypatch):
    from tavotto.engine import chartvolumes, origincategories

    raw = (FIXTURES / "3DCylinder.opju").read_bytes()
    if case == "duplicate":
        rec = opju.read_graphs(raw)[2]["Book2_A"]
        raw = originwrite._assemble(raw, origincategories.rewrite(raw, rec, {0: "90 min"}))
    source, chart, patches, _ = originchart.import_page(raw, ENGINE)
    model = chart["model"]
    axis = model["axes"][0]
    assert axis["category_column"] == "Book2_A"
    assert axis["depth_projection"]["camera"]["back_planes"] == {"xy": "none", "xz": "#BBBBBB80"}
    assert [e["worksheet_label"]["column"] for e in chart["binding"]["legend"][0]["entries"]] == [
        sr["y"] for sr in model["series"] if sr["kind"] == "bar"
    ]
    seen = {}
    draw = chartvolumes.VolumeBar.draw

    def capture(bar, renderer):
        if not bar.get_visible():
            return draw(bar, renderer)
        centre, half = bar._bounds()
        # Store the rendered brush in native XYZ world units. The XYY solid
        # internally orders axes X, depth, height.
        seen[id(bar)] = np.r_[
            (centre * bar.lengths)[bar.order], (2 * half * bar.lengths)[bar.order]
        ].tolist()
        return draw(bar, renderer)

    monkeypatch.setattr(chartvolumes.VolumeBar, "draw", capture)
    view = list(map(float, ET.fromstring(source).get("viewBox").split()))
    result = svgchart.scaffold_fragment(
        model,
        dict(view_box=view, w_pt=view[2], h_pt=view[3]),
        patches=patches,
        legend=chart["binding"]["legend"],
        render_profile=chartprofile.NATIVE_PROFILE,
    )
    assert [
        len(result["facts"]["series_points"][s["id"]])
        for s in model["series"]
        if s["kind"] == "bar"
    ] == [5] * 4
    native = json.loads((FIXTURES / "grouped-cylinders-viewer.json").read_text())[case]
    root = ET.fromstring(result["fragment"])
    legend = root.find(".//*[@id='axes_0.legend']")
    keys = [
        el.get("style", "").lower()
        for el in legend.findall("./{*}g/{*}path")
        if "fill: none" not in el.get("style", "")
    ]
    assert len(keys) == 4
    for style, series in zip(keys, (s for s in model["series"] if s["kind"] == "bar"), strict=True):
        assert series["style"]["facecolor"].lower() in style
        assert "stroke: #808080" in style

    # Tiny differences in centres at equal X must not change row pairing.
    def key(row):
        return tuple(round(x, 5) for x in row[:3])

    np.testing.assert_allclose(sorted(seen.values(), key=key), sorted(native, key=key), atol=1e-6)


def test_binned_matrix_requires_unambiguous_native_source_and_destination(monkeypatch):
    from tavotto.engine import originoperation

    raw = (FIXTURES / "3DHistogram.opju").read_bytes()
    records = opju.read_graphs(raw)[2]
    grid = {"shape": [15, 20], "extent": [810, 1210, 125, 275]}
    output = '[Mat2DBin1]TwoDBin1!1"Count"'
    assert (
        originoperation.manual_bin_sources(raw, output, records, grid)["y"]["column"] == "Book1_B"
    )
    assert (
        originoperation.manual_bin_sources(
            raw, output.replace("TwoDBin1", "OtherSheet"), records, grid
        )
        is None
    )
    assert originoperation.manual_bin_sources(raw + raw, output, records, grid) is None
    (op,) = originoperation.worksheets(raw)
    monkeypatch.setattr(originoperation, "worksheets", lambda _: [op, op])
    assert originoperation.manual_bin_sources(raw, output, records, grid) is None
    monkeypatch.setattr(originoperation, "worksheets", lambda _: [op])
    op.find("xfGetN/AutoUpdate").text = "1"
    assert originoperation.manual_bin_sources(raw, output, records, grid) is None


@pytest.mark.parametrize(
    ("yz", "xz", "faces"), [(13, 4, []), (13, 5, ["xz"]), (5, 4, ["yz"]), (5, 5, ["yz", "xz"])]
)
def test_matrix_height_grid_uses_the_enabled_backplanes(yz, xz, faces):
    import gzip

    def planes(obj):
        assert (obj[398], obj[422]) == (13, 4)
        obj[398], obj[422] = yz, xz

    raw = _with_camera_object(planes, "3DHistogram")
    source, chart, edits, _ = originchart.import_page(raw, ENGINE)
    model = chart["model"]
    assert model["axes"][0]["depth_projection"]["camera"]["z_grid_faces"] == faces
    view = list(map(float, ET.fromstring(source).get("viewBox").split()))
    result = svgchart.scaffold_fragment(
        model,
        dict(view_box=view, w_pt=view[2], h_pt=view[3]),
        patches=edits,
        render_profile=chartprofile.NATIVE_PROFILE,
    )
    root = ET.fromstring(result["fragment"])
    paths = root.findall(".//*[@id='axes_0.artists_0-major-grid']//{*}path")
    assert len(paths) == 6 * len(faces)
    paths = [
        np.array(re.findall(r"[-+.\d]+", p.get("d")), dtype=float).reshape(2, 2) for p in paths
    ]
    refs = json.loads(gzip.decompress((FIXTURES / "matrix-bars-viewer.json.gz").read_bytes()))[
        "z_grids"
    ]
    for face in faces:
        for xy in refs[face]:
            point = np.array(xy) * view[2:]
            distances = []
            for a, b in paths:
                v = b - a
                t = np.clip((point - a) @ v / (v @ v), 0, 1)
                distances.append(np.linalg.norm(point - a - t * v))
            assert min(distances) < 1.2


@pytest.mark.parametrize(
    ("case", "page", "azimuth"),
    [("original", "Graph1", None), ("azimuth40", "Graph1", 40), ("azimuth-146", "Graph2", -146)],
)
def test_xyy_scale_edges_follow_the_printed_viewer_axes(case, page, azimuth):
    raw = (FIXTURES / "3DBar2Plane.opju").read_bytes()
    source, chart, edits, _ = originchart.import_selected_page(
        raw, originchart._project_pages(raw)[page], ENGINE
    )
    if azimuth is not None:
        edits.append(dict(gid="axes_0", prop="azim", value=azimuth))
    view = list(map(float, ET.fromstring(source).get("viewBox").split()))
    result = svgchart.scaffold_fragment(
        chart["model"],
        dict(view_box=view, w_pt=view[2], h_pt=view[3]),
        patches=edits,
        legend=chart["binding"]["legend"],
        render_profile=chartprofile.NATIVE_PROFILE,
    )
    root = ET.fromstring(result["fragment"])
    scales = root.find(".//*[@id='axes_0.artists_0-axes']")
    assert scales is not None and len(scales) == 3
    lines = np.array(
        [
            np.array(re.findall(r"[-+]?[\d.]+", p.get("d")), dtype=float).reshape(2, 2)
            for p in scales
        ]
    )
    # Each independent Viewer run lies on exactly one finite printed scale.
    # Interior samples also work when the camera moves an endpoint off the page.
    samples = json.loads((FIXTURES / "bar-scales-viewer.json").read_text())[case]
    direction = lines[:, 1] - lines[:, 0]
    matches = []
    for pair in np.array(samples) * view[2:]:
        delta = pair - lines[:, :1]
        along = np.clip((delta * direction[:, None]).sum(2) / (direction**2).sum(1)[:, None], 0, 1)
        error = np.linalg.norm(delta - along[:, :, None] * direction[:, None], axis=-1).max(1)
        assert error.min() < 0.65
        matches.append(error.argmin())
    assert sorted(matches) == [0, 1, 2]


def test_projected_tick_fonts_follow_their_own_viewer_edges_and_archived_inheritance():
    raw = (FIXTURES / "3DBar2Plane.opju").read_bytes()
    source, chart, defaults, _ = originchart.import_page(raw, ENGINE, page="Graph1")
    view = list(map(float, ET.fromstring(source).get("viewBox").split()))

    def render(edits):
        result = svgchart.scaffold_fragment(
            chart["model"],
            dict(view_box=view, w_pt=view[2], h_pt=view[3]),
            patches=edits,
            legend=chart["binding"]["legend"],
            render_profile=chartprofile.NATIVE_PROFILE,
        )
        ticks = {}
        for element in result["manifest"]["elements"]:
            if element["role"] != "ticks":
                continue
            fields = {f["prop"]: f["value"] for f in element["editable"]}
            dim = element["tick_host"]["axis"]
            if dim == "z":
                assert fields.keys() == {
                    "major_mode",
                    "major_step",
                    "minor_visible",
                    "minor_mode",
                    "minor_step",
                    "fontsize",
                    "weight",
                    "rotation",
                    "format",
                    "color",
                    "length",
                    "minor_length",
                    "direction",
                    "axline_color",
                    "axline_width",
                    "width",
                    "minor_width",
                    "mark_color",
                    "minor_mark_color",
                }
            ticks[dim] = fields["fontsize"], element["geometry"]["paths"]
        return ticks

    base = render(defaults)
    assert {d: (v, len(paths)) for d, (v, paths) in base.items()} == {
        "x": (18, 6),
        "y": (18, 9),
        "z": (18, 6),
    }
    # Changed ink in separate 1726 x 1322 Viewer 10.4 Copy Page images.
    # Each control changes just that dimension from 18 to 30 pt. The last
    # depth label extends beyond the page, so compare only the printed area.
    bounds = {"x": [223, 974, 909, 1261], "y": [74, 301, 213, 975], "z": [1062, 871, 1460, 1321]}
    for dim, expected in bounds.items():
        patch = dict(gid=f"axes_0.{dim}ticks", prop="fontsize", value=30)
        changed = render([*defaults, patch])
        assert changed[dim][0] == 30
        assert all(changed[d] == base[d] for d in base if d != dim)
        points = np.array([p["points"] for t in (base, changed) for p in t[dim][1]])
        xy = points.reshape(-1, 2).clip(0, 1) * [1726, 1322]
        assert [*xy.min(0), *xy.max(0)] == pytest.approx(expected, abs=5)
    archived = [p for p in defaults if p["gid"] != "axes_0.zticks"]
    assert render(archived) == base
    y = dict(gid="axes_0.yticks", prop="fontsize", value=24)
    z = dict(y, gid="axes_0.zticks", value=16)
    assert render([*archived, y])["z"][0] == 24
    assert render([*archived, z, y])["z"][0] == 16


@pytest.mark.parametrize(
    ("name", "page", "dims"),
    [
        ("3DBar2Plane", "Graph1", "xyz"),
        ("3DBar2Plane", "Graph2", "xyz"),
        ("3DHistogram", "Graph1", "xyz"),
        ("3DConLine", "Graph2", "xz"),
        ("3DCylinder", "Graph3", "xy"),
        ("3DMap", "Graph1", "xy"),
        ("RaisedReliefMap", "Graph1", "xy"),
        ("3Dgradbars", "Graph3", "xyz"),
        ("GL3DFloatBar", "Graph1", "xyz"),
        ("2ZsXYZBars", "Graph1", "xyz"),
        ("g3DStackedBar", "Graph1", "xyz"),
    ],
)
def test_native_projected_size_records_survive_two_variable_length_writes(name, page, dims):
    raw = (FIXTURES / (name + ".opju")).read_bytes()
    fields = {}
    _, original, defaults, warnings = originchart.import_page(raw, ENGINE, page=page, fields=fields)
    for direction, sizes in (("inout", (24.5, 13, 30)), ("out", (6, 21, 5.5))):
        edits = [
            dict(gid=f"axes_0.{dim}ticks", prop="fontsize", value=value)
            for dim, value in zip("xyz", sizes, strict=True)
            if dim in dims
        ]
        # Exercise varint growth and shrinkage before the existing size and placement fields.
        for dim in dims:
            for prop, value in (
                ("axline_color", "#D42330" if sizes[0] > 10 else "#FF0000"),
                ("axline_width", 2.452 if sizes[0] > 10 else 0.24),
                ("mark_color", "#1641D8" if sizes[0] > 10 else "#000000"),
                ("minor_mark_color", "#009C59" if sizes[0] > 10 else "#808080"),
                ("width", 4 if sizes[0] > 10 else 0.126),
                ("minor_width", 0.2 if sizes[0] > 10 else 1.752),
                ("color", "#125390" if sizes[0] > 10 else "#0000FF"),
                ("length", 19 if sizes[0] > 10 else 3.4),
                ("minor_length", 14 if sizes[0] > 10 else 0),
            ):
                gid = f"axes_0.{dim}ticks"
                if (gid, prop) in fields:
                    edits.append(dict(gid=gid, prop=prop, value=value))
        arms = [dict(gid=f"axes_0.{dim}ticks", prop="direction", value=direction) for dim in dims]
        raw = originwrite.prepare(raw, fields, {}, defaults, [*defaults, *edits, *arms])
        fields = {}
        _, chart, defaults, cold_warnings = originchart.import_page(
            raw, ENGINE, page=page, fields=fields
        )
        if direction == "inout":
            marks = chart["model"]["axes"][0].pop("tick_marks")
            assert {key for key in marks if key.endswith("_major")} == {d + "_major" for d in dims}
            assert all(
                mark == dict(near=True, far=False, direction=direction) for mark in marks.values()
            )
        assert chart == original
        assert warnings == cold_warnings
        assert all(edit in defaults for edit in edits)
        if "z" not in dims:
            assert ("axes_0.zticks", "fontsize") not in fields


def test_projected_pens_follow_their_own_viewer_labels_and_arms():
    raw = (FIXTURES / "3DBar2Plane.opju").read_bytes()
    fields = {}
    source, chart, base, _ = originchart.import_page(raw, ENGINE, page="Graph1", fields=fields)
    view = list(map(float, ET.fromstring(source).get("viewBox").split()))

    def draw(patches):
        return svgchart.scaffold_fragment(
            chart["model"],
            dict(view_box=view, w_pt=view[2], h_pt=view[3]),
            patches=patches,
            legend=chart["binding"]["legend"],
            render_profile=chartprofile.NATIVE_PROFILE,
        )

    # Viewer 10.4 Copy Page, 1726 x 1322. Independent directional controls
    # set minor length, major length, label ink and label size together.
    controls = {
        "x": (13, 20, "#D42330", 21, [213, 995, 882, 1279]),
        "y": (5, 8.5, "#1641D8", 13.5, [112, 310, 213, 943]),
        "z": (20, 23, "#009C59", 18.75, [1113, 888, 1472, 1321]),
    }
    props = ("minor_length", "length", "color", "fontsize")
    edits = [
        dict(gid=f"axes_0.{dim}ticks", prop=prop, value=value)
        for dim, (*values, _) in controls.items()
        for prop, value in zip(props, values, strict=True)
    ]
    hot = draw([*base, *edits])
    svg = ET.fromstring(hot["fragment"])
    elements = {el["gid"]: el for el in hot["manifest"]["elements"]}
    for index, (dim, (*values, expected)) in enumerate(controls.items()):
        el = elements[f"axes_0.{dim}ticks"]
        state = {f["prop"]: f["value"] for f in el["editable"]}
        state["color"] = state["color"].upper()
        assert [state[k] for k in props] == values
        points = np.array([path["points"] for path in el["geometry"]["paths"]])
        xy = points.reshape(-1, 2).clip(0, 1) * [1726, 1322]
        assert [*xy.min(0), *xy.max(0)] == pytest.approx(expected, abs=8)
        for label in range(len(points)):
            gid = f"axes_0.artists_0-scale-{index}-label-{label}"
            path = svg.find(f".//*[@id='{gid}']/{{*}}path")
            assert values[2].lower() in path.get("style").lower()

    saved = originwrite.prepare(raw, fields, {}, base, base + edits)
    _, cold, patches, _ = originchart.import_page(saved, ENGINE, page="Graph1")
    assert cold == chart
    assert all(edit in patches for edit in edits)
    assert draw(patches)["fragment"] == hot["fragment"]


@pytest.mark.parametrize(
    ("name", "angles", "bounds"),
    [
        # Ink bounds in 1726 × 1322 Origin Viewer Copy Page controls. The
        # first two straddle the change from side to corner attachment.
        (
            "glStackedLineSymb",
            [16, 16, 16],
            [[228, 848, 624, 1004], [1515, 271, 1578, 702], [580, 775, 1523, 1010]],
        ),
        (
            "glStackedLineSymb",
            [16.1, 16.2, 16.3],
            [[218, 852, 603, 1011], [1522, 292, 1585, 724], [548, 784, 1492, 1019]],
        ),
        (
            "glStackedLineSymb",
            [-45.1, -90, 45],
            [[209, 853, 617, 1016], [1524, 268, 1553, 701], [569, 785, 1506, 1037]],
        ),
        # Same rotations on a physical label plane, before projection.
        (
            "3DBar2Plane",
            [-45.1, -90, 45],
            [[237, 970, 896, 1246], [125, 267, 221, 920], [1065, 865, 1430, 1291]],
        ),
    ],
)
def test_projected_tick_rotation_uses_the_drawn_glyphs_for_picking_and_replay(name, angles, bounds):
    raw = (FIXTURES / f"{name}.opju").read_bytes()
    fields = {}
    source, chart, base, _ = originchart.import_page(raw, ENGINE, page="Graph1", fields=fields)
    view = list(map(float, ET.fromstring(source).get("viewBox").split()))

    def draw(patches):
        return svgchart.scaffold_fragment(
            chart["model"],
            dict(view_box=view, w_pt=view[2], h_pt=view[3]),
            patches=patches,
            legend=chart["binding"]["legend"],
            render_profile=chartprofile.NATIVE_PROFILE,
        )

    edits = [
        dict(gid=f"axes_0.{dim}ticks", prop="rotation", value=theta)
        for dim, theta in zip("xyz", angles, strict=True)
    ]
    hot = draw(base + edits)
    elements = {e["gid"]: e for e in hot["manifest"]["elements"]}
    for edit, expected in zip(edits, bounds, strict=True):
        el = elements[edit["gid"]]
        state = {f["prop"]: f["value"] for f in el["editable"]}
        assert state["rotation"] == edit["value"]
        points = np.array([path["points"] for path in el["geometry"]["paths"]])
        xy = points.reshape(-1, 2).clip(0, 1) * [1726, 1322]
        assert [*xy.min(0), *xy.max(0)] == pytest.approx(expected, abs=7)

    saved = originwrite.prepare(raw, fields, {}, base, base + edits)
    _, cold, patches, _ = originchart.import_page(saved, ENGINE, page="Graph1")
    assert cold == chart
    assert all(edit in patches for edit in edits)
    assert draw(patches)["fragment"] == hot["fragment"]


@pytest.mark.parametrize("name", ["3DBar2Plane", "glStackedLineSymb", "3DXRDBW", "3DXRD"])
def test_projected_decimal_tokens_round_trip_with_grid_and_placement(name):
    raw = (FIXTURES / f"{name}.opju").read_bytes()
    fields = {}
    _, chart, base, _ = originchart.import_page(raw, ENGINE, page="Graph1", fields=fields)
    dims = "x" if name == "3DXRD" else "xyz"
    edits = [
        dict(gid=f"axes_0.{d}ticks", prop="format", value=f"%.{i}f") for i, d in enumerate(dims, 1)
    ]
    saved = originwrite.prepare(raw, fields, {}, base, base + edits)
    fields = {}
    _, cold, patches, _ = originchart.import_page(saved, ENGINE, page="Graph1", fields=fields)
    assert chart == cold and all(edit in patches for edit in edits)
    # Viewer controls: 94 selects custom notation, 95 is a counted token.
    # The pair precedes the placement word on Y, follows the grid pen on Z.
    if name == "3DXRDBW":
        for dim, expected in (
            ("y", b"\x05\x02.2\x80\x81\x04"),
            ("z", b"\x12\x64\x00\x05\x02.3"),
        ):
            span, slot, _ = fields[f"axes_0.{dim}ticks", "format"]
            obj = opju.lz4_object(saved, *span, limit=2 << 20)
            _, start = opju.varint(obj, slot.frame[0])
            assert obj[start + 3 + obj[start + 2] : slot.frame[1]] == expected
    reset = [{**edit, "value": "auto"} for edit in edits]
    restored = originwrite.prepare(saved, fields, {}, patches, patches + reset)
    _, again, defaults, _ = originchart.import_page(restored, ENGINE, page="Graph1")
    assert again == chart and defaults == base

    # Literal LZ4 framing may differ. The decoded axis object must be identical.
    def scene(blob):
        original = {}
        originchart.import_page(blob, ENGINE, page="Graph1", fields=original)
        extent = original["axes_0.xticks", "format"][0]
        return opju.lz4_object(blob, *extent, limit=2 << 20)

    assert scene(restored) == scene(raw)


def test_projected_decimals_use_the_live_xyz_tick_formatter(monkeypatch):
    from tavotto.engine import chartplanetext

    raw = (FIXTURES / "3DBar2Plane.opju").read_bytes()
    source, chart, base, _ = originchart.import_page(raw, ENGINE, page="Graph1")
    view = list(map(float, ET.fromstring(source).get("viewBox").split()))
    labels = set()
    original = chartplanetext.AxisPlane.tick

    def observe(plane, text, *args):
        labels.add(text)
        return original(plane, text, *args)

    monkeypatch.setattr(chartplanetext.AxisPlane, "tick", observe)
    edits = [
        dict(gid=f"axes_0.{d}ticks", prop="format", value=fmt)
        for d, fmt in zip("xyz", ["%.1f", "%.0f", "%.3f"], strict=True)
    ]
    result = svgchart.scaffold_fragment(
        chart["model"],
        dict(view_box=view, w_pt=view[2], h_pt=view[3]),
        patches=base + edits,
        legend=chart["binding"]["legend"],
        render_profile=chartprofile.NATIVE_PROFILE,
    )
    # Viewer rounds ±0.5 away from zero. Z keeps its own three places.
    assert {"30.0", "-2", "-1", "0", "1", "2", "0.200", "1.000"} <= labels
    assert not {"-0", "-0.5", "0.2"} & labels
    entries = {e["gid"]: e for e in result["manifest"]["elements"]}
    for edit in edits:
        field = next(f for f in entries[edit["gid"]]["editable"] if f["prop"] == "format")
        assert field["value"] == edit["value"]
        assert field["options"] == ["auto", "%.0f", "%.1f", "%.2f", "%.3f"]


def test_depth_intervals_move_the_grid_labels_and_viewer_marks_together(monkeypatch):
    from tavotto.engine import chartplanetext

    raw = (FIXTURES / "3DBar2Plane.opju").read_bytes()
    fields = {}
    source, chart, base, _ = originchart.import_page(raw, ENGINE, page="Graph1", fields=fields)
    view = list(map(float, ET.fromstring(source).get("viewBox").split()))
    gid = "axes_0.zticks"
    labels = set()
    original = chartplanetext.AxisPlane.tick

    def observe(plane, text, *args):
        if plane.along[2]:
            labels.add(text)
        return original(plane, text, *args)

    monkeypatch.setattr(chartplanetext.AxisPlane, "tick", observe)

    def render(model, patches):
        labels.clear()
        response = svgchart.scaffold_fragment(
            model,
            dict(view_box=view, w_pt=view[2], h_pt=view[3]),
            patches=patches,
            legend=chart["binding"]["legend"],
            render_profile=chartprofile.NATIVE_PROFILE,
        )
        root = ET.fromstring(response["fragment"])
        grid = root.find(".//*[@id='axes_0.artists_0-major-grid']")
        row = next(e for e in response["manifest"]["elements"] if e["gid"] == gid)
        return root, len(grid), row

    _, initial_lines, before = render(chart["model"], base)
    assert len(before["geometry"]["paths"]) == 6
    edits = [
        dict(gid=gid, prop=k, value=v)
        for k, v in dict(
            minor_step=0.0625,
            major_step=0.25,
            minor_length=9,
            minor_width=2.5,
            minor_mark_color="#008A73",
        ).items()
    ]
    root, lines, row = render(chart["model"], base + edits)
    assert lines == initial_lines - 2
    assert labels == {"0.00", "0.25", "0.50", "0.75", "1.00"}
    assert len(row["geometry"]["paths"]) == 5
    # Origin Viewer 10.4 Copy Page at 1726 x 1322, centres of all isolated green marks.
    expected = np.array(
        [
            (1070.5, 1245.5),
            (1093.5, 1217),
            (1116, 1188.5),
            (1160, 1134),
            (1181, 1107.5),
            (1202, 1081.5),
            (1242.5, 1031.5),
            (1262, 1007.5),
            (1281.5, 983.5),
            (1318.5, 937),
            (1336.5, 914.5),
            (1354, 892.5),
        ]
    )
    group = root.find(".//*[@id='axes_0.artists_0-ticks']")
    centers = (
        np.array(
            [
                np.array(re.findall(r"[-.0-9]+", p.get("d")), float).reshape(2, 2).mean(0)
                for p in group
                if "stroke: #008a73" in p.get("style")
            ]
        )
        * [1726, 1322]
        / view[2:]
    )
    np.testing.assert_allclose(centers, expected, atol=2, rtol=0)
    saved = originwrite.prepare(raw, fields, {}, base, base + edits)
    _, cold, patches, _ = originchart.import_page(saved, ENGINE, page="Graph1")
    assert cold["model"]["dataset"] == chart["model"]["dataset"]
    replay, n, reopened = render(cold["model"], patches)
    assert lines == n and reopened["geometry"] == row["geometry"]
    assert ET.tostring(replay) == ET.tostring(root)


def test_paired_depth_positions_and_grid_follow_their_own_locator():
    raw = (FIXTURES / "2ZsXYZBars.opju").read_bytes()
    fields = {}
    source, chart, base, _ = originchart.import_page(raw, ENGINE, fields=fields)
    view = list(map(float, ET.fromstring(source).get("viewBox").split()))
    z, far = "axes_0.zticks", "axes_0.z2ticks"

    def render(patches):
        r = svgchart.scaffold_fragment(
            chart["model"],
            dict(view_box=view, w_pt=view[2], h_pt=view[3]),
            patches=base + patches,
            legend=chart["binding"]["legend"],
            render_profile=chartprofile.NATIVE_PROFILE,
        )
        root = ET.fromstring(r["fragment"])
        grid = root.find(".//*[@id='axes_0.artists_0-major-grid']")
        rows = {e["gid"]: e for e in r["manifest"]["elements"] if e["gid"] in (z, far)}
        assert rows[z]["bbox"][0] > 0.7 and sum(rows[far]["bbox"][::2]) < 0.3
        return (
            root,
            [p.get("d") for p in grid],
            [len(rows[k]["geometry"]["paths"]) for k in (z, far)],
        )

    _, initial, before = render([])
    left = [dict(gid=far, prop="major_step", value=3000)]
    _, grid, changed = render(left)
    assert before == [7, 7] and changed == [7, 4]
    assert grid == initial
    edits = left + [
        dict(gid=z, prop=k, value=v)
        for k, v in dict(
            major_step=25,
            minor_step=5,
            minor_mark_color="#008A73",
            minor_length=9,
            minor_width=2.5,
            mark_color="#1641D8",
            color="#9C1856",
            format="%.1f",
        ).items()
    ]
    root, grid, changed = render(edits)
    assert len(grid) == len(initial) - 2 and changed == [5, 4]
    # All isolated green minor marks from Origin Viewer 10.4 Copy Page, 1726 x 1322.
    expected = np.array(
        [
            (246.5, 600.5),
            (250.5, 627.5),
            (259, 680),
            (263, 706),
            (271, 755),
            (275, 779.5),
            (283, 827.5),
            (286.5, 850),
            (293.5, 896.5),
            (1335.5, 538),
            (1338.5, 516),
            (1340.5, 505),
            (1341.5, 494),
            (1343.5, 482.5),
            (1346, 460),
            (1347.5, 448.5),
            (1349, 437),
            (1350.5, 425.5),
            (1354, 402),
            (1355.5, 390.5),
            (1357, 378.5),
            (1359, 367),
            (1362, 342.5),
            (1363.5, 330.5),
            (1365, 318.5),
            (1367, 306),
            (1370, 281.5),
            (1372, 268.5),
            (1373.5, 256),
            (1375.5, 243.5),
        ]
    )
    group = root.find(".//*[@id='axes_0.artists_0-ticks']")
    marks = np.array(
        [
            np.array(re.findall(r"[-.0-9]+", p.get("d")), float).reshape(2, 2).mean(0)
            for p in group
            if "stroke: #008a73" in p.get("style")
        ]
    )
    centers = marks[marks[:, 0].argsort()] * [1726, 1322] / view[2:]
    np.testing.assert_allclose(centers, expected, atol=2, rtol=0)
    # Grow and shrink the packed count across a varint boundary along with a new text format.
    for step, count in ((3000 / 256, 255), (1000, 2)):
        edits.append(dict(gid=far, prop="minor_step", value=step))
        saved = originwrite.prepare(raw, fields, {}, base, [*base, *edits])
        fields = {}
        _, cold, base, _ = originchart.import_page(saved, ENGINE, fields=fields)
        projection = cold["model"]["axes"][0]["depth_projection"]
        assert projection["secondary_z"]["minor_count"] == count
        assert projection["camera"]["spatial_ticks"]["minor"]["depth_count"] == 4
        raw, edits = saved, []


def test_worksheet_depth_labels_stay_at_column_positions_and_can_recover_from_empty_view():
    raw = (FIXTURES / "3DConLine.opju").read_bytes()
    source, chart, base, _ = originchart.import_page(raw, ENGINE)
    view = list(map(float, ET.fromstring(source).get("viewBox").split()))
    gid = "axes_0.zticks"

    def depth(step):
        response = svgchart.scaffold_fragment(
            chart["model"],
            dict(view_box=view, w_pt=view[2], h_pt=view[3]),
            patches=base + [dict(gid=gid, prop="major_step", value=step)],
            legend=chart["binding"]["legend"],
            render_profile=chartprofile.NATIVE_PROFILE,
        )
        return next(e for e in response["manifest"]["elements"] if e["gid"] == gid)

    # Viewer only prints column C at step 2. Half steps keep B/C/D, with blank intermediate marks.
    original = depth(1)["geometry"]["paths"]
    assert len(original) == 3 and depth(0.5)["geometry"]["paths"] == original
    assert depth(2)["geometry"]["paths"] == [original[1]]
    empty = depth(4)
    assert not empty["geometry"]["paths"] and empty["bbox"] == [0, 0, 0, 0]
    assert next(f["value"] for f in empty["editable"] if f["prop"] == "major_step") == 4


@pytest.mark.parametrize(
    "name,page",
    [
        ("3DHistogram", "Graph1"),
        ("GL3DFloatBar", "Graph1"),
        ("3Dgradbars", "Graph3"),
        ("g3DStackedBar", "Graph1"),
    ],
)
def test_numeric_depth_precision_is_independent_of_worksheet_categories(name, page):
    from matplotlib.figure import Figure

    from tavotto.engine import chartspatial, tickmodel

    raw = (FIXTURES / f"{name}.opju").read_bytes()
    fields = {}
    _, chart, base, _ = originchart.import_page(raw, ENGINE, page=page, fields=fields)
    gid = "axes_0.zticks"
    assert (gid, "format") in fields
    assert ("axes_0.xticks", "format") not in fields
    ax = Figure().add_subplot(axes_class=chartspatial.SpatialAxes)
    ax.depth_projection = chart["model"]["axes"][0]["depth_projection"]
    camera = ax.depth_projection["camera"]
    ax.set_camera(camera)
    cfg = tickmodel.tick_cfg(ax, "z")
    cfg.update(major_step=2.5, minor_step=1.25)
    tickmodel.apply_tick_model(ax, "z")
    values = ax.zaxis.get_majorticklocs()
    # The labels at integer multiples also have a trailing zero in Viewer.
    assert chartspatial._scale_labels(ax, camera, 2, values, ax.depth_projection) == [
        f"{v:.1f}" for v in values
    ]
    cfg.update(format="%.2f")
    tickmodel.apply_tick_model(ax, "z")
    assert chartspatial._scale_labels(ax, camera, 2, values, ax.depth_projection) == [
        f"{v:.2f}" for v in values
    ]
    fmt = dict(gid=gid, prop="format", value="%.2f")
    saved = originwrite.prepare(raw, fields, {}, base, base + [fmt])
    again = {}
    _, cold, edits, _ = originchart.import_page(saved, ENGINE, page=page, fields=again)
    assert chart == cold and fmt in edits
    restored = originwrite.prepare(saved, again, {}, edits, edits + [dict(fmt, value="auto")])

    def scene(source, records):
        span = records[gid, "format"][0]
        return opju.lz4_object(source, *span, limit=2 << 20)

    restored_fields = {}
    _, restored_chart, restored_patches, _ = originchart.import_page(
        restored, ENGINE, page=page, fields=restored_fields
    )
    assert restored_chart == chart and restored_patches == base
    assert scene(restored, restored_fields) == scene(raw, fields)


def test_depth_step_budget_and_partial_intervals():
    from matplotlib.figure import Figure

    from tavotto.engine import chartspatial, tickmodel

    raw = (FIXTURES / "3DHistogram.opju").read_bytes()
    _, chart, _, _ = originchart.import_page(raw, ENGINE)
    ax = Figure().add_subplot(axes_class=chartspatial.SpatialAxes)
    ax.depth_projection = chart["model"]["axes"][0]["depth_projection"]
    ax.set_camera(ax.depth_projection["camera"])
    cfg = tickmodel.tick_cfg(ax, "z")
    cfg.update(major_step=10, minor_step=2.5)
    tickmodel.apply_tick_model(ax, "z")
    np.testing.assert_array_equal(ax.zaxis.get_majorticklocs(), [0, 10, 20, 30])
    np.testing.assert_array_equal(
        ax.zaxis.get_minorticklocs(), [2.5, 5, 7.5, 12.5, 15, 17.5, 22.5, 25, 27.5, 32.5, 35]
    )
    for key, getter in (
        ("major_step", ax.zaxis.get_majorticklocs),
        ("minor_step", ax.zaxis.get_minorticklocs),
    ):
        cfg.update(major_step=10, minor_step=2.5)
        cfg[key] = 1e-300
        tickmodel.apply_tick_model(ax, "z")
        with pytest.raises(ValueError, match="tick budget"):
            getter()


def test_projected_tick_font_packet_preserves_the_numeric_format_and_siblings():
    raw = (FIXTURES / "3DBar2Plane.opju").read_bytes()
    gid = "axes_0.xticks"

    def read(blob):
        fields = {}
        _, _, patches, _ = originchart.import_page(blob, ENGINE, page="Graph1", fields=fields)
        span, slot, _ = fields[gid, "weight"]
        obj = opju.lz4_object(blob, *span, limit=2 << 20)
        _, start = opju.varint(obj, slot.frame[0])
        end = slot.frame[1]
        mask = obj[start + 3 : start + 3 + obj[start + 2]]
        size = list(opju.sparse_tokens(mask))[-1][3]
        bits = int.from_bytes(opju.sparse(mask, 0, size), "little")
        return fields, patches, bits, obj[start + 3 + len(mask) : end], obj[end:]

    fields, base, bits, source, siblings = read(raw)
    assert bits == 1 << 117 and source == b"\x02"
    for weight, angle, packed, code in [("bold", -45.1, 1 << 28, 901), ("normal", 0, 0, 0)]:
        edits = [
            dict(gid=gid, prop="weight", value=weight),
            dict(gid=gid, prop="rotation", value=angle),
        ]
        raw = originwrite.prepare(raw, fields, {}, base, base + edits)
        fields, base, bits, payload, tail = read(raw)
        assert bits == (1 << 10) | (1 << 36) | (1 << 117)
        assert payload == opju.encode_varint(packed) + opju.encode_varint(code) + source
        assert tail == siblings
        values = {p["prop"]: p["value"] for p in base if p["gid"] == gid}
        assert values.get("weight", "normal") == weight
        assert values.get("rotation", 0) == angle


def test_projected_label_ink_inherits_the_directional_axis_until_explicitly_edited():
    raw = (FIXTURES / "3DCylinder.opju").read_bytes()
    fields = {}
    _, _, base, _ = originchart.import_page(raw, ENGINE, fields=fields)
    x, y = "axes_0.xticks", "axes_0.yticks"
    assert dict(gid=x, prop="axline_color", value="#000000") in base
    assert dict(gid=y, prop="axline_color", value="#404040") in base
    assert not any(e["gid"] in (x, y) and e["prop"] == "color" for e in base)
    edits = [dict(gid=x, prop="fontsize", value=12), dict(gid=y, prop="color", value="#125390")]
    saved = originwrite.prepare(raw, fields, {}, base, base + edits)
    fields = {}
    _, _, defaults, _ = originchart.import_page(saved, ENGINE, fields=fields)
    assert all(edit in defaults for edit in edits)
    assert dict(gid=x, prop="axline_color", value="#000000") in defaults
    # X still inherits its local axis stroke. Only Y gains property 34.
    for gid, expected in ((x, {30, 35}), (y, {34})):
        span, slot, _ = fields[gid, "color"]
        obj = opju.lz4_object(saved, *span, limit=2 << 20)
        _, pos = opju.varint(obj, slot.frame[0])
        mask = obj[pos + 3 : pos + 3 + obj[pos + 2]]
        size = list(opju.sparse_tokens(mask))[-1][3]
        bits = int.from_bytes(opju.sparse(mask, 0, size), "little")
        assert {k for k in range(28, 36) if bits & (1 << k)} == expected


def test_projected_size_writes_the_viewer_property_without_touching_other_edges():
    raw = (FIXTURES / "3DBar2Plane.opju").read_bytes()

    def scene(data):
        fields = {}
        _, _, defaults, _ = originchart.import_page(data, ENGINE, page="Graph1", fields=fields)
        span, slot, _ = fields["axes_0.xticks", "fontsize"]
        obj = opju.lz4_object(data, *span, limit=2 << 20)
        start, end = slot.frame
        length, pos = opju.varint(obj, start)
        assert pos + length == end
        # Only the two parent lengths are allowed to resize before the X record.
        prefix = (
            obj[: slot.table] + obj[slot.table + 4 : slot.table + 12] + obj[slot.table + 16 : start]
        )
        return fields, defaults, obj[pos:end], (prefix, obj[end:])

    fields, defaults, _, untouched = scene(raw)
    patch = dict(gid="axes_0.xticks", prop="fontsize", value=30)
    saved = originwrite.prepare(raw, fields, {}, defaults, defaults + [patch])
    _, _, record, after = scene(saved)
    assert after == untouched
    # The independent Viewer control sets property 35 to 600 twentieths
    # of a point. Property 117 and its original numeric format remain.
    mask_end = 3 + record[2]
    mask = record[3:mask_end]
    size = list(opju.sparse_tokens(mask))[-1][3]
    assert int.from_bytes(opju.sparse(mask, 0, size), "little") == (1 << 35) | (1 << 117)
    assert record[mask_end:] == opju.encode_varint(600) + b"\x02"
    # Viewer controls put the arm selectors at 6..9 in the mask, but
    # 24..27 in the packed value. Both 4 and 8 pt are now split in half.
    dual = dict(patch, prop="direction", value="inout")
    saved = originwrite.prepare(raw, fields, {}, defaults, [*defaults, dual])
    _, restored, record, after = scene(saved)
    assert after == untouched and restored == defaults
    mask_end = 3 + record[2]
    mask = record[3:mask_end]
    size = list(opju.sparse_tokens(mask))[-1][3]
    assert int.from_bytes(opju.sparse(mask, 0, size), "little") == (1 << 117) | (3 << 28) | 0x3C0
    assert record[mask_end:] == b"".join(map(opju.encode_varint, [15 << 24, 20, 40, 2]))
    # Independent native control, including the existing formatter after
    # the variable-length style. A reader/writer field swap must fail here.
    style = [
        dict(gid=patch["gid"], prop=key, value=value)
        for key, value in dict(
            color="#D42330",
            length=20,
            minor_length=13,
            axline_color="#1641D8",
            axline_width=4,
            mark_color="#009C59",
            minor_mark_color="#D42330",
            width=6,
            minor_width=2.4,
        ).items()
    ]
    together = originwrite.prepare(raw, fields, {}, defaults, [*defaults, patch, *style])
    _, _, record, after = scene(together)
    assert after == untouched
    mask_end = 3 + record[2]
    mask = record[3:mask_end]
    size = list(opju.sparse_tokens(mask))[-1][3]
    assert int.from_bytes(opju.sparse(mask, 0, size), "little") == sum(
        1 << k for k in (28, 29, 30, 31, 34, 35, 117, 171, 172, 173, 174)
    )
    assert record[mask_end:] == b"".join(
        map(
            opju.encode_varint,
            [130, 200, 0x01D84116, 2000, 0x013023D4, 600, 2, 0x01599C00, 0x013023D4, 3000, 1200],
        )
    )
    with pytest.raises(opju.OriginFormatError):
        originwrite.prepare(raw, fields, {}, defaults, defaults + [dict(patch, value=30.01)])


@pytest.mark.parametrize(
    ("mask", "packed", "expected"),
    [
        (0x300, 4, {"x_major": "in"}),
        (0x0C0, 1, {"x_minor": "in"}),
        (0x3C0, 0, {"x_major": None, "x_minor": None}),
        (0x3C0, 8, {"x_minor": None}),
    ],
)
def test_projected_direction_selectors_preserve_other_or_disabled_levels(mask, packed, expected):

    raw = (FIXTURES / "3DBar2Plane.opju").read_bytes()
    fields = {}
    gid = "axes_0.xticks"
    originchart.import_page(raw, ENGINE, page="Graph1", fields=fields)
    span, slot, _ = fields[gid, "length"]
    scene = bytearray(opju.lz4_object(raw, *span, limit=2 << 20))
    # Isolated native controls, independent of TickStyle.record. Keep the
    # existing numeric formatter, property 117, after the packed flags.
    membership = ((1 << 117) | mask).to_bytes(15, "little")
    record = (
        slot.header[:2] + bytes([16, 15]) + membership + opju.encode_varint(packed << 24) + b"\x02"
    )
    originspatialtitles._replace_record(scene, dict(table=slot.table, frame=slot.frame), record)
    literal = opju.lz4_literal_prefix(len(scene)) + scene
    block = b"\x81" + opju.encode_varint(len(scene)) + opju.encode_varint(len(literal)) + literal
    data = originwrite._assemble(raw, {span: block})
    fields = {}
    _, chart, base, _ = originchart.import_page(data, ENGINE, page="Graph1", fields=fields)
    marks = chart["model"]["axes"][0]["tick_marks"]
    assert {k: v["direction"] if v["near"] else None for k, v in marks.items()} == expected
    assert ((gid, "direction") in fields) == bool(packed)
    edits = [dict(gid=gid, prop="fontsize", value=22)]
    if packed == 8:
        edits.append(dict(gid=gid, prop="direction", value="inout"))
        marks["x_major"] = dict(near=True, far=False, direction="inout")
    saved = originwrite.prepare(data, fields, {}, base, base + edits)
    _, cold, _, _ = originchart.import_page(saved, ENGINE, page="Graph1")
    assert cold["model"]["axes"][0]["tick_marks"] == marks


@pytest.mark.parametrize("name", ["3DXRD", "3DXRDBW", "glStackedLineSymb", "2YsWaterfall3D"])
def test_projected_major_grids_follow_viewer_strokes_and_visibility(name):
    raw = (FIXTURES / f"{name}.opju").read_bytes()
    source, chart, patches, _ = originchart.import_page(raw, ENGINE)
    view = list(map(float, ET.fromstring(source).get("viewBox").split()))
    model = chart["model"]

    def grids(**edits):
        response = svgchart.scaffold_fragment(
            model,
            dict(view_box=view, w_pt=view[2], h_pt=view[3]),
            patches=patches + [dict(gid="axes_0", prop=k, value=v) for k, v in edits.items()],
            legend=chart["binding"].get("legend", []),
            render_profile=chartprofile.NATIVE_PROFILE,
        )
        root = ET.fromstring(response["fragment"])
        return {g.get("id"): list(g) for g in root.iter() if g.get("id", "").endswith("-grid")}

    reference = json.loads((FIXTURES / "waterfall-grid-viewer.json").read_text())[name]
    groups = grids(grid_color="#007295", grid_linewidth=2, grid_linestyle="-")
    assert groups.keys() == reference.keys()
    for gid, lines in reference.items():
        for path, samples in zip(groups[gid], lines, strict=True):
            assert "stroke: #007295" in path.get("style") and "stroke-width: 2" in path.get("style")
            a, b = np.array(re.findall(r"[-0-9.]+", path.get("d")), float).reshape(2, 2)
            delta = b - a
            normal = np.array([-delta[1], delta[0]]) / np.linalg.norm(delta)
            ref = np.asarray(samples)
            residual = ref[:, 1:] - (a + ref[:, 0:1] * delta)
            assert abs(np.median(residual @ normal)) < 1.2
            assert np.max(abs(residual @ (delta / np.linalg.norm(delta)))) < 1.2
    assert grids(grid_visible=False) == {}

    def cycles(pattern, group="axes_0.artists_0-depth-grid"):
        path = grids(grid_linestyle=pattern, grid_linewidth=1.5)[group][0]
        lengths = re.search(r"stroke-dasharray: ([^;]+)", path.get("style"))
        return np.fromstring(lengths.group(1), sep=",")

    # Independent distances between repeated marks in Viewer Copy Page.
    # On an oblique floor the same dash is shorter at the far end.
    if name == "3DXRD":
        for style, pixels in (("--", 28.5), (":", 17), ("-.", 36)):
            assert cycles(style).sum() * 1726 / 771.84 == pytest.approx(pixels, abs=1)
    if name == "glStackedLineSymb":
        section = cycles("--", "tv-depth-axis-plane-0-major-grid")
        assert section.sum() * 1726 / 771.84 == pytest.approx(31, abs=1)
    if name == "3DXRDBW":
        floor = cycles("--", "axes_0.artists_0-major-grid").reshape(-1, 2).sum(axis=1)
        assert floor[0] * 1726 / 771.84 == pytest.approx(24, abs=1)
        assert floor[10] < floor[0] * 0.9
        # The far XZ plane is now the top of the volume. At this angle the
        # original Y=0 floor lies below the depth scale.
        rotated = grids(azim=-145, elev=42, roll=-35)
        first = rotated["axes_0.artists_0-depth-grid"][0]
        xy = np.array(re.findall(r"[-0-9.]+", first.get("d")), float).reshape(2, 2)
        assert xy[:, 1].max() < 100


@pytest.mark.parametrize(("offset", "absent"), [(-46, "side"), (-22, "floor"), (90, "opposite")])
def test_side_grids_have_independent_native_switches(offset, absent):
    def hide(scene):
        at = 444 + offset
        assert scene[17] == 12 and scene[at] == 5
        scene[at] |= 8

    raw = _with_camera_object(hide, fixture="2YsWaterfall3D")
    _, chart, _, _ = originchart.import_page(raw, ENGINE)
    placement = chart["model"]["axes"][0]["spatial_major_grid"]["projection"]
    assert set(placement["faces"]) == {"side", "floor", "opposite", "sections"} - {absent}
    assert not placement["depth"]


def test_depth_grid_and_tick_size_can_resize_the_same_local_record():
    raw = (FIXTURES / "g3DStackedBar.opju").read_bytes()
    for size, visible, color in ((6, False, "#CC0055"), (24.5, True, "#000000")):
        fields = {}
        _, _, defaults, _ = originchart.import_page(raw, ENGINE, fields=fields)
        font = dict(gid="axes_0.zticks", prop="fontsize", value=size)
        edits = [
            font,
            dict(gid=font["gid"], prop="direction", value="inout" if visible else "in"),
            dict(gid=font["gid"], prop="weight", value="normal" if visible else "bold"),
            dict(gid=font["gid"], prop="rotation", value=5 if visible else -60),
            dict(gid="axes:axis", prop="grid_visible", value=visible),
            dict(gid="axes:axis", prop="grid_color", value=color),
        ]
        raw = originwrite.prepare(raw, fields, {}, defaults, defaults + edits)
        _, cold, patches, _ = originchart.import_page(raw, ENGINE)
        grid = cold["model"]["axes"][0]["gridlines"]["z_major"]
        assert (grid["visible"], grid["color"]) == (visible, color)
        assert font in patches
        values = {p["prop"]: p["value"] for p in patches if p["gid"] == font["gid"]}
        assert values.get("weight", "normal") == ("normal" if visible else "bold")
        assert values["rotation"] == (5 if visible else -60)
        marks = cold["model"]["axes"][0]["tick_marks"]
        assert marks["z_major"]["direction"] == ("inout" if visible else "in")


def test_xyy_minor_ticks_match_the_isolated_viewer_marks():
    raw = (FIXTURES / "3DBar2Plane.opju").read_bytes()
    source, chart, edits, _ = originchart.import_selected_page(
        raw, originchart._project_pages(raw)["Graph1"], ENGINE
    )
    view = list(map(float, ET.fromstring(source).get("viewBox").split()))
    camera = chart["model"]["axes"][0]["depth_projection"]["camera"]
    refs = json.loads((FIXTURES / "bar-minor-ticks-viewer.json").read_text())

    def marks(patches):
        response = svgchart.scaffold_fragment(
            chart["model"],
            dict(view_box=view, w_pt=view[2], h_pt=view[3]),
            patches=patches,
            legend=chart["binding"]["legend"],
            render_profile=chartprofile.NATIVE_PROFILE,
        )
        group = ET.fromstring(response["fragment"]).find(".//*[@id='axes_0.artists_0-ticks']")
        lines = {tuple(map(float, re.findall(r"[-+]?[\d.]+", p.get("d")))) for p in group}
        return lines, response["manifest"]["elements"]

    original, elements = marks(edits)
    # Viewer 10.4 Copy Page (1726 x 1322 px). One unobstructed X mark and
    # a major/minor pair on Z, measured from the coloured stroke bounds.
    directed, _ = marks(
        edits
        + [
            dict(gid=f"axes_0.{dim}ticks", prop=prop, value=value)
            for dim, direction, length, minor in (("x", "in", 14, 8), ("z", "inout", 18, 12))
            for prop, value in (
                ("direction", direction),
                ("length", length),
                ("minor_length", minor),
            )
        ]
    )
    centers = np.array(list(directed)).reshape(-1, 2, 2).mean(axis=1) * [1726, 1322] / view[2:]
    for point in ((532, 1050), (1112, 1179), (1075, 1224)):
        assert np.linalg.norm(centers - point, axis=1).min() < 3
    hidden_xy = [dict(gid=f"axes_0.{d}ticks", prop="minor_visible", value=False) for d in "xy"]
    xy_marks = original - marks(edits + hidden_xy)[0]
    assert len(xy_marks) == len(refs["xy_midpoints"])
    assert camera["spatial_ticks"]["minor"]["depth_count"] == 1
    hidden_z = dict(gid="axes_0.zticks", prop="minor_visible", value=False)
    z_marks = original - marks([*edits, hidden_z])[0]
    for lines, positions in ((xy_marks, refs["xy_midpoints"]), (z_marks, refs["depth_midpoints"])):
        assert len(lines) == len(positions)
        centers = np.array(list(lines)).reshape(-1, 2, 2).mean(axis=1)
        distance = np.linalg.norm(centers[:, None, :] - np.array(positions) * view[2:], axis=2)
        assert sorted(distance.argmin(axis=1)) == list(range(len(positions)))
        assert distance.min(axis=1).max() < 1.1  # physical points on the whole printed page
    for dim in "xy":
        ticks = next(el for el in elements if el["gid"] == f"axes_0.{dim}ticks")
        paths = ticks["geometry"]["paths"]
        for index, (x, y) in refs[dim + "_labels"].items():
            coords = np.array(paths[int(index)]["points"])
            assert np.all(coords.min(axis=0) <= [x, y])
            assert np.all(coords.max(axis=0) >= [x, y])


@pytest.mark.parametrize(
    ("step", "example", "label"),
    [
        (0.5, 2, "2.0"),
        (0.25, 2, "2.00"),
        (1 / 3, 1, "1.00000000"),
        (1e-7, 0, "0.0000000"),
        (9e-8, 0, "0.00E+00"),
        (1e7, 1e8, "100000000"),
        (2e7, 1e8, "1.00E+08"),
        (1, 100000001, "100000001"),
        (1e-9, 10, "1.00E+01"),
    ],
)
def test_projected_numeric_labels_follow_the_live_major_interval(step, example, label):
    from matplotlib.figure import Figure
    from matplotlib.ticker import FixedLocator, MultipleLocator

    from tavotto.engine.chartplanetext import NumericScaleLabels

    axis = Figure().subplots().xaxis
    formatter = NumericScaleLabels()
    axis.set_major_formatter(formatter)
    axis.set_major_locator(MultipleLocator(step))
    assert formatter.format_ticks([example, example + step])[0] == label
    axis.set_major_locator(FixedLocator([1.25, 2.25]))
    assert formatter.format_ticks([1.25, 2.25]) == ["1.25", "2.25"]


def test_show_category_subdivisions_grows_only_the_verified_layer_record():
    raw = (FIXTURES / "3Dgradbars.opju").read_bytes()
    gid = "axes_0.xticks"

    def layer(data):
        fields = {}
        source, chart, patches, _ = originchart.import_page(data, ENGINE, fields=fields)
        (start, end), at, encoding = fields[gid, "minor_step"]
        assert encoding == "subdivisions"
        assert opju.record_frame(data, start)[1] == end
        size = list(opju.sparse_tokens(data[start:end]))[-1][3]
        return source, chart, patches, fields, end - start, at, opju.sparse(data, start, size)

    source, model, base, fields, size, at, before = layer(raw)
    assert before[at] == 0
    edits = [
        dict(gid=gid, prop=k, value=v)
        for k, v in dict(
            minor_visible=True,
            minor_step=0.25,
            minor_length=12,
            minor_mark_color="#D42330",
            minor_width=2.4,
        ).items()
    ]
    saved = originwrite.prepare(raw, fields, {}, base, base + edits)
    _, chart, cold, _, new_size, _, after = layer(saved)
    assert new_size > size
    before[at] = 3
    assert after == before
    assert chart == model
    assert all(patch in cold for patch in edits)
    view = list(map(float, ET.fromstring(source).get("viewBox").split()))
    result = svgchart.scaffold_fragment(
        model["model"],
        dict(view_box=view, w_pt=view[2], h_pt=view[3]),
        patches=cold,
        legend=model["binding"].get("legend", []),
        render_profile=chartprofile.NATIVE_PROFILE,
    )
    row = next(e for e in result["manifest"]["elements"] if e["gid"] == gid)
    values = {f["prop"]: f["value"] for f in row["editable"]}
    assert values["minor_visible"] is True and values["minor_step"] == 0.25
    marks = ET.fromstring(result["fragment"]).find(".//*[@id='axes_0.artists_0-ticks']")
    painted = [p for p in marks if "stroke: #d42330" in p.get("style")]
    assert len(painted) == 28
    assert all("stroke-width: 2.4" in p.get("style") for p in painted)


def test_waterfall_rotated_below_the_floor_keeps_the_ordinate_on_the_first_depth_plane():
    raw = (FIXTURES / "3DXRDBW.opju").read_bytes()
    source, chart, edits, _ = originchart.import_page(raw, ENGINE)
    view = list(map(float, ET.fromstring(source).get("viewBox").split()))
    edits.extend(
        dict(gid="axes_0", prop=k, value=v) for k, v in dict(azim=45, elev=-55, roll=105).items()
    )
    result = svgchart.scaffold_fragment(
        chart["model"],
        dict(view_box=view, w_pt=view[2], h_pt=view[3]),
        patches=edits,
        legend=chart["binding"].get("legend", []),
        render_profile=chartprofile.NATIVE_PROFILE,
    )
    lines = ET.fromstring(result["fragment"]).find(".//*[@id='axes_0.artists_0-axes']")
    # Viewer Copy Page, sampled halfway between the projected endpoints.
    ordinate = np.array(re.findall(r"[-+]?[\d.]+", lines[2].get("d")), float).reshape(2, 2)
    assert np.linalg.norm(ordinate.mean(0) - [345.57, 162.48]) < 0.75


def test_waterfall_visibility_does_not_flatten_independent_edge_arms():
    from tavotto.engine import originspatialtitles as titles

    def values(record):
        mask, flags = record
        return mask.to_bytes(12, "little"), opju.encode_varint(flags)

    def read(near, far):
        return titles._waterfall_edges(None, near, far, values, 3 << 16)

    assert read(None, None) == ["both", "none"]
    assert read((2, 0), None) == ["line", "none"]
    assert read(None, (2 | titles._ARM_MASK, 0)) == ["both", "line"]
    assert read((titles._ARM_MASK, 0), None) is None
    assert read(None, (2 | titles._ARM_MASK, 1 << 26)) is None
    # 不认识的一项只提示，线和标签的开关照读。
    with opju.track_unread() as unread:
        assert read((1 << 92, 0), None) == ["both", "none"]
    assert unread == ["axis_format"]


def test_automatic_end_letters_take_their_curve_colour_and_follow_its_edits():
    source, chart, patches, _ = originchart.import_page(
        (FIXTURES / "3DXRD.opju").read_bytes(), ENGINE
    )
    model = chart["model"]
    view = list(map(float, ET.fromstring(source).get("viewBox").split()))
    frame = dict(view_box=view, w_pt=view[2], h_pt=view[3])

    def render(extra):
        result = svgchart.scaffold_fragment(
            model, frame, patches=patches + extra, render_profile=chartprofile.NATIVE_PROFILE
        )
        elements = result["manifest"]["elements"]
        values = {e["gid"]: {f["prop"]: f.get("value") for f in e["editable"]} for e in elements}
        return elements, values

    elements, values = render([])
    lines = [e["gid"] for e in elements if e["role"] == "line"]
    letters = [e["gid"] for e in elements if values[e["gid"]].get("text") in ("B", "C")]
    assert [values[g]["color"] for g in letters] == ["#000082", "#0000c1"]
    _, edited = render([dict(gid=lines[0], prop="color", value="#e6195a")])
    assert [edited[g]["color"] for g in letters] == ["#e6195a", "#0000c1"]
    # One label pen: an explicit letter colour applies to the whole group.
    _, edited = render([dict(gid=letters[0], prop="color", value="#1f4ec8")])
    assert [edited[g]["color"] for g in letters] == ["#1f4ec8", "#1f4ec8"]


def test_saved_floor_band_names_with_one_literal_colour_replay_unchanged():
    """Panels saved before automatic ink have one group colour and no curve link."""
    source, chart, patches, _ = originchart.import_page(
        (FIXTURES / "3DXRD.opju").read_bytes(), ENGINE
    )
    model = chart["model"]
    group = model["axes"][0]["band_end_labels"]
    group["color"] = "#FF0000"
    for item in group["items"]:
        del item["ink_series"]
    from tavotto.engine import chartmodel

    model["data_digest"] = chartmodel.digest_of(model["dataset"])
    view = list(map(float, ET.fromstring(source).get("viewBox").split()))
    result = svgchart.scaffold_fragment(
        model,
        dict(view_box=view, w_pt=view[2], h_pt=view[3]),
        patches=patches,
        render_profile=chartprofile.NATIVE_PROFILE,
    )
    colours = [
        field["value"]
        for element in result["manifest"]["elements"]
        for field in element["editable"]
        if field["prop"] == "color" and element["gid"].startswith("axes_0.texts_")
    ]
    assert colours.count("#ff0000") == len(group["items"])


@pytest.mark.parametrize("name, page", [("3DConLine", "Graph2"), ("3DBar2Plane", "Graph1")])
def test_every_unfilled_floor_edge_is_drawn_in_frame_ink(name, page):
    source, chart, patches, _ = originchart.import_page(
        (FIXTURES / f"{name}.opju").read_bytes(), ENGINE, page=page
    )
    box = list(map(float, ET.fromstring(source).get("viewBox").split()))

    def strokes(former_looks=()):
        fragment = svgchart.scaffold_fragment(
            chart["model"],
            dict(view_box=box, w_pt=box[2], h_pt=box[3]),
            patches=patches,
            legend=chart["binding"]["legend"],
            render_profile=chartprofile.NATIVE_PROFILE,
            former_looks=former_looks,
        )["fragment"]
        guides = ET.fromstring(fragment).find(".//*[@id='axes_0.artists_0']")
        for path in guides.iter():
            style = path.get("style", "").replace(" ", "")
            if path.get("d") and "stroke:#" in style:
                xy = np.array(re.findall(r"[-.0-9]+", path.get("d")), float).reshape(-1, 2)
                yield re.search(r"stroke:(#\w+)", style)[1], "fill:none" in style, xy

    # The earlier drawing closed the floor with one grey quadrilateral.
    ((_, _, floor),) = [s for s in strokes(["bare_floor"]) if s[0] == "#666666" and s[1]]
    frame = [xy for ink, _, xy in strokes() if ink == "#000000"]
    for edge in zip(floor[:4], np.roll(floor[:4], -1, axis=0), strict=True):
        assert any(
            all(np.linalg.norm(xy - end, axis=1).min() < 0.5 for end in edge) for xy in frame
        ), edge


def _stored_size(element):
    fields = element["editable"]
    field = next(f for f in fields if f["prop"] == "fontsize")
    return field["value"]


def _title_sizes(svg):
    pattern = r"font-size: ([0-9.]+)px[^>]*>(2θ[^<]*|Intensity \(a\.u\.\)|Z)</text>"
    return {text[:2]: float(size) for size, text in re.findall(pattern, svg)}


def test_screen_facing_3d_titles_print_at_the_size_the_camera_gives_them(project):
    client, _ = project
    raw = (Path(__file__).parent / "fixtures/origin/originlab/3DXRDBW.opju").read_bytes()
    response = client.post("/api/assets/import?name=xrd.opju&page=Graph1", data=raw)
    assert response.status_code == 201, response.get_json()
    asset, imported = response.get_json()["id"], response.get_json()["imported_chart"]
    chart = imported["chart"]
    hot = _render(client, chart, imported["overrides"], file=asset)
    # Origin prints these 22 pt titles at about 0.85 of that; so does the camera.
    sizes = _title_sizes(hot["svg"])
    assert sizes == pytest.approx({"2θ": 22 * 0.909, "In": 22 * 0.833, "Z": 22 * 0.889}, rel=0.002)
    titles = [e for e in hot["manifest"]["elements"] if e["gid"].startswith("axes_0.texts_")]
    assert [_stored_size(e) for e in titles] == [22] * 3
    saved = post_origin_copy(
        client, asset, imported, chart=chart, patches=imported["overrides"], render=hot
    )
    assert saved.status_code == 201, saved.get_json()


def test_floor_band_names_paint_from_far_to_near():
    """Each name whites out what is behind it, so the nearest one must print last."""
    source, chart, patches, _ = originchart.import_page(
        (FIXTURES / "3DXRD.opju").read_bytes(), ENGINE
    )
    view = list(map(float, ET.fromstring(source).get("viewBox").split()))

    def printed(former_looks=()):
        fragment = svgchart.scaffold_fragment(
            chart["model"],
            dict(view_box=view, w_pt=view[2], h_pt=view[3]),
            patches=patches,
            render_profile=chartprofile.NATIVE_PROFILE,
            former_looks=former_looks,
        )["fragment"]
        names = [t.text for t in ET.fromstring(fragment).findall(".//{*}text")]
        return [name for name in names if name in ("B", "O", "P", "U")]

    assert printed() == ["U", "P", "O", "B"]
    assert printed(("band_whiteout",)) == ["B", "O", "P", "U"]


@pytest.mark.parametrize(
    ("properties", "data", "style", "notes"),
    [
        # 取自 Origin 2027 改一项另存的样张：标志字 80800c 之后按属性顺序排。
        ((35, 82), "e0030131", dict(fontsize=24), []),
        ((34,), "01", dict(color="#000000"), []),
        ((82,), "0131", {}, []),
        ((82,), "023130", dict(divisor=10), []),
        ((82,), "03782a32", {}, ["axis_format"]),
        ((85, 86), "02", dict(format="%.2f"), []),
        ((37,), "b38ba5f306", {}, ["axis_format"]),
    ],
)
def test_one_edge_of_an_axis_can_keep_its_own_label_style(properties, data, style, notes):
    # 小数位的开关记在标志字最高位。
    flags = "80808c8008" if 85 in properties else "80800c"
    mask = sum(1 << k for k in (0, 1, *properties)).to_bytes(12, "little")
    with opju.track_unread() as unread:
        read = originspatialtitles._edge_labels(mask, bytes.fromhex(flags + data))
    if "color" in style:
        read["color"] = style["color"] = bool(read.get("color"))
    assert read == style
    assert list(unread) == notes


def test_label_settings_do_not_hide_the_screen_facing_rulers():
    def values(record):
        return record

    near = (sum(1 << k for k in (0, 1, 35, 82)).to_bytes(12, "little"), bytes.fromhex("80800c"))
    edges = originspatialtitles._waterfall_edges(None, near, None, values, 3 << 16)
    assert edges == ["both", "none"]


def test_an_unknown_property_is_named_without_dropping_the_ruler():
    near = (sum(1 << k for k in (0, 1, 120)).to_bytes(16, "little"), bytes.fromhex("80800c"))
    with opju.track_unread() as unread:
        edges = originspatialtitles._waterfall_edges(None, near, None, lambda r: r, 3 << 16)
    assert edges == ["both", "none"]
    assert unread == ["axis_format"]


def _axis_record(*properties, data=""):
    mask = sum(1 << k for k in properties).to_bytes(16, "little")
    return mask, bytes.fromhex(data)


def test_an_unknown_property_on_a_floor_axis_or_edge_is_named():
    edge = _axis_record(0, 1, 120, data="80800c")
    with opju.track_unread() as unread:
        floor = originspatialtitles._floor_dimension(
            _axis_record(120, data="00"), (edge, None), lambda r: r, 3 << 16, 7
        )
    assert floor[1] == 7 and len(floor[0]) == 2
    assert unread == ["axis_format", "axis_format"]


def test_an_unknown_property_on_a_section_axis_is_named():
    with opju.track_unread() as unread:
        read = originspatialtitles._section_grid_axis(
            "x", _axis_record(120, data="00"), b"", object(), lambda r: r
        )
    assert read is not None
    assert unread == ["axis_format"]


def test_an_unknown_property_on_a_plane_axis_is_named():
    with opju.track_unread() as unread:
        read = originspatialtitles._plane_axis(
            _axis_record(0, 1, 120, data="808004"), lambda r: r, 3 << 16, 0, 500, 0, 0
        )
    assert read["line"] and not read["labels"]
    assert unread == ["axis_format"]
