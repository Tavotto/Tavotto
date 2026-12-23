"""Compare worksheet-bound waterfall geometry with Origin Viewer's Copy Page vectors."""

import hashlib
import json
import math
import re
import struct
import xml.etree.ElementTree as ET
from itertools import groupby
from pathlib import Path

import pytest

from tavotto.engine import (
    opju,
    originchart,
    origincolumns,
    originwaterfall,
    originworksheet,
    originwrite,
)

FIXTURES = Path(__file__).parent / "fixtures" / "origin" / "originlab"
ENGINE = dict(tavotto="test", matplotlib="test", numpy="test")


def _main(raw):
    (graph,), ids, records = opju.read_graphs(raw)
    _, _, layers, stop = graph
    first = layers[0]
    end = layers[1] if len(layers) > 1 else stop
    first_plot = next(opju.plot_headers(raw, first, end))[1]
    return first, end, first_plot, ids, records


def _worksheet_control(raw, mode, inset):
    start, _, first_plot, _, records = _main(raw)
    rec = records["Book1_C"]
    if mode == "Cell":
        row, value = (1100, 48000) if inset else (250, 940)
        extent, replacement = originworksheet._rewrite_column(raw, rec, {row: value})
    elif mode == "Depth":
        extent, _ = opju.worksheet_label_packet(raw, rec.labels)
        old, new = (b"0.01", b"0.03") if inset else (b"602", b"601")
        packet = raw[slice(*extent)]
        assert packet.count(old) == 1
        replacement = packet.replace(old, new)
    else:
        assert mode == "Skew"
        (end,) = (
            end
            for h, _, end in opju.framed_prefixes(raw, start, first_plot, 104)
            if bytes(h[70:73]) == b"&0\0" and h[2] == 6
        )
        size, pos = opju.varint(raw, end + 2)
        extent = pos, pos + size
        packet = raw[slice(*extent)]
        assert packet.count(b"-31.97,-89.77") == 1
        replacement = packet.replace(b"-31.97,-89.77", b"-19.17,-44.13")
    return originwrite._assemble(raw, {extent: replacement})


@pytest.mark.parametrize("sample", ["waterfallcolorfill", "waterfallinset"])
@pytest.mark.parametrize("mode", ["Source", "Cell", "Depth", "Skew"])
def test_projected_worksheet_rows_and_floors_match_origin_viewer(sample, mode):
    raw = (FIXTURES / f"{sample}.opju").read_bytes()
    if mode != "Source":
        raw = _worksheet_control(raw, mode, inset=sample == "waterfallinset")
    first, end, first_plot, ids, records = _main(raw)
    layer = opju.sparse(raw, first, 190)
    projection = originwaterfall.read(raw, opju.record_end(raw, first), first_plot)
    left, top, right, bottom = struct.unpack_from("<4H", layer, 113)
    xlo, xhi = struct.unpack_from("<2d", layer, 15)
    ylo, yhi = struct.unpack_from("<2d", layer, 58)
    curves, columns = origincolumns.read_curves(
        raw, opju.plot_headers(raw, first, end), ids, records
    )
    oracle = json.loads((FIXTURES / "waterfall-viewer.json").read_text(encoding="utf-8"))
    expected = oracle[sample][mode]["planes"]

    # These two templates bind depth to the numeric Long Name of each Y column.
    # One control moves C onto E's plane. The intervening D is painted first.
    def depth(curve):
        return float(opju.worksheet_labels(raw, records[curve[2]].labels)[1])

    ordered = sorted(curves, key=depth)
    assert [y for _, _, y, _, _ in ordered] == list(expected)
    for curve in ordered:
        _, x, y, first_row, last_row = curve
        xs = columns[x][first_row:last_row]
        ys = columns[y][first_row:last_row]
        dx, dy = projection.plane_offset(depth(curve))
        floor = bottom - dy * (bottom - top)
        assert math.floor(floor + 0.5) == expected[y]["floor"]
        # Viewer emits integral 1/600-inch page coordinates, coalescing only
        # consecutive equal vertices. Hash both coordinates in worksheet order.
        points = (
            (
                math.floor(
                    left + (xv - xlo) / (xhi - xlo) * (right - left) + dx * (right - left) + 0.5
                ),
                math.floor(
                    bottom - (yv - ylo) / (yhi - ylo) * (bottom - top) - dy * (bottom - top) + 0.5
                ),
            )
            for xv, yv in zip(xs, ys, strict=True)
        )
        path = b"".join(struct.pack("<hh", *vertex) for vertex, _ in groupby(points))
        assert len(path) // 4 == expected[y]["vertices"]
        assert hashlib.sha256(path).hexdigest() == expected[y]["sha256"]


def test_plain_waterfall_lines_do_not_silently_open_as_a_flat_chart():
    raw = (FIXTURES / "waterfallcolorfill.opju").read_bytes()
    start, end, _, _, _ = _main(raw)
    changes = {}
    for header, pos, finish in opju.plot_headers(raw, start, end):
        record = bytearray(raw[pos:finish])
        for offset, value in ((28, b"\0"), (6, bytes([header[6] & ~48])), (362, b"\1\0\0\0")):
            originwrite._replace_sparse(record, offset, value, allow_resize=True)
        frame = opju.record_frame(raw, pos)
        changes[frame] = b"\x80" + opju.encode_varint(len(record)) + record
    control = originwrite._assemble(raw, changes)
    with pytest.raises(opju.OriginFormatError, match="projected depth axis"):
        originchart.import_page(control, ENGINE)


def test_inset_uses_its_own_cartesian_coordinates():
    raw = (FIXTURES / "waterfallinset.opju").read_bytes()
    (page, header, (parent, child), stop), *project = originchart.select_page(raw, None)
    _, chart, _, omissions = originchart.import_selected_page(
        raw, ((page, header, [child], stop), *project), ENGINE
    )
    assert not omissions
    assert [(s["x"], s["y"]) for s in chart["model"]["series"]] == [("Book1_A@3", "Book1_B@3")]
    assert parent < child


def test_invalid_waterfall_offset_is_not_a_cartesian_fallback():
    raw = (FIXTURES / "waterfallcolorfill.opju").read_bytes()
    assert raw.count(b"-31.97,-89.77") == 1
    raw = raw.replace(b"-31.97,-89.77", b"-31.97,NAN.77")
    with pytest.raises(opju.OriginFormatError, match="offset pair"):
        originchart.import_page(raw, ENGINE)


@pytest.mark.parametrize("mode", ["Source", "Cell", "Depth", "Skew"])
def test_common_canvas_projects_each_stroke_and_fill_in_depth_order(mode):
    from tavotto.engine import chartprofile, svgchart

    raw = (FIXTURES / "waterfallinset.opju").read_bytes()
    if mode != "Source":
        raw = _worksheet_control(raw, mode, inset=True)
    source, chart, edits, _ = originchart.import_page(raw, ENGINE)
    model = chart["model"]
    _, _, width, height = view = list(map(float, ET.fromstring(source).get("viewBox").split()))
    result = svgchart.scaffold_fragment(
        model,
        dict(view_box=view, w_pt=width, h_pt=height),
        patches=edits,
        render_profile=chartprofile.NATIVE_PROFILE,
    )
    assert_viewer_planes(model, result["fragment"], mode)


def assert_viewer_planes(model, svg, mode):
    root = ET.fromstring(svg)
    reference = json.loads((FIXTURES / "waterfall-viewer.json").read_text(encoding="utf-8"))
    ordered = reference["waterfallinset"][mode]["planes"]
    columns = [
        s["y"] for s in model["series"] if s["axes"] == "layer1_axis" and s["kind"] == "line"
    ]
    roles = []
    for g in root.findall(".//{*}g"):
        match = re.fullmatch(r"axes_0\.(lines|fill)_([0-5])", g.get("id", ""))
        if not match:
            continue
        kind, index = match.groups()
        column = columns[int(index)]
        roles.append((column, kind))
        xy = iter(map(float, re.findall(r"[-+]?\d+(?:\.\d+)?", g.find("{*}path").get("d"))))
        coords = list(zip(xy, xy, strict=True))
        points = coords[1:6002] if kind == "fill" else coords
        assert len(points) == 6001
        expected = ordered[column]
        if kind == "fill":
            assert math.floor(coords[0][1] / 0.12 + 0.5) == expected["floor"]
        rounded = (tuple(math.floor(v / 0.12 + 0.5) for v in pt) for pt in points)
        vertices = b"".join(struct.pack("<hh", *pt) for pt, _ in groupby(rounded))
        assert hashlib.sha256(vertices).hexdigest() == expected["sha256"]
    assert roles == [(col, kind) for col in ordered for kind in ("fill", "lines")]


def test_plotted_views_share_their_column_depth_but_keep_the_other_header():
    from tavotto.engine import chartmodel

    model = {
        "axes": [{"id": "a", "depth_projection": {"source": "label"}}],
        "series": [{"axes": "a", "y": "slice"}, {"axes": "a", "y": "slice"}],
        "column_views": {"slice": {"column": "Y", "start": 3}},
        "column_metadata": {"Y": {"label": "1", "unit": "m"}, "slice": {"label": "1"}},
    }
    assert chartmodel.edited_depth_headers(model, {"Y": {"label": "2.50"}}) == {
        "Y": {"label": "2.50", "unit": "m"},
        "slice": {"label": "2.50"},
    }
    with pytest.raises(chartmodel.ChartModelError):
        chartmodel.edited_depth_headers(model, {"Y": {"unit": "5"}})
    assert model["column_metadata"]["Y"]["label"] == "1"


def assert_viewer_intervals(svg, mode):
    oracle = json.loads((FIXTURES / "waterfall-interval-viewer.json").read_text(encoding="utf-8"))
    planes = oracle[mode]["planes"]
    root = ET.fromstring(svg)
    assert [
        node.text
        for group in root.findall(".//{*}g")
        if re.fullmatch(r"axes_1.yticklabels_\d+", group.get("id", ""))
        for node in group.findall(".//{*}text")
    ] == oracle[mode]["colorbar_labels"]
    groups = [
        g for g in root.iter() if re.fullmatch(r"axes_0\.(fill|collections)_[0-5]", g.get("id", ""))
    ]
    assert len(groups) == 2 * len(planes)
    for index, group in enumerate(groups):
        outline = index % 2
        kind = "outline" if outline else "fill"
        paths = group.findall(".//{*}path")
        assert len(paths) == 511 + outline
        digest = hashlib.sha256()
        for path in paths:
            style = dict(field.split(": ") for field in path.attrib["style"].split("; "))
            rgb = bytes.fromhex(style["stroke" if outline else "fill"][1:])
            numbers = iter(
                map(
                    float,
                    re.findall(r"[-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?", path.attrib["d"]),
                )
            )
            xy = list(zip(numbers, numbers, strict=True))
            if not outline:
                assert path.attrib["d"].rstrip().lower().endswith("z")
                if len(xy) == 5:
                    assert xy.pop() == xy[0]
                assert len(xy) == 4
            digest.update(rgb + bytes([len(xy)]))
            for point in xy:
                digest.update(struct.pack("<hh", *(math.floor(v / 0.12 + 0.5) for v in point)))
        assert digest.hexdigest() == planes[index // 2][kind]


@pytest.mark.parametrize("mode", ["Source", "Cell", "Depth", "Skew"])
def test_common_canvas_colour_and_vertices_follow_each_worksheet_interval(mode):
    from tavotto.engine import chartprofile, chartrecipe, figureverify, svgchart

    raw = (FIXTURES / "waterfallcolorfill.opju").read_bytes()
    if mode != "Source":
        raw = _worksheet_control(raw, mode, inset=False)
    source, chart, edits, _ = originchart.import_page(raw, ENGINE)
    model = chart["model"]
    _, _, width, height = view = list(map(float, ET.fromstring(source).get("viewBox").split()))
    result = svgchart.scaffold_fragment(
        model,
        dict(view_box=view, w_pt=width, h_pt=height),
        patches=edits,
        render_profile=chartprofile.NATIVE_PROFILE,
    )
    assert_viewer_intervals(result["fragment"], mode)
    expected = chartrecipe.chart_fingerprints(model, result["roles"])
    assert len(expected) == 9
    checks = figureverify.data_matches_expected(result["manifest"], expected)
    assert checks and all(check.verdict == figureverify.VERIFIED for check in checks)


@pytest.mark.parametrize("removed", ["all", "xy", "yz", "xz", "all_removed"])
def test_projected_grid_planes_match_independently_reopened_origin_pages(removed):
    from tavotto.engine import chartprofile, svgchart

    raw = (FIXTURES / "waterfallcolorfill.opju").read_bytes()
    start, end, plot, _, _ = _main(raw)
    groups = originwaterfall.axis_frames(raw, plot, end)
    inks = ("b12345", "23c145", "2356e1")
    changes = {}
    for frames, ink in zip(groups, inks, strict=True):
        frame, a, b = frames[1]
        rec = bytearray(raw[a:b])
        originwrite._replace_sparse(rec, 362, bytes.fromhex(ink + "01"), allow_resize=True)
        changes[frame, b] = b"\x80" + opju.encode_varint(len(rec)) + rec
    field = opju.record_end(raw, start) + 3
    length, a = opju.varint(raw, field)
    packet = raw[a : a + length]
    for plane, key in (("xy", "da"), ("yz", "dc"), ("xz", "de")):
        if removed in (plane, "all_removed"):
            entry = bytes.fromhex(key + "020107")
            assert packet.count(entry) == 1
            packet = packet.replace(entry, b"")
    changes[field, a + length] = opju.encode_varint(len(packet)) + packet
    source, chart, edits, _ = originchart.import_page(originwrite._assemble(raw, changes), ENGINE)
    _, _, width, height = view = list(map(float, ET.fromstring(source).get("viewBox").split()))
    result = svgchart.scaffold_fragment(
        chart["model"],
        dict(view_box=view, w_pt=width, h_pt=height),
        patches=edits,
        render_profile=chartprofile.NATIVE_PROFILE,
    )
    oracle = json.loads((FIXTURES / "waterfall-interval-viewer.json").read_text(encoding="utf-8"))
    paths = ET.fromstring(result["fragment"]).findall(".//{*}path")
    for ink in inks:
        lines = []
        for path in paths:
            if "stroke: #" + ink not in path.get("style", ""):
                continue
            for segment in path.attrib["d"].split("M")[1:]:
                values = iter(map(float, re.findall(r"[-+\d.]+", segment)))
                xy = list(zip(values, values, strict=True))
                assert len(xy) == 2
                lines.append(sorted(tuple(math.floor(v / 0.12 + 0.5) for v in p) for p in xy))
        packed = b"".join(struct.pack("<hh", *p) for line in sorted(lines) for p in line)
        assert [len(lines), hashlib.sha256(packed).hexdigest()] == oracle["grid_controls"][removed][
            "grids"
        ][ink]


@pytest.mark.parametrize(
    ("name", "expected"),
    [("waterfallcolorfill", "−30.00"), ("ColormapLine", "-1.000")],
)
def test_native_page_minus_sign_switch_changes_the_colour_scale_labels(name, expected):
    from tavotto.engine import chartprofile, svgchart

    raw = (FIXTURES / (name + ".opju")).read_bytes()
    _, start, _ = next(window for window in opju._windows(raw) if window[2] == "Graph1")
    frame, end = opju.record_frame(raw, start)
    record = bytearray(raw[start:end])
    old = opju.sparse(record, 0, 177)[176]
    originwrite._replace_sparse(record, 176, bytes([old ^ 32]), allow_resize=True)
    control = originwrite._assemble(
        raw, {(frame, end): b"\x80" + opju.encode_varint(len(record)) + record}
    )
    source, chart, edits, _ = originchart.import_page(control, ENGINE)
    _, _, w, h = view = list(map(float, ET.fromstring(source).get("viewBox").split()))
    rendered = svgchart.scaffold_fragment(
        chart["model"],
        dict(view_box=view, w_pt=w, h_pt=h),
        patches=edits,
        render_profile=chartprofile.NATIVE_PROFILE,
    )
    label = ET.fromstring(rendered["fragment"]).find(".//*[@id='axes_1.yticklabels_0']/{*}text")
    assert label.text == expected
