"""Compare actual OriginPro projects with the public source data and the visible graph."""

from __future__ import annotations

import csv
import io
import math
import statistics
import struct
from functools import partial
from pathlib import Path
from statistics import linear_regression, mean, stdev

import pytest

from support.originbins import manual_bins
from tavotto.engine import (
    chartbars,
    chartmodel,
    chartstacks,
    opju,
    originaxisstyle,
    originbox,
    originboxstorage,
    origincategories,
    originchart,
    origincolumns,
    originembedded,
    origingroupmatrix,
    origingroupstyle,
    originmatrix,
    originpack,
    originpolygon,
    originprofiles,
    originreplay,
    originstrings,
    origintext,
    originworksheet,
    originwrite,
)

FIXTURES = Path(__file__).parent / "fixtures" / "origin"
ENGINE = {"tavotto": "test", "matplotlib": "test", "numpy": "test"}


# ``refused`` holds samples with pages that must not open; their own tests say which.
@pytest.mark.usefixtures("point_density_reader")
@pytest.mark.parametrize(
    "path",
    sorted(p for p in FIXTURES.rglob("*.opju") if p.parent.name != "refused"),
    ids=lambda path: path.name,
)
def test_imported_pages_bind_existing_scene_nodes_and_replay(path):
    """Check every named page against the emitted SVG, including legend regions."""
    import hashlib
    import xml.etree.ElementTree as ET

    from tavotto import svgscene

    # These bin automatically as saved and are refused; bind their hand-set copies.
    automatic = ("CornerHist", "CornerHist-stored-counts", "raincloud")
    raw = manual_bins(path.stem) if path.stem in automatic else path.read_bytes()
    pages = originchart._project_pages(raw)
    assert pages
    for name, selected in pages.items():
        imported = originchart.import_page(raw, ENGINE, page=name, fields={}, layout={})
        source, state, _, _ = imported
        nodes = svgscene.build_node_index(ET.fromstring(source))
        chartmodel.verify_scene(state["binding"], hashlib.sha256(source).hexdigest(), set(nodes))
        chartmodel.validate_model(state["model"])
        options = originreplay.archive_options(state, state["model"])
        replay = originchart.import_view(raw, selected, ENGINE, fields={}, layout={}, **options)
        assert replay == imported, name


@pytest.mark.parametrize("name", ["Gantt", "arrow", "raincloud"])
def test_exchanged_axes_keep_both_bound_pens_without_a_layer_frame(name):
    raw = (
        manual_bins(name)
        if name == "raincloud"
        else (FIXTURES / "originlab" / f"{name}.opju").read_bytes()
    )
    _, current, _, _ = originchart.import_page(raw, ENGINE)
    archived = originchart.import_page(raw, ENGINE, native_frame=False)
    _, state, _, _ = archived
    expected = current["model"]["axes"][0].copy()
    del expected["frame_stroke"]
    assert state["model"]["axes"] == [expected]
    options = originreplay.archive_options(state, state["model"])
    assert originchart.import_page(raw, ENGINE, fields={}, layout={}, **options) == archived


@pytest.mark.parametrize(
    "short", [b"\n\x80\x03\xa7\x02x", b"\n\x80\x02\xa7\xff"], ids=["literal", "repeat"]
)
def test_layer_readers_share_one_decode_without_sharing_mutable_headers(monkeypatch, short):
    # Both short packets decode 42 bytes. Neither the next packet's separator
    # nor cache padding can finish the truncated run.
    raw = short + b"\n\x80\x02\xbf\xbf"
    decode = opju.sparse
    calls = []

    def observe(*args, **kwargs):
        calls.append(1)
        return decode(*args, **kwargs)

    monkeypatch.setattr(opju, "sparse", observe)
    read = opju.layer_prefixes(raw, 0, len(raw))
    ((header, start, end),) = read(raw, 0, len(raw), 105)
    assert (start, end) == (len(short) + 3, len(raw))
    header[0] = 1
    assert list(read(raw, 1, end, 42)) == [
        (bytes(42), 3, len(short)),
        (bytes(42), start, end),
    ]
    assert list(read(raw, 0, end, 43)) == [(bytes(43), start, end)]
    assert not list(read(raw, 2, end - 1, 42))  # Neither frame is fully inside.
    assert len(calls) == 2
    assert list(read(raw[:-1] + b"\x80", 0, end, 105)) == []


def test_large_layers_keep_the_last_record_and_mutable_inputs_stay_live(monkeypatch):
    packet = b"\n\x80\x02\xbf\xbf"
    raw = packet * 3
    monkeypatch.setattr(opju, "_LAYER_HEADER_LIMIT", 1)
    read = opju.layer_prefixes(raw, 0, len(raw))
    assert [end for _, _, end in read(raw, 0, len(raw), 85)] == [5, 10, 15]
    editable = bytearray(packet)
    read = opju.layer_prefixes(editable, 0, len(editable))
    assert list(read(editable, 0, len(editable), 85))
    editable[-1] = 0
    assert not list(read(editable, 0, len(editable), 85))


def test_packet_markers_only_follow_a_separator_even_at_the_start_of_a_range():
    # The marker belongs to the slice. Its separator can be one byte outside.
    packet = b"\x80\x01\x80"
    assert not list(opju.framed_prefixes(packet, 0, len(packet), 3))
    for byte in range(256):
        raw = bytes([byte]) + packet
        expected = [(bytes(3), 3, 4)] if byte in (0, 10) else []
        assert list(opju.framed_prefixes(raw, 1, len(raw), 3)) == expected


def test_new_origin_page_hashes_its_dataset_once(monkeypatch):
    digest = chartmodel.digest_of
    datasets = []

    def observe(value):
        if isinstance(value, dict) and "columns" in value:
            datasets.append(value["columns"])
        return digest(value)

    monkeypatch.setattr(chartmodel, "digest_of", observe)
    _, state, _, _ = originchart.import_page((FIXTURES / "iris.opju").read_bytes(), ENGINE)
    model = state["model"]
    assert len(datasets) == 1 and datasets[0] is model["dataset"]["columns"]
    chartmodel.validate_model(model)
    assert len(datasets) == 2  # A subsequent read must independently verify the stored digest.


def test_distribution_box_overlay_owns_two_layers_bound_to_the_same_worksheet():
    raw = (FIXTURES / "originlab/DistBoxData.opju").read_bytes()
    (page, _, starts, stop), ids, records, _ = originchart.select_page(raw, None)
    assert page == "Graph1" and len(starts) == 2
    for index, (start, end) in enumerate(zip(starts, [starts[1], stop], strict=True)):
        layer = opju.sparse(raw[start : opju.record_end(raw, start)], 0, 173)
        assert opju.layer_bounds(layer) == (921, 421, 5667, 4304)
        assert (layer[103], opju.uint16(layer, 171)) == [(0, 0), (6, 1)][index]
        assert struct.unpack_from("<2d", layer, 15) == [(0.0, 4.5), (0.3, 4.8)][index]
        series = [
            opju.plot_columns(header, ids)[2:]
            for header, _, _ in opju.plot_headers(raw, start, end)
        ]
        assert series == [(f"Book1_{c}", 0, 87) for c in "ABCD"]
        assert all(records[key].labels.book == "Book1" for key, _, _ in series)
        settings = [
            obj
            for obj, _, _ in opju.framed_prefixes(raw, start, end, 77)
            if obj[70:77] == b"__BCO2\0"
        ]
        assert len(settings) == 1

    # A string in an unrelated record, or a property tree cut off at the
    # next page, cannot establish ownership for an unfamiliar header flag.
    start = starts[1]
    end = opju.record_end(raw, start)
    size, body = opju.varint(raw, end + 3)
    assert list(opju._layer_headers(raw, start, body + size)) == []
    damaged = bytearray(raw)
    damaged[body] = 0
    assert start not in opju._layer_headers(damaged, start, stop)


@pytest.mark.parametrize(("flag", "hidden_dim"), [(0x4F, "x"), (0x57, "y")])
def test_exchanged_layer_masks_the_dimension_shown_in_viewer(flag, hidden_dim):
    raw = bytearray((FIXTURES / "originlab/HorBox.opju").read_bytes())
    start = originchart.select_page(raw, "Graph2")[0][2][0]
    raw[start + 3] = flag
    _, state, _, _ = originchart.import_page(raw, ENGINE, page="Graph2")
    # 0x4F draws group labels A–E on the left. 0x57 draws 0–10 at the bottom.
    assert state["model"]["axes"][0]["hidden_scales"] == [hidden_dim]


def test_native_layer_bounds_preserve_large_positive_and_negative_coordinates():
    layer = bytearray(353)
    struct.pack_into("<4H", layer, 113, 65535, 65535, 16, 128)
    assert opju.layer_bounds(layer[:345]) == (65535, 65535, 16, 128)
    struct.pack_into("<4h", layer, 345, -1, -2, 1, 0)
    assert opju.layer_bounds(layer) == (-1, -65537, 65552, 128)
    with pytest.raises(opju.OriginFormatError, match="Incomplete native layer coordinates"):
        opju.layer_bounds(layer[:350])


@pytest.mark.parametrize(
    "filename", ["originlab/glStackedLineSymb.opju", "iris.opju", "originlab/pColormapLine.opju"]
)
def test_off_page_layer_decodes_both_words_of_each_device_coordinate(filename):

    raw = (FIXTURES / filename).read_bytes()
    _, page, (start,), _ = opju.read_graphs(raw)[0][0]
    end = opju.record_end(raw, start)
    layer = bytearray(raw[start:end])
    left, top, right, bottom = struct.unpack_from("<4h", opju.sparse(layer, 0, 121), 113)
    width, height = right - left, bottom - top
    unit = 72 / opju.uint16(page, 87)
    # Move the frame without changing its size, any data or the paper dimensions.
    bounds = struct.pack("<4h", -47, -67, width - 47, height - 67)
    originwrite._replace_sparse(layer, 113, bounds, allow_resize=True, prefix_size=3)
    originwrite._replace_sparse(
        layer, 345, struct.pack("<4h", -1, -1, 0, 0), allow_resize=True, prefix_size=3
    )
    frame = opju.record_frame(raw, start)
    moved = originwrite._assemble(raw, {frame: b"\x80" + opju.encode_varint(len(layer)) + layer})
    _, chart, _, _ = originchart.import_page(moved, ENGINE)
    assert chart["model"]["axes"][0]["rect"] == pytest.approx(
        [-47 * unit, -67 * unit, width * unit, height * unit]
    )


@pytest.mark.parametrize(
    ("first_code", "symbol", "pitches"),
    [
        (1, "/", (46, 66, 98)),
        (4, "\\", (46, 66, 98)),
        (7, "x", (46, 66, 98)),
        (10, "-", (33, 47, 70)),
        (13, "|", (33, 47, 70)),
        (16, "+", (33, 47, 70)),
    ],
)
def test_grouped_column_pattern_lists_match_viewer_strokes(first_code, symbol, pitches):

    raw = (FIXTURES / "originlab/2Ys_StackColLine.opju").read_bytes()
    fields = {}
    originchart.import_page(raw, ENGINE, fields=fields)
    # Each pair of worksheet series reads one native fill-pattern list entry.
    slots = [fields[(f"series:layer1_plot{i}", "hatch")][1][1] for i in (1, 3, 5)]
    data = originwrite.ProjectEdits(
        slots={slot: struct.pack("<I", first_code + i) for i, slot in enumerate(slots)}
    ).apply(raw)
    _, chart, _, omissions = originchart.import_page(data, ENGINE)
    assert not omissions
    series = chart["model"]["series"]
    for i, pitch in enumerate(pitches):
        owner, peer = series[2 * i : 2 * i + 2]
        pattern = symbol * (3 - i)
        assert peer["style_sources"]["hatch"] == owner["id"]
        assert owner["style"]["hatch"] == pattern
        # Origin Viewer's native vector records are in 1/600-inch page units.
        assert owner["style"]["hatch_spacing_pt"][pattern] == pytest.approx(72 * pitch / 600)


def test_time_explorer_keeps_the_date_range_label_and_source_control_captions():
    raw = (FIXTURES / "originlab/TimeSeriesExplorer.opju").read_bytes()
    (page, header, layers, stop), *project = originchart.select_page(raw, None)
    assert len(layers) == 2
    # The detail references the overview layer. The project also has an event-driven
    # range selector. Inspect each layer with its original shared worksheet IDs.
    for i, (start, end) in enumerate(zip(layers, [*layers[1:], stop], strict=True)):
        fields = {}
        _, chart, edits, omissions = originchart.import_selected_page(
            raw, ((page, header, [start], end), *project), ENGINE, fields=fields
        )
        assert chart["model"]["axes"][0]["background"] == {
            "color": "#D2D2D2",
            "alpha": 1 if i == 0 else 178 / 255,
        }
        assert "calendar_ticks" not in omissions
        assert chart["model"]["axes"][0]["calendar_ticks"]["x"] == {
            "unix_day": 2440587,
            "interval": "endpoints" if i == 0 else "month",
            "label": "iso_date" if i == 0 else "month_year",
            "midpoint": bool(i),
        }
        assert len(chart["model"]["dataset"]["columns"]["Book1_A"]) == 506
        if i == 0:
            # Independent Windows Viewer's EMF displays this yellow range behind the trace.
            (span,) = chart["model"]["axes"][0]["x_spans"]
            assert span == dict(
                left=(2846 - 820) / 10800,
                right=(4177 - 820) / 10800,
                facecolor="#FFFFA2",
                edgecolor="#000000",
                linewidth=0.5,
                fill_alpha=0.7,
                visible=True,
            )
            notes = chart["model"]["texts"]
            assert len(notes) == 7
            assert notes[-1]["text"] == "07/03/2015 - 10/01/2015"
            # The six controls are absent from Origin Viewer's exported EMF.
            # Its seventh text object is the ordinary, printable range caption.
            assert {
                edit["gid"]
                for edit in edits
                if edit["gid"].startswith("fig.texts_")
                and edit["prop"] == "visible"
                and edit["value"] is False
            } == {f"fig.texts_{index}" for index in range(6)}
            assert all(("text:" + note["id"], "text") in fields for note in notes)
            assert all(("text:" + note["id"], "visible") not in fields for note in notes[:-1])
            assert ("text:" + notes[-1]["id"], "visible") in fields
        else:
            assert "x_spans" not in chart["model"]["axes"][0]
    _, _, _, numeric_omissions = originchart.import_page(
        (FIXTURES / "iris.opju").read_bytes(), ENGINE
    )
    assert "calendar_ticks" not in numeric_omissions


@pytest.mark.parametrize(
    "count, positions",
    [
        (0, []),
        (1, [5]),
        (2, [4, 7]),
        (3, [2.5, 5, 7.5]),
        (4, [2, 4, 6, 8]),
        (5, [2.5, 4, 5.5, 7, 8.5]),
        (7, [1.25, 2.5, 3.75, 5, 6.25, 7.5, 8.75]),
        (8, list(range(2, 10))),
    ],
)
def test_log_minor_subdivisions_match_viewer_marks(count, positions):

    # Values read from the first decade of the native LogLog graph's EMF.
    assert chartmodel.decade_subdivisions(count) == positions


def test_iris_legend_position_follows_the_layer_anchor_when_cached_bounds_are_stale():

    raw = (FIXTURES / "iris.opju").read_bytes()
    layout = {}
    _, chart, _, _ = originchart.import_page(raw, ENGINE, layout=layout)
    source = chart["binding"]["legend"][0]["rect"]
    ax = chart["model"]["axes"][0]["rect"]
    start, end = layout["legend"].record
    frame, stop = opju.record_frame(raw, start)
    header = bytearray(raw[start:end])
    fx, fy = struct.unpack_from("<2d", opju.sparse(header, 0, 35), 19)
    originwrite._replace_sparse(
        header, 19, struct.pack("<2d", fx - 0.2, fy - 0.15), allow_resize=True
    )
    moved = originwrite._assemble(
        raw, {(frame, stop): b"\x80" + originwrite._varbytes(len(header)) + header}
    )
    _, updated, _, _ = originchart.import_page(moved, ENGINE)
    assert updated["model"] == chart["model"]
    assert updated["binding"]["legend"][0]["rect"] == pytest.approx(
        [source[0] - 0.2 * ax[2], source[1] - 0.15 * ax[3], *source[2:]]
    )


@pytest.mark.parametrize("attachment", [0, 1, 2, 32, 33, 34])
def test_note_anchor_uses_its_native_coordinate_system(attachment):
    from support.origin_note import with_note_anchor

    raw = (FIXTURES / "iris.opju").read_bytes()
    moved = with_note_anchor(raw, attachment, (0.2, 0.3))
    _, chart, edits, _ = originchart.import_page(moved, ENGINE)
    note = chart["model"]["texts"][0]
    # Independently measured in Origin Viewer's Graph1 coordinates (600 dpi).
    if attachment & 3 == 2:
        assert note["data_anchor"] == {"axes": "axis", "x": 0.2, "y": 0.3}
        assert [note["x"], note["y"]] == pytest.approx([0, -0.8 * 207 * 0.12])
        return
    if attachment & 1:
        left, top = 0.2 * 6432, 0.3 * 4923
    else:
        left, top = 1149 + 0.2 * 4389, 570 + 0.3 * 3533
    assert [note["x"], note["y"]] == pytest.approx([left * 0.12, (top + 0.8 * 207) * 0.12])
    assert all((e["gid"], e["prop"]) != ("fig.texts_0", "pos_frac") for e in edits)


def test_iris_uses_the_plotted_columns_and_origin_fit_bounds():
    raw = (FIXTURES / "iris.opju").read_bytes()
    source, chart, _, omissions = originchart.import_page(raw, ENGINE)
    assert not omissions and b"r = 0.87" in source
    model = chart["model"]
    assert model["texts"][0]["text"] == "r = 0.87"
    cols = model["dataset"]["columns"]
    with (FIXTURES / "iris.csv").open(newline="") as f:
        rows = list(csv.DictReader(f))
    for series, group in zip(
        model["series"][:3], ("setosa", "versicolor", "virginica"), strict=True
    ):
        subset = [row for row in rows if row["species"] == group]
        for key, field in (("x", "sepal_length"), ("y", "petal_length")):
            assert cols[series[key]] == [float(row[field]) for row in subset]
    x = [float(row["sepal_length"]) for row in rows]
    y = [float(row["petal_length"]) for row in rows]
    slope, intercept = linear_regression(x, y)
    avg = mean(x)
    ss = sum((v - avg) ** 2 for v in x)
    n = len(x)
    residual = math.sqrt(
        sum((b - intercept - slope * a) ** 2 for a, b in zip(x, y, strict=True)) / (n - 2)
    )
    fit = model["series"][-1]
    band = next(s for s in model["series"] if s["kind"] == "band")
    assert fit["x"] == band["x"]
    for i, x0 in enumerate(cols[fit["x"]]):
        fitted = intercept + slope * x0
        # Two-sided 95% Student t, df = 148.
        dy = 1.976122493603363 * residual * math.sqrt(1 / n + (x0 - avg) ** 2 / ss)
        assert cols[fit["y"]][i] == pytest.approx(fitted, abs=1e-11)
        assert cols[band["y"]][i] == pytest.approx(fitted + dy, abs=1e-10)
        assert cols[band["y2"]][i] == pytest.approx(fitted - dy, abs=1e-10)


def test_integer_time_axis_and_two_distinct_confidence_bands():
    _, chart, _, _ = originchart.import_page((FIXTURES / "fmri.opju").read_bytes(), ENGINE)
    model = chart["model"]
    assert model["axes"][0]["xlabel"] == "Time point"
    assert model["axes"][0]["ylabel"] == "BOLD signal"
    bands = [s for s in model["series"] if s["kind"] == "band"]
    assert len(bands) == 2 and bands[0]["x"] == bands[1]["x"]
    assert model["dataset"]["columns"][bands[0]["x"]] == list(range(19))
    assert bands[0]["y2"] != bands[1]["y2"]
    assert [i["series"] for i in chart["binding"]["legend"][0]["entries"]] == ["plot3", "plot6"]


@pytest.mark.parametrize("axis,offset", [("x", 15), ("y", 58)])
@pytest.mark.parametrize("descending", [False, True])
@pytest.mark.parametrize("flag", [0, 8])
def test_native_direction_combines_endpoint_order_with_the_axis_flag(
    axis, offset, descending, flag
):

    raw = (FIXTURES / "iris.opju").read_bytes()
    graph, *_ = originchart.select_page(raw, None)
    start = graph[2][0]
    frame, end = opju.record_frame(raw, start)
    record = bytearray(raw[start:end])
    bounds = (9.0, 3.0) if descending else (3.0, 9.0)
    flags = opju.sparse(record, 0, offset + 31)[offset + 30]
    originwrite._replace_sparse(record, offset, struct.pack("<dd", *bounds), allow_resize=True)
    originwrite._replace_sparse(record, offset + 30, bytes([flags & ~8 | flag]), allow_resize=True)
    source = originwrite._assemble(
        raw, {(frame, end): b"\x80" + originwrite._varbytes(len(record)) + record}
    )
    if flag:
        # Origin mirrors the whole layer, which would move this page's other axis.
        with pytest.raises(opju.OriginFormatError, match="reversed layer"):
            originchart.import_page(source, ENGINE)
        return
    _, chart, _, _ = originchart.import_page(source, ENGINE)
    axes = chart["model"]["axes"][0]
    assert axes[axis + "lim"] == [3.0, 9.0]
    assert axes["invert_" + axis] == descending


@pytest.mark.parametrize("name,band", [("iris", "band4"), ("fmri", "band1")])
@pytest.mark.parametrize("invert_y", [False, True])
def test_native_band_uses_the_visible_directional_brush_and_preserves_the_other(
    name, band, invert_y
):

    raw = bytearray((FIXTURES / (name + ".opju")).read_bytes())
    fields = {}
    originchart.import_page(bytes(raw), ENGINE, fields=fields)
    owner = "series:" + band
    (start, end), _, _ = fields[owner, "facecolor"]
    # Separate native brushes. Opaque Viewer controls show the second colour when
    # the first curve is above its neighbour, and the first colour on a reversed Y axis.
    packet = raw[start:end]
    originwrite._replace_sparse(packet, 194, bytes.fromhex("01000000"))
    originwrite._replace_sparse(packet, 222, bytes.fromhex("02000000"))
    raw[start:end] = packet
    (a, z), offset, _ = fields["axes:axis", "ylim"]
    packet = raw[a:z]
    lo, hi = struct.unpack_from("<dd", opju.sparse(packet, 0, offset + 16), offset)
    if invert_y:
        originwrite._replace_sparse(packet, offset, struct.pack("<dd", hi, lo))
        raw[a:z] = packet
    raw = bytes(raw)
    _, chart, base, _ = originchart.import_page(raw, ENGINE, fields=fields)
    color = next(s["style"]["facecolor"] for s in chart["model"]["series"] if s["id"] == band)
    assert color == ("#FF0000" if invert_y else "#00FF00")

    patches = base + [{"gid": owner, "prop": "facecolor", "value": "#0088A6"}]
    saved = originwrite.prepare(raw, fields, {}, base, patches)
    rec = opju.sparse(saved[start:end], 0, 226)
    pair = (rec[194:198].hex(), rec[222:226].hex())
    assert pair == (("0088a601", "02000000") if invert_y else ("01000000", "0088a601"))
    assert saved[:start] == raw[:start] and saved[end:] == raw[end:]

    # A subsequent Y reversal keeps the visible colour while switching native brushes.
    patches = base + [
        {"gid": "axes:axis", "prop": "ylim", "value": [lo, hi] if invert_y else [hi, lo]}
    ]
    saved = originwrite.prepare(raw, fields, {}, base, patches)
    _, reopened, _, _ = originchart.import_page(saved, ENGINE)
    new_band = next(s for s in reopened["model"]["series"] if s["id"] == band)
    assert new_band["style"]["facecolor"] == color
    assert reopened["model"]["dataset"] == chart["model"]["dataset"]


@pytest.mark.parametrize("name,band", [("iris", "band4"), ("fmri", "band1")])
def test_fill_alpha_can_be_edited_independently_of_its_boundary_line(name, band):

    raw = (FIXTURES / (name + ".opju")).read_bytes()
    fields = {}
    _, chart, base, _ = originchart.import_page(raw, ENGINE, fields=fields)
    owner = "series:" + band
    original = next(s for s in chart["model"]["series"] if s["id"] == band)["style"]["alpha"]

    def save(source, value):
        return originwrite.prepare(
            source, fields, {}, base, base + [dict(gid=owner, prop="alpha", value=value)]
        )

    assert save(raw, original) == raw
    saved = save(raw, 0.6)
    _, reopened, _, _ = originchart.import_page(saved, ENGINE, fields=fields)
    before, after = chart["model"], reopened["model"]
    assert before["dataset"] == after["dataset"]
    assert before["axes"] == after["axes"]
    for old, new in zip(before["series"], after["series"], strict=True):
        if old["id"] == band:
            assert new == {**old, "style": {**old["style"], "alpha": 0.6}}
        else:
            assert old == new
    (start, end), _, _ = fields[owner, "alpha"]
    header = opju.sparse(saved[start:end], 0, 287)
    assert (header[156], header[157], header[286]) == (217, 14, 102)
    assert save(saved, 0.6) == saved


def test_grouped_spectrum_offsets_are_verified_against_source_ranges_and_labels():
    layer = bytearray(325)
    layer[251] = 0x22
    struct.pack_into("<d", layer, 317, 0.5)
    # The widest observed range sets the gap. The first member of each group
    # sets its relative baseline. Changing the group membership invalidates it.
    data = {"a": [1, 4], "b": [4, 14], "c": [-1, 5], "d": [3, 4]}
    groups = {"a": "one", "b": "one", "c": "two", "d": "two"}
    curves, series = [], []
    for key, level in zip(data, (0, 0, 10, 10), strict=True):
        record = bytearray(519)
        struct.pack_into("<d", record, 458, level)
        curves.append((record, "x", key, 0, 0))
        series.append(dict(kind="line", y=key))

    def labels(key):
        return None, (key, "", "", groups[key])

    assert originchart._stack_lines(layer, curves, series, data, labels)
    assert [s.get("y_offset", 0) for s in series] == [0, 0, 10, 10]
    groups["b"] = "two"
    with pytest.raises(opju.OriginFormatError, match="worksheet groups"):
        originchart._stack_lines(layer, curves, series, data, labels)
    layer[251] = 0x42
    with pytest.raises(opju.OriginFormatError, match="displacement"):
        originchart._stack_lines(layer, curves, series, data, labels)


def test_xps_native_group_has_eight_peaks_on_one_background_and_independent_inks():

    raw = (FIXTURES / "originlab" / "XPSArea.opju").read_bytes()
    fields = {}
    _, chart, edits, _ = originchart.import_page(raw, ENGINE, fields=fields)
    model = chart["model"]
    bands = [s for s in model["series"] if s["kind"] == "band"]
    assert model["axes"][0]["ylabel"] == "Intensity (a.u.)"
    assert not any(
        e["gid"] == "axes_0.ylabel" and e["prop"] == "visible" and not e["value"] for e in edits
    )
    assert [s["y"] for s in bands] == ["Book1_" + v for v in "EFGHIJKL"]
    assert {s["y2"] for s in bands} == {"Book1_D"}
    assert all(s["band_gradient"]["end_color"] == "#FFFFFF" for s in bands)
    assert all(s["style"]["alpha"] == 51 / 255 for s in bands)
    assert len(model["dataset"]["columns"]["Book1_D"]) == 799
    changes = [
        dict(gid="series:band1", prop="facecolor", value="#DC1155"),
        dict(gid="series:plot2", prop="color", value="#089D76"),
    ]
    saved = originwrite.prepare(raw, fields, {}, edits, edits + changes)
    _, cold, _, _ = originchart.import_page(saved, ENGINE)
    expected = {("band1", "facecolor"): "#DC1155", ("plot2", "color"): "#089D76"}
    for s, updated in zip(model["series"], cold["model"]["series"], strict=True):
        style = {k: expected.get((s["id"], k), v) for k, v in s["style"].items()}
        assert updated == {**s, "style": style}
    assert cold["model"]["dataset"] == model["dataset"]


def test_hidden_xps_vertical_title_keeps_the_same_native_text_object():

    raw = (FIXTURES / "originlab" / "XPSArea.opju").read_bytes()
    fields = {}
    _, chart, base, _ = originchart.import_page(raw, ENGINE, fields=fields)
    gid = "axes_0.ylabel"
    hide = dict(gid=gid, prop="visible", value=False)
    renamed = dict(gid=gid, prop="text", value="Hidden XPS title")
    changed = originwrite.prepare(raw, fields, {}, base, base + [hide, renamed])
    _, reopened, edits, _ = originchart.import_page(changed, ENGINE, fields=fields)
    assert hide in edits
    assert reopened["model"]["axes"][0]["ylabel"] == "Hidden XPS title"
    shown = originwrite.prepare(changed, fields, {}, edits, edits + [{**hide, "value": True}])
    _, reopened, edits, _ = originchart.import_page(shown, ENGINE)
    assert hide not in edits
    assert reopened["model"]["axes"][0]["ylabel"] == "Hidden XPS title"
    assert reopened["model"]["dataset"] == chart["model"]["dataset"]


def _replace_plot_settings(raw, span, body):
    packet = originwrite._literal_runs(body)
    return originwrite._assemble(raw, {span: opju.encode_varint(len(packet)) + packet})


@pytest.mark.parametrize("distance", [0, 1, 20])
def test_xps_group_uses_the_controller_target_even_with_stale_member_settings(distance):

    raw = (FIXTURES / "originlab" / "XPSArea.opju").read_bytes()
    (_, _, [layer], stop), *_ = originchart.select_page(raw, None)
    _, _, end = next(opju.plot_headers(raw, layer, stop))
    span, body = opju.plot_settings(raw, end, stop)
    # Change only the controlling member. Origin Viewer reopens the same controls
    # with seven fills, each to the next member (0) or all to plot 2 (1).
    assert int.from_bytes(body[383:387], "little") == 8
    struct.pack_into("<I", body, 383, distance)
    controlled = _replace_plot_settings(raw, span, body)
    if distance == 20:
        with pytest.raises(opju.OriginFormatError, match="outside its layer"):
            originchart.import_page(controlled, ENGINE)
        return
    _, chart, _, _ = originchart.import_page(controlled, ENGINE)
    pairs = [(s["y"], s["y2"]) for s in chart["model"]["series"] if s["kind"] == "band"]
    peaks = ["Book1_" + v for v in "EFGHIJKL"]
    assert pairs == (
        list(zip(peaks[:-1], peaks[1:], strict=True))
        if distance == 0
        else [(p, peaks[1]) for p in peaks if p != peaks[1]]
    )


def _independent_interval(target=0, flags=64):
    raw = (FIXTURES / "fmri.opju").read_bytes()
    (_, _, [layer], stop), *_ = originchart.select_page(raw, None)
    plots = list(opju.plot_headers(raw, layer, stop))
    records = {}
    for i, (r, at, end) in enumerate(plots[:2]):
        edits = {6: r[6] | (16 if i else 32), 27: 17, 157: 14}
        if not i:
            edits[222] = 1  # An unused lower brush differs from the visible one.
            span, data = opju.plot_settings(raw, end, plots[1][1])
            data = bytearray(data)
            start, _ = opju.settings_child(data, len(data), 0x72)
            data[start + 4] = 0x68
            struct.pack_into("<2I", data, start + 231, flags, target)
            packed = originpack.literal_runs(data)
            records[span] = opju.encode_varint(len(packed)) + packed
        originpack.replace_header_fields(
            raw,
            records,
            opju.record_frame(raw, at),
            [(j, r[j : j + 1], bytes([value])) for j, value in edits.items()],
        )
    return originpack.assemble(raw, records)


@pytest.mark.parametrize("flags", [0, 64])
def test_independent_interval_paints_both_sides_with_one_native_brush(flags):
    raw = _independent_interval(flags=flags)
    fields = {}
    _, chart, initial, _ = originchart.import_page(raw, ENGINE, fields=fields)
    band = chart["model"]["series"][0]
    assert band["kind"] == "band" and band["style"]["facecolor"] == "#0000FF"
    assert fields[("series:band1", "facecolor")][1:] == (194, "color")
    gid = "axes_0.collections_0"
    key = "series:band1"
    scaffold = {"gid_roles": {gid: key}, "roles": {key: {"primary_gid": gid}}}
    edit = dict(gid=gid, prop="facecolor", value="#BC168A")
    saved = originwrite.prepare(raw, fields, scaffold, initial, [*initial, edit])
    _, again, _, _ = originchart.import_page(saved, ENGINE)
    assert again["model"]["series"][0]["style"]["facecolor"] == "#BC168A"
    (_, _, [layer], stop), *_ = originchart.select_page(saved, None)
    h, _, _ = next(opju.plot_headers(saved, layer, stop))
    assert opju.color(h, 222) == "#FF0000"
    with pytest.raises(opju.OriginFormatError, match="fill"):
        originchart.import_page(_independent_interval(target=3), ENGINE)
    with pytest.raises(opju.OriginFormatError, match="fill"):
        originchart.import_page(_independent_interval(flags=1), ENGINE)


def test_crossing_fill_requires_same_colour_on_both_visible_sides():
    raw = bytearray(226)
    raw[194:198] = raw[222:226] = bytes.fromhex("2277aa01")
    assert originchart._band_fill(raw, [1, 0], [0, 1], False) == ((194, 222), "#2277AA")
    raw[222:226] = bytes.fromhex("bb113301")
    with pytest.raises(opju.OriginFormatError, match="two different"):
        originchart._band_fill(raw, [1, 0], [0, 1], False)


def test_changed_numeric_body_is_rejected_before_any_scene_is_built():
    raw = bytearray((FIXTURES / "iris.opju").read_bytes())
    _, _, records = opju.read_graphs(raw)
    raw[records["Book2_H"].end - 1] ^= 1
    with pytest.raises(opju.OriginFormatError, match="checksum"):
        originchart.import_page(bytes(raw), ENGINE)


def test_originpro_native_reference_after_save_and_cold_reopen(tmp_path):
    """Vendor-side control for OPJU writeback. A skipped control provides no native acceptance."""
    import os
    import subprocess

    if os.name != "nt":
        pytest.skip("Origin's automation server runs on Windows")
    import winreg

    try:
        with winreg.OpenKey(winreg.HKEY_CLASSES_ROOT, r"Origin.Application\CLSID"):
            pass
    except FileNotFoundError:
        pytest.skip("Origin.Application COM is not registered for the Windows test account")
    from tests.support.origin_axis_reference import iris_axis_copy

    fixture = FIXTURES / "iris.opju"
    source = tmp_path / "Source iris.opju"
    edited = tmp_path / "Edited iris.opju"
    native_candidate = iris_axis_copy(fixture.read_bytes())
    source.write_bytes(native_candidate)
    subprocess.run(
        [
            "powershell.exe",
            "-NoLogo",
            "-NoProfile",
            "-NonInteractive",
            "-File",
            str(Path(__file__).parent / "support" / "origin_iris_roundtrip.ps1"),
            "-SourceProject",
            str(source),
            "-ResultProject",
            str(edited),
        ],
        check=True,
        timeout=120,
    )
    assert source.read_bytes() == native_candidate
    _, chart, _, _ = originchart.import_page(edited.read_bytes(), ENGINE)
    assert chart["model"]["axes"][0]["xlim"] == [4, 9]
    _, original, _, _ = originchart.import_page(fixture.read_bytes(), ENGINE)
    assert chart["model"]["dataset"] == original["model"]["dataset"]
    assert chart["binding"]["legend"] == original["binding"]["legend"]


def test_two_layer_legend_keeps_the_box_on_its_owner_and_tracks_each_pen():
    raw = (FIXTURES / "originlab/TimeSeriesExplorer.opju").read_bytes()
    # Duplicate the date display's native text frame and reverse the pen order.
    name = b"ORSTextRange"
    i = raw.index(name)
    start = raw.rindex(b"\0\x80", 0, i) + 1
    end = raw.index(b"\n\0\0\x80", i) + 3
    frame = raw[start:end]
    key = frame.replace(name, b"Text00000001").replace(
        b"07/03/2015 - 10/01/2015", b"\\l(2.1) line\r\n\\l(1.1) A"
    )
    project = originpack.assemble(raw, {(start, end): key + frame})
    _, state, _, _ = originchart.import_page(project, ENGINE)
    (legend,) = state["binding"]["legend"]
    assert legend["axes"] == "layer1_axis"
    assert [(e["series"], e["label"]) for e in legend["entries"]] == [
        ("layer2_plot1", "line"),
        ("layer1_plot1", "A"),
    ]


def test_annotation_with_one_sample_per_curve_preserves_legend_ownership():
    raw = (FIXTURES / "originlab" / "ScaSmoLines.opju").read_bytes()
    named = raw.replace(b"Legend", b"Text23")
    for i in range(1, 4):
        named = named.replace(f"%({i})".encode(), f"Set{i}".encode())
    fields = {}
    _, state, patches, _ = originchart.import_page(named, ENGINE, fields=fields)
    items = state["binding"]["legend"][0]["entries"]
    assert [(v["series"], v["label"]) for v in items] == [
        (f"plot{i}", f"Set{i}") for i in (1, 2, 3)
    ]
    for caption in ("Data", ""):
        edit = dict(gid="axes_0.legend.texts_1", prop="text", value=caption)
        changed = originwrite.prepare(named, fields, {}, patches, [*patches, edit])
        assert b"Text23" in changed and b"Legend" not in changed
        _, after, _, _ = originchart.import_page(changed, ENGINE)
        entries = after["binding"]["legend"][0]["entries"]
        assert [v["label"] for v in entries] == ["Set1", caption, "Set3"]
    # Incomplete and duplicate samples are still ordinary annotations.
    duplicate = named.replace(rb"\l(2)", rb"\l(3)")
    _, note, _, _ = originchart.import_page(duplicate, ENGINE)
    assert not note["binding"].get("legend")


def test_native_legend_utf8_replacement_keeps_style_and_sibling_records():

    raw = (FIXTURES / "iris.opju").read_bytes()
    fields = {}
    _, chart, overrides, _ = originchart.import_page(raw, ENGINE, fields=fields)
    edits = [
        {"gid": "axes_0.legend.texts_1", "prop": "text", "value": "变色"},
        {"gid": "axes_0.legend.texts_3", "prop": "text", "value": "Pooled line"},
    ]
    saved = originwrite.prepare(raw, fields, {}, overrides, overrides + edits)
    extent, _, _ = fields["axes_0.legend.texts_1", "text"]
    start, end = extent
    assert raw[:start] == saved[:start] and raw[end:] == saved[end:]

    def style(project):
        size, pos = opju.varint(project, start + 1)
        return opju.sparse(project[pos : pos + size], 0, 111)

    assert style(raw) == style(saved)
    _, reopened, _, _ = originchart.import_page(saved, ENGINE)
    assert reopened["model"] == chart["model"]
    entries = reopened["binding"]["legend"][0]["entries"]
    assert [e["label"] for e in entries] == ["Setosa", "变色", "Virginica", "Pooled line"]
    assert [e["series"] for e in entries] == ["plot1", "plot2", "plot3", "plot6"]


@pytest.mark.parametrize("filename", ["iris.opju", "fmri.opju", "penguins_density.opju"])
def test_growing_text_keeps_indexed_assets_and_framed_neighbours(filename):

    raw = (FIXTURES / filename).read_bytes()
    fields = {}
    _, original, base, _ = originchart.import_page(raw, ENGINE, fields=fields)
    # Each replacement crosses the one-byte varint boundary; a late field also
    # grows, so updating only the first subsequent position would corrupt the index.
    updates = [
        {"gid": "axes_0.xlabel", "prop": "text", "value": "花萼长度" * 20},
        {"gid": "axes_0.legend.texts_0", "prop": "text", "value": "Measured sample " * 13 + "A"},
    ]
    saved = originwrite.prepare(raw, fields, {}, base, base + updates)
    assert len(saved) > len(raw) + 250
    _, reopened, _, _ = originchart.import_page(saved, ENGINE)
    assert reopened["model"]["axes"][0]["xlabel"] == updates[0]["value"]
    assert reopened["binding"]["legend"][0]["entries"][0]["label"] == updates[1]["value"]
    assert reopened["model"]["dataset"] == original["model"]["dataset"]
    assert reopened["model"]["series"] == original["model"]["series"]

    def index(blob):
        start = blob.index(b"PrvwOPJU")
        directory = struct.unpack_from("<Q", blob, start + 8)[0]
        assert struct.unpack_from("<Q", blob, start + 136)[0] == len(blob)
        count, reserved, size = struct.unpack_from("<QII", blob, directory)
        assert reserved == 0 and size == count * 16
        assets = list(struct.iter_unpack("<QQ", blob[directory + 16 : directory + 16 + size]))
        from io import BytesIO

        from PIL import Image

        contents = []
        for offset, size in assets:
            image = blob[offset : offset + size]
            with Image.open(BytesIO(image)) as png:
                assert png.format == "PNG"
                png.verify()
            contents.append(image)
        return directory, contents, assets

    old_start, old_pngs, old_entries = index(raw)
    new_start, new_pngs, new_entries = index(saved)
    delta = len(saved) - len(raw)
    assert new_start - old_start == delta and old_pngs == new_pngs
    assert (
        raw[old_start + 16 + 16 * len(old_entries) :]
        == saved[new_start + 16 + 16 * len(new_entries) :]
    )
    for (old, _), (new, _) in zip(old_entries, new_entries, strict=True):
        assert new - old == (
            delta if old > max(fields[p["gid"], "text"][0][1] for p in updates) else 0
        )

    corrupt = bytearray(raw)
    struct.pack_into("<Q", corrupt, old_start + 16, 1)
    with pytest.raises(opju.OriginFormatError, match="preview extent"):
        originwrite.prepare(bytes(corrupt), fields, {}, base, base + updates)


@pytest.mark.parametrize("property_bytes", [0, 96])
def test_resizing_preserves_primary_and_secondary_previews_and_terminal_labels(property_bytes):

    raw = (FIXTURES / "iris.opju").read_bytes()
    header, directory, previews = originwrite._preview_directory(raw)
    first, last = previews[0]
    png = raw[first:last]
    inner = 112 + property_bytes
    meta = bytearray(inner)
    struct.pack_into("<3I", meta, 0, 0x11111182, 7, 24)
    struct.pack_into("<I", meta, 40, property_bytes)
    struct.pack_into("<I", meta, inner - 68, len(png) + 64)
    struct.pack_into("<Q", meta, inner - 56, len(png) + 40)
    packed = originwrite._literal_runs(meta + png)
    record = originwrite._varbytes(len(packed)) + packed + b"\n"
    source = bytearray(raw[:directory] + b"\n")
    secondary = len(source)
    source.extend(record)
    directory = len(source)
    source.extend(
        struct.pack(
            "<QIIQIHH5Q", 1, 0, 56, first, len(png), 0, 40, inner, len(png), secondary, 1, 0
        )
    )
    labels = len(source)
    block = struct.pack("<4I2I2Q", 16, 0x61616161, 1, 1, 24, 4, 2, 4) + b"X\0Y\0"
    source.extend(
        block + bytes.fromhex("defabefadefabefa") + struct.pack("<QQ", labels, len(block) + 24)
    )
    struct.pack_into("<QI", source, header + 8, directory, 146)
    struct.pack_into("<Q", source, header + 136, len(source))
    # The primary picture precedes the edit, its compressed counterpart and
    # the footer follow it. Only the latter two pointers must move.
    edit = {(secondary - 1, secondary): b"extra\n"}
    changed = originwrite._assemble(source, edit)
    new_dir = struct.unpack_from("<Q", changed, header + 8)[0]
    assert new_dir == directory + 5
    assert struct.unpack_from("<Q", changed, new_dir + 16)[0] == first
    assert changed[first:last] == png
    moved = struct.unpack_from("<Q", changed, new_dir + 48)[0]
    assert moved == secondary + 5 and changed[moved : moved + len(record)] == record
    new_labels, size = struct.unpack_from("<QQ", changed, len(changed) - 16)
    assert new_labels == labels + 5 and size == len(block) + 24
    assert changed[new_labels : new_labels + len(block)] == block
    assert originwrite._preview_directory(changed)[2] == previews[:1]
    for pos, size in ((directory + 48, secondary + 1), (len(source) - 16, labels + 1)):
        corrupt = bytearray(source)
        struct.pack_into("<Q", corrupt, pos, size)
        with pytest.raises(opju.OriginFormatError):
            originwrite._assemble(corrupt, edit)
    with pytest.raises(opju.OriginFormatError, match="overlaps"):
        originwrite._assemble(source, {(secondary + 25, secondary + 26): b"bad growth"})


def test_an_ordinary_scatter_plot_does_not_make_its_ternary_layer_cartesian():

    raw = (FIXTURES / "iris.opju").read_bytes()
    (_, _, [start], _), *_ = opju.read_graphs(raw)[0]
    frame, end = opju.record_frame(raw, start)
    layer = bytearray(raw[start:end])
    originwrite._replace_sparse(layer, 170, b"\x02", allow_resize=True)
    changed = originwrite._assemble(
        raw, {(frame, end): b"\x80" + originwrite._varbytes(len(layer)) + layer}
    )
    with pytest.raises(opju.OriginFormatError, match="coordinate system"):
        originchart.import_page(changed, ENGINE)


def test_reference_label_visibility_and_its_missing_line_are_independent():

    raw = (FIXTURES / "iris.opju").read_bytes()
    (_, _, [layer], stop), *_ = opju.read_graphs(raw)[0]
    locations = {}
    originchart._texts(raw, layer, stop, locations, {})
    name, (_, (start, end)) = next((k, v) for k, v in locations.items() if k.startswith("Text"))
    frame, _ = opju.record_frame(raw, start)
    record = bytearray(raw[start:end])
    originwrite._replace_sparse(
        record, 70, b"RLX1\0".ljust(len(name) + 1, b"\0"), allow_resize=True
    )
    raw = originwrite._assemble(
        raw, {(frame, end): b"\x80" + originwrite._varbytes(len(record)) + record}
    )
    fields = {}
    _, chart, edits, omissions = originchart.import_page(raw, ENGINE, fields=fields)
    assert "reference_lines" in omissions
    assert chart["model"]["texts"][0]["text"] == "r = 0.87"
    patch = dict(gid="text:note1", prop="visible", value=False)
    hidden = originwrite.prepare(raw, fields, {}, edits, edits + [patch])
    _, reopened, defaults, omissions = originchart.import_page(hidden, ENGINE)
    assert reopened == chart and "reference_lines" in omissions
    assert dict(patch, gid="fig.texts_0") in defaults


def test_penguin_histogram_and_density_lines_keep_the_stored_samples_and_legend_owners():
    raw = (FIXTURES / "penguins_density.opju").read_bytes()
    _, chart, _, omissions = originchart.import_page(raw, ENGINE)
    assert omissions == []
    model = chart["model"]
    columns = model["dataset"]["columns"]
    with (FIXTURES / "penguins.csv").open(newline="") as stream:
        rows = [r for r in csv.DictReader(stream) if r["flipper_length_mm"]]
    samples = [float(r["flipper_length_mm"]) for r in rows]
    lo, hi = 5 * math.floor(min(samples) / 5), 5 * math.ceil(max(samples) / 5)
    width = (hi - lo) / 16
    assert len(model["series"]) == 6
    legend = chart["binding"]["legend"][0]["entries"]
    for index, species in enumerate(("Adelie", "Chinstrap", "Gentoo")):
        hist, kde = model["series"][2 * index : 2 * index + 2]
        assert hist["kind"] == kde["kind"] == "line"
        assert legend[index]["series"] == kde["id"] and legend[index]["label"] == species
        group = [float(r["flipper_length_mm"]) for r in rows if r["species"] == species]
        counts = [0] * 16
        for value in group:
            counts[min(15, math.floor((value - lo) / width))] += 1
        assert columns[hist["x"]] == [lo + width * k for i in range(16) for k in (i, i + 1)]
        assert columns[hist["y"]] == pytest.approx(
            [n / (len(group) * width) for n in counts for _ in range(2)]
        )
        grid = [lo + (hi - lo) * i / 219 for i in range(220)]
        sigma = stdev(group) * len(group) ** -0.2
        density = [
            sum(math.exp(-0.5 * ((x - v) / sigma) ** 2) for v in group)
            / (len(group) * sigma * math.sqrt(2 * math.pi))
            for x in grid
        ]
        assert columns[kde["x"]] == pytest.approx(grid, abs=1e-12, rel=0)
        assert columns[kde["y"]] == pytest.approx(density, abs=1e-12, rel=0)


def test_tips_bar_heights_and_attached_errors_match_independent_group_statistics():
    raw = (FIXTURES / "tips.opju").read_bytes()
    _, chart, patches, omissions = originchart.import_page(raw, ENGINE)
    assert omissions == []
    with (FIXTURES / "tips.csv").open(newline="") as file:
        rows = list(csv.DictReader(file))
    columns = chart["model"]["dataset"]["columns"]
    male, male_error, female, female_error = chart["model"]["series"]
    for bar, error, sex, offset in (
        (male, male_error, "Male", -0.22),
        (female, female_error, "Female", 0.22),
    ):
        assert bar["kind"] == "bar" and error["kind"] == "errorbar"
        assert bar["style"]["bar_width_fraction"] == 0.42
        assert (bar["x"], bar["y"]) == (error["x"], error["y"])
        for i, day in enumerate(("Thur", "Fri", "Sat", "Sun")):
            tips = [float(row["tip"]) for row in rows if row["day"] == day and row["sex"] == sex]
            assert columns[bar["x"]][i] == pytest.approx(i + 1 + offset)
            assert columns[bar["y"]][i] == pytest.approx(mean(tips))
            assert columns[error["yerr"]][i] == pytest.approx(stdev(tips) / math.sqrt(len(tips)))
    assert [p["value"] for p in patches if p["gid"].startswith("axes_0.xticklabels_")] == [
        "Thu",
        "Fri",
        "Sat",
        "Sun",
    ]
    assert [(e["label"], e["series"]) for e in chart["binding"]["legend"][0]["entries"]] == [
        ("Male", male["id"]),
        ("Female", female["id"]),
    ]


def test_numeric_columns_keep_repeated_rows_and_reject_unresolved_partial_ranges():

    raw = (FIXTURES / "tips.opju").read_bytes()
    (_, _, (start,), end), _, worksheet, _ = originchart.select_page(raw, None)
    cells = originworksheet._rewrite_column(raw, worksheet["Book2_C"], {1: 0.78, 2: 0.78})
    repeated = originwrite._assemble(raw, dict([cells]))
    _, chart, _, _ = originchart.import_page(repeated, ENGINE)
    model = chart["model"]
    series = model["series"][0]
    xs = model["dataset"]["columns"][series["x"]]
    assert xs == [0.78, 0.78, 0.78, 3.78]
    assert chartbars.mean_x_interval(xs) * series["style"]["bar_width_fraction"] == pytest.approx(
        0.42
    )
    assert chartbars.mean_x_interval([1.78]) == 0

    _, begin, stop = next(opju.plot_headers(raw, start, end))
    frame, _ = opju.record_frame(raw, begin)
    packet = bytearray(raw[begin:stop])
    originwrite._replace_sparse(packet, 11, struct.pack("<I", 3), allow_resize=True)
    partial = originwrite._assemble(
        raw, {(frame, stop): b"\x80" + opju.encode_varint(len(packet)) + packet}
    )
    with pytest.raises(opju.OriginFormatError, match="row selection"):
        originchart.import_page(partial, ENGINE)


def test_indexed_tick_headers_and_native_error_parents_are_checked():

    raw = (FIXTURES / "tips.opju").read_bytes()
    fields = {}
    originchart.import_page(raw, ENGINE, fields=fields)
    # The vendor reads at most header.capacity bytes even when the packet expands
    # to more. A reader which trusts its own longer string would approve lost text.
    _, (_, header), _ = fields["axes_0.xticklabels_0", "text"]
    (error, _, _) = fields["series:plot2", "color"]
    for (start, end), off, value, message in (
        (header, 35, struct.pack("<I", 19), "capacity"),
        (error, 77, struct.pack("<H", 9), "parent"),
    ):
        packet = bytearray(raw[start:end])
        originwrite._replace_sparse(packet, off, value)
        with pytest.raises(opju.OriginFormatError, match=message):
            originchart.import_page(raw[:start] + packet + raw[end:], ENGINE)


@pytest.mark.parametrize(("stored", "displayed"), [(-12345, 0), (-300, -30), (450, 45)])
def test_unset_numeric_tick_angle_and_explicit_angles(stored, displayed):

    raw = (FIXTURES / "iris.opju").read_bytes()
    fields = {}
    originchart.import_page(raw, ENGINE, fields=fields)
    (start, end), offset, encoding = fields["axes_0.xticks", "rotation"]
    assert encoding == "angle"
    frame = start - len(opju.encode_varint(end - start)) - 1
    assert raw[frame] == 128
    packet = bytearray(raw[start:end])
    originwrite._replace_sparse(packet, offset, struct.pack("<h", stored), allow_resize=True)
    modified = originwrite._assemble(
        raw, {(frame, end): b"\x80" + opju.encode_varint(len(packet)) + packet}
    )
    _, _, patches, _ = originchart.import_page(modified, ENGINE)
    assert (
        next(
            (
                p["value"]
                for p in patches
                if p["gid"] == "axes_0.xticks" and p["prop"] == "rotation"
            ),
            0,
        )
        == displayed
    )


def _group_after_solo(raw, independent):
    (_, _, [layer], stop), *_ = originchart.select_page(raw, None)
    plots = list(opju.plot_headers(raw, layer, stop))
    # Move this palette to the last two curves. Only the head selects the edit
    # mode. The member's cache deliberately disagrees with the palette.
    first, head, member = (p[0] for p in plots)
    first[6], head[6] = 0, 32
    first[386:390], head[386:390] = bytes(4), first[386:390]
    (head if independent else member)[27] |= 16
    plan = originwrite.ProjectEdits()
    for record, at, end in plots:
        start, _ = opju.record_frame(raw, at)
        packet = raw[at : at + 4] + record[4:7] + originwrite._literal_runs(record[7:])
        plan.records[start, end] = b"\x80" + opju.encode_varint(len(packet)) + packet
    return plan.apply(raw)


@pytest.mark.parametrize("independent", [False, True])
def test_line_group_after_a_solo_curve_uses_the_head_edit_mode(independent, monkeypatch):
    project = _group_after_solo((FIXTURES / "originlab/LogLog.opju").read_bytes(), independent)
    # The surrounding settings exceed this limit. The live list still fits.
    monkeypatch.setattr(opju, "MAX_PROJECT_STYLES", 4096)
    with pytest.raises(opju.OriginFormatError):
        origingroupstyle._settings(project)
    # No custom axis overrides are needed for a live pen group.
    monkeypatch.setattr(originaxisstyle, "read", lambda *args, **kwargs: None)
    fields = {}
    _, chart, _, _ = originchart.import_page(project, ENGINE, fields=fields)
    first, head, member = chart["model"]["series"]
    assert "style_sources" not in first and "style_sources" not in head
    assert fields["series:plot1", "color"][2] == "color"
    if independent:
        assert "style_sources" not in member
        assert fields["series:plot3", "color"][2] == "color"
        assert member["style"]["color"] == "#1A6FDF"
    else:
        assert member["style_sources"]["linewidth"] == "plot2"
        assert fields["series:plot3", "linewidth"] == fields["series:plot2", "linewidth"]
        assert fields["series:plot1", "linewidth"] != fields["series:plot2", "linewidth"]
        assert member["style"]["color"] == "#F14040"
        slot = fields["series:plot3", "color"][1][1]
        changed = originwrite.ProjectEdits(slots={slot: bytes.fromhex("bc168a01")}).apply(project)
        _, copy, _, _ = originchart.import_page(changed, ENGINE)
        assert [p["style"]["color"] for p in copy["model"]["series"]] == [
            "#515151",
            "#515151",
            "#BC168A",
        ]
        with pytest.raises(opju.OriginFormatError):
            originchart.import_page(changed[:-2] + b"\0\n", ENGINE)


def test_line_palette_sampling_preserves_the_native_colour_owners():
    indices = origingroupstyle._line_indices
    # In Viewer a two-ink list repeats for sequential lines. Sampling
    # through both endpoints gives the middle line the second ink.
    assert indices(1, 2, 3) == [0, 1, 0]
    assert indices(2, 2, 3) == [0, 1, 1]
    assert indices(2, 256, 3) == [0, 128, 255]
    for mode, size in ((1, 0), (2, 0), (3, 0), (4, 256)):
        with pytest.raises(opju.OriginFormatError):
            indices(mode, size, 3)


@pytest.mark.parametrize("band", [False, True])
def test_early_flat_lines_only_take_palette_ink_when_selected(monkeypatch, band):
    # The 17-list record can keep a nonzero increment after its selector
    # is cleared. Viewer then paints the whole group with the head's pen.
    raw = b"CPYUA 4,3268 "
    curves = [(bytearray(390),) for _ in range(3)]
    for i, (r,) in enumerate(curves):
        r[6], r[76] = (32 if i == 0 else 16), 200
    struct.pack_into("<I", curves[0][0], 386, 7)
    if band:
        # Attached bounds own their brush. Their presence must not detach
        # the lines from the group palette and expose dormant pen caches.
        error = bytearray(390)
        error[76], error[17], error[28] = 231, 1, 2
        curves.append((error,))
    colors = bytes.fromhex("11223301 aabbcc01")
    lists = struct.pack("<5I", 0x1111112C, 0x10001, 0, 17, len(colors)) + colors + bytes(16 * 4)

    def load(selected=b"", mode=1, subgroup=0):
        style = (
            lists
            + struct.pack("<I", len(selected))
            + selected
            + struct.pack("<6I", 3, 4, mode, 4, subgroup, 1)
            + b"\0"
        )
        monkeypatch.setattr(
            origingroupstyle, "_style_lists", lambda *_a, **_kw: {7: ((0, 1, 2), style, 0, 0)}
        )
        inks = {}
        assert origingroupstyle.flat_pens(raw, curves, inks, symbols=True) == {1: 0, 2: 0, 3: 0}
        return [v[0] for v in inks.values()]

    assert load() == load(mode=0) == []
    assert load(bytes(4), mode=2) == ["#112233", "#AABBCC", "#AABBCC"]
    with pytest.raises(opju.OriginFormatError):
        load(subgroup=1)
    with pytest.raises(opju.OriginFormatError):
        load(selected=struct.pack("<I", 4))


def test_early_line_and_symbol_group_advances_stroke_and_shape_together(monkeypatch):
    curves = [(bytearray(390),) for _ in range(2)]
    for i, (r,) in enumerate(curves):
        r[76], r[6] = 202, 16 if i else 32
        r[302:310] = opju.AUTO_COLOR * 2
    struct.pack_into("<I", curves[0][0], 386, 7)
    lists = (
        struct.pack("<5I", 0x1111112C, 0x10001, 0, 17, 8)
        + bytes.fromhex("11223301 aabbcc01")
        + bytes(8)
        + struct.pack("<3I", 8, 1, 2)
        + bytes(13 * 4)
    )

    def load(flags=3, tail=b""):
        style = (
            lists + struct.pack("<11I", 8, 0, 3, flags, 16, 1, 0, 0, 1, 0, 7) + b"<auto>\0" + tail
        )
        monkeypatch.setattr(
            origingroupstyle, "_style_lists", lambda *_a, **_kw: {7: ((0, 1, 2), style, 0, 0)}
        )
        return origingroupstyle.linked_symbols(b"CPYUA 4.3268 ", curves)

    slots = load()
    for i, ink in enumerate(("#112233", "#AABBCC"), 1):
        assert slots[i, "color"][0] == ink
        assert slots[i, "marker"][0] == opju.MARKERS[i]
    with pytest.raises(opju.OriginFormatError):
        load(flags=5)
    with pytest.raises(opju.OriginFormatError):
        load(tail=b"\x01")


def test_binned_line_palette_uses_viewer_slots_and_rejects_unknown_grouping():
    # Viewer draws curves 8 and 11 from the slots immediately before
    # the mathematical midpoints. Their own plot records contain stale ink.
    curves = [(bytearray(390),) for _ in range(12)]
    struct.pack_into("<I", curves[0][0], 386, 7)
    colors = b"".join(bytes((j, 0, 0, 1)) for j in range(256))
    lists = struct.pack("<5I", 0x1111112C, 0x10004, 0, 31, len(colors)) + colors + bytes(30 * 4)
    selected = struct.pack("<7I", 4, 0, 3, 4, 3, 4, 0)
    style = lists + selected + struct.pack("<I", 1) + b"\0" + struct.pack("<3I", 0, 4, 0)

    def slots(body):
        return origingroupstyle._sequential_slots(
            b"", curves, ((0,),), line_styles={7: ((0, 0, 0), body, 0, 0)}
        )

    fields = slots(style)

    # Only the active colour has a subgroup. Other increment slots are padding.
    def padded(extra):
        head = struct.pack("<5I", 4, 0, 5, 4 + len(extra), 1)
        return lists + head + extra + struct.pack("<3I", 4, 0, 7) + b"<auto>\0" + style[-12:]

    assert slots(padded(bytes(8))) == slots(padded(b""))
    for invalid in (bytes(7), bytes(31 * 4), struct.pack("<2I", 0, 1)):
        with pytest.raises(opju.OriginFormatError):
            slots(padded(invalid))
    for n, slot in [(1, 10), (8, 159), (11, 223), (12, 245)]:
        color, target = fields[n, "color"]
        assert color == f"#{slot:02X}0000"
        assert target.offset == 20 + slot * 4
    with pytest.raises(opju.OriginFormatError, match="line grouping"):
        slots(style[:-1] + b"\x01")


def test_manual_y_offsets_keep_their_sign_and_exclude_ambiguous_stacks():
    h = bytearray(325)
    h[98], h[251] = 1, 0x42
    r = bytearray(519)
    r[76] = 200
    series = [dict(kind="line", y="b")]
    struct.pack_into("<dd", r, opju.PLOT_Y_SCALE, 1, -0.75)
    assert originchart._stack_lines(h, [(r,)], series, {}, None)
    assert series[0]["y_offset"] == -0.75
    for holder, idx, value in [
        (h, 251, 0),
        (h, 98, 8),
        (h, 104, 64),
        (h, 309, 1),
        (r, 28, 1),
        (r, 76, 201),
        (r, opju.PLOT_Y_SCALE + 6, 0xF2),  # 1.125 is a scale, not a translation
    ]:
        orig = holder[idx]
        holder[idx] = value
        with pytest.raises(opju.OriginFormatError, match="displacement"):
            originchart._stack_lines(h, [(r,)], series, {}, None)
        holder[idx] = orig


def test_native_caption_keeps_the_bytes_behind_an_unprintable_unit():
    raw = (FIXTURES / "iris.opju").read_bytes()
    fields = {}
    _, _, edits, _ = originchart.import_page(raw, ENGINE, fields=fields)
    native = "cm\\-(\\+(\x1c))\\+(-1)"
    edit = dict(gid="axes_0.xlabel", prop="text", value=native)
    project = originwrite.prepare(raw, fields, {}, edits, [*edits, edit])
    fields = {}
    _, chart, edits, notices = originchart.import_page(project, ENGINE, fields=fields)
    text = chart["model"]["axes"][0]["xlabel"]
    assert text == "cm▫⁻¹"
    assert notices == ["text_appearance"]
    assert (
        originwrite.prepare(project, fields, {}, edits, [*edits, dict(edit, value=text)]) == project
    )


def test_visible_digitizer_marks_are_reported_on_an_empty_graph():
    def drawings(kind, flags):
        header = bytes([0, 0, kind]) + bytes(37) + bytes([flags, 1])
        return originpolygon.read(
            b"\0\x80", 0, 2, layer=1, reserved={}, prefixes=lambda *_: [(header, 0, 0)]
        )

    assert drawings(0x21, 0x0A) == ([], True)
    assert drawings(0x22, 0x8A) == ([], True)
    assert drawings(0x22, 0x5A) == ([], False)
    assert drawings(0x21, 0x00) == ([], False)


def test_native_replay_preserves_unshared_minor_marks_and_edge_only_marker_ink():
    _, chart, _, _ = originchart.import_page((FIXTURES / "iris.opju").read_bytes(), ENGINE)
    model = chart["model"]
    ax = model["axes"][0]
    ax["tick_marks"] = {"x_minor": {"near": True, "far": True}}
    ax.pop("minor_tick_length_ratio", None)
    model["series"] = [dict(kind="line", id="plot1", style=dict(markeredgecolor="#123456"))]
    options = originreplay.archive_options(chart, model)
    assert options["native_tick_styles"] and options["native_symbols"]
    ax["minor_tick_length_ratio"] = {"x": 0.5}
    model["series"][0]["style"].clear()
    options = originreplay.archive_options(chart, model)
    assert not options["native_tick_styles"] and not options["native_symbols"]


@pytest.fixture
def grouped_worksheet_scatter():

    raw = (FIXTURES / "originlab/XXXYPlots.opju").read_bytes()
    (_, _, [layer], stop), *_ = originchart.select_page(raw, None)
    plots = list(opju.plot_headers(raw, layer, stop))
    uid = struct.unpack_from("<I", plots[0][0], 386)[0]
    frame, style, start, _ = origingroupstyle._style_lists(raw, {uid})[uid]
    pos = 16
    for _ in range(23):
        _, pos = origingroupstyle._block(style, pos)
    selected, flags = origingroupstyle._block(style, pos)
    assert struct.unpack("<2I", selected) == (0, 3)
    # Use the same native lists, selecting symbol ink (4) instead of line ink
    # (0). Every member gets a deliberately stale individual colour.
    increments = flags + 8
    plan = originwrite.ProjectEdits(
        slots={
            origingroupstyle.StyleSlot(frame, start + offset): struct.pack("<I", value)
            for offset, value in ((pos + 4, 4), (increments, 0), (increments + 4 * 4, 1))
        },
    )
    for _, first, last in plots:
        prefix, _ = opju.record_frame(raw, first)
        packet = bytearray(raw[first:last])
        for offset, value in ((76, bytes([201])), (306, bytes.fromhex("79553301"))):
            originwrite._replace_sparse(packet, offset, value, allow_resize=True)
        plan.records[prefix, last] = b"\x80" + opju.encode_varint(len(packet)) + packet
    return plan.apply(raw)


@pytest.mark.parametrize("independent", [False, True])
def test_solid_scatter_palette_belongs_only_to_its_group(grouped_worksheet_scatter, independent):
    raw = _group_after_solo(grouped_worksheet_scatter, independent)
    fields = {}
    _, chart, _, _ = originchart.import_page(raw, ENGINE, fields=fields)
    first, head, member = chart["model"]["series"]
    assert first["style"]["color"] == "#795533"
    if independent:
        assert head["style"]["color"] == member["style"]["color"] == "#795533"
        assert "style_sources" not in member
        return
    assert head["style"]["color"] == "#000000"
    assert member["style"]["color"] == "#FF0000"
    assert member["style"]["marker"] == "o" and "markerfacecolor" not in member["style"]
    assert member["style_sources"]["markersize"] == "plot2"
    assert fields["series:plot3", "color"][2] == "group_color"
    assert fields["series:plot3", "marker"][2] == "group_marker"


@pytest.mark.parametrize(
    "code,shape", [(6, "<"), (7, ">"), (8, "h"), (9, "*"), (10, "p"), (12, "+"), (13, "x")]
)
def test_symbol_increment_uses_the_group_alphabet(grouped_worksheet_scatter, code, shape):
    # Origin Viewer draws the sixth grouped symbol as a left triangle. The
    # individual DataPlot's sixth symbol is a plus and its cache can be stale.
    raw = grouped_worksheet_scatter
    key = "series:plot2", "marker"
    fields = {}
    originchart.import_page(raw, ENGINE, fields=fields)
    (first, _), (_, slot), _ = fields[key]
    cached = opju.sparse(raw, first, 24)[23]
    native = originwrite.ProjectEdits(slots={slot: struct.pack("<I", code)}).apply(raw)
    _, chart, _, _ = originchart.import_page(native, ENGINE)
    assert [s["style"]["marker"] for s in chart["model"]["series"]] == ["s", shape, "^"]
    edit = dict(gid=key[0], prop="marker", value=shape)
    saved = originwrite.prepare(raw, fields, {}, [], [edit])
    assert opju.sparse(saved, first, 24)[23] == cached
    _, styles = origingroupstyle._settings(saved)
    assert struct.unpack_from("<I", styles, slot.offset)[0] == code


def test_solid_line_group_writes_the_live_inks_and_preserves_sibling_fills(
    grouped_worksheet_scatter,
):
    # Enable the line selector beside symbol ink and shape (0, 4, 3).
    raw = grouped_worksheet_scatter
    (_, _, [layer], stop), *_ = originchart.select_page(raw, None)
    plots = list(opju.plot_headers(raw, layer, stop))
    uid = struct.unpack_from("<I", plots[0][0], 386)[0]
    frame, style, start, section = origingroupstyle._style_lists(raw, {uid})[uid]
    pos = 16
    for _ in range(23):
        _, pos = origingroupstyle._block(style, pos)
    _, flags = origingroupstyle._block(style, pos)
    palette = start + 20
    activate = origingroupstyle.IncrementActivation(
        0, section, start - 4, start + pos, start + flags + 8, palette, bytes(style[20:32])
    )
    slot = origingroupstyle.StyleSlot(frame, palette, activate)
    plan = originwrite.ProjectEdits(slots={slot: bytes(style[20:24])})
    for _, first, _ in plots:
        originpack.replace_header_fields(
            raw, plan.records, opju.record_frame(raw, first), [(76, b"\xc9", b"\xca")]
        )
    project = plan.apply(raw)
    fields = {}
    _, chart, _, _ = originchart.import_page(project, ENGINE, fields=fields)
    series = chart["model"]["series"]
    assert [s["style"]["markerfacecolor"] for s in series] == ["#000000", "#FF0000", "#00FF00"]
    edits = [
        dict(gid="series:plot2", prop="color", value="#BC168A"),
        dict(gid="series:plot3", prop="markeredgecolor", value="#1155BB"),
    ]
    saved = originwrite.prepare(project, fields, {}, [], edits)
    # Read the project binding directly. Editing only the cached pen on the
    # plot replays in an old panel but leaves the native curve unchanged.
    _, style, _, _ = origingroupstyle._style_lists(saved, {uid})[uid]
    assert opju.color(style, 24) == "#BC168A"
    (_, _, [layer], stop), *_ = originchart.select_page(saved, None)
    assert [r[24] for r, *_ in opju.plot_headers(saved, layer, stop)] == [1, 0, 0]
    _, replay, _, _ = originchart.import_page(saved, ENGINE)
    styles = [s["style"] for s in replay["model"]["series"]]
    assert [s["markerfacecolor"] for s in styles] == ["#000000", "#FF0000", "#00FF00"]
    assert [s["markeredgecolor"] for s in styles] == ["#000000", "#FF0000", "#1155BB"]


def test_solid_scatter_group_edits_the_live_palette_and_shared_size(grouped_worksheet_scatter):
    fields = {}
    _, chart, _, _ = originchart.import_page(grouped_worksheet_scatter, ENGINE, fields=fields)
    series = chart["model"]["series"]
    assert [s["style"]["color"] for s in series] == ["#000000", "#FF0000", "#00FF00"]
    assert [s["style"]["marker"] for s in series] == ["s", "o", "^"]
    assert fields["series:plot2", "markersize"] == fields["series:plot1", "markersize"]
    assert series[1]["style_sources"]["markersize"] == "plot1"
    assert fields["series:plot3", "color"][2] == "group_color"
    assert fields["series:plot3", "marker"][2] == "group_marker"


@pytest.mark.parametrize("outer", [False, True])
def test_scatter_legend_reads_attached_text_and_frame_from_their_owners(
    grouped_worksheet_scatter, outer
):

    raw = grouped_worksheet_scatter
    fields, layout = {}, {}
    owner = "axes_0.legend"
    originchart.import_page(raw, ENGINE, fields=fields, layout=layout)
    span = fields[owner, "fontsize"][0]
    header, end = layout["legend"].record
    prefix, _ = opju.record_frame(raw, header)
    packet = bytearray(raw[header:end])
    # Keep the cached rectangle from the original fixture. Change only the
    # attachment, brush, nominal font and the half-point bit, as in Viewer controls.
    originwrite._replace_sparse(packet, 19, struct.pack("<dd", 0.25, 0.125), allow_resize=True)
    originwrite._replace_sparse(packet, 41, b"\0", allow_resize=True)
    flags = opju.sparse(packet, 0, 114)[113]
    originwrite._replace_sparse(
        packet, 113, bytes([flags | 64 if outer else flags & ~64]), allow_resize=True
    )
    native = originwrite._assemble(
        raw,
        {
            (prefix, end): b"\x80" + opju.encode_varint(len(packet)) + packet,
            span: originwrite._rewrite_text(
                raw[slice(*span)],
                {},
                base_size=22,
                legend_style={9: b"\x44", 26: bytes.fromhex("11665501"), 102: b"\x80"},
            ),
        },
    )
    _, chart, edits, _ = originchart.import_page(native, ENGINE, fields=fields, layout=layout)
    legend = chart["binding"]["legend"][0]
    x, y, width, height = chart["model"]["axes"][0]["rect"]
    assert legend["rect"][:2] == pytest.approx([x + width * 0.25, y + height * 0.125])
    assert tuple(legend["rect"]) != layout["legend"].previous_rect
    assert legend["anchor"] == "upper left" and layout["legend"].bottom_left_drag
    assert legend["frame_outset"] == (0 if outer else 0.125)
    assert legend["row_padding"]["painted"][0] == (0.125 if outer else 0)
    assert legend["label_metrics"] == "typographic"
    props = {p["prop"]: p["value"] for p in edits if p["gid"] == owner}
    assert (props["frameon"], props["facecolor"], props["fontsize"]) == (True, "#116655", 22.5)
    assert fields[owner, "facecolor"][2] == fields[owner, "edgecolor"][2] == "legend_frame"
    assert fields[owner, "fontsize"][2] == "legend_half_size"


@pytest.mark.parametrize("open_face", [False, True])
def test_free_scatter_resolves_automatic_symbol_ink_independently_of_line(open_face):
    raw = (FIXTURES / "iris.opju").read_bytes()
    (_, _, [layer], stop), *_ = originchart.select_page(raw, None)
    r, at, _ = next(opju.plot_headers(raw, layer, stop))
    records = {}
    originpack.replace_header_fields(
        raw,
        records,
        opju.record_frame(raw, at),
        [
            (24, r[24:25], bytes([open_face])),
            (306, r[306:310], opju.AUTO_COLOR),
            (362, r[362:366], bytes.fromhex("01000000")),
        ],
    )
    source = originpack.assemble(raw, records)
    fields = {}
    _, chart, initial, _ = originchart.import_page(source, ENGINE, fields=fields)
    style = chart["model"]["series"][0]["style"]
    assert style["color"] == "#000000"
    assert style.get("markerfacecolor") == ("#FFFFFF" if open_face else None)
    gid, key = "axes_0.collections_0", "series:plot1"
    scaffold = {"gid_roles": {gid: key}, "roles": {key: {"primary_gid": gid}}}
    edit = dict(gid=gid, prop="color" if open_face else "markerfacecolor", value="#BC168A")
    saved = originwrite.prepare(source, fields, scaffold, initial, [*initial, edit])
    _, again, _, _ = originchart.import_page(saved, ENGINE)
    style = again["model"]["series"][0]["style"]
    assert style["markerfacecolor"] == ("#FFFFFF" if open_face else "#BC168A")
    assert style.get("markeredgecolor", style["color"]) == ("#BC168A" if open_face else "#000000")


@pytest.mark.parametrize("grouped, band", [(False, False), (True, False), (False, True)])
def test_scatter_errors_bind_the_parent_columns_colour_and_opacity(
    grouped, band, grouped_worksheet_scatter
):
    # Turn the last DataPlot into an error bar. In the grouped case, move
    # the full-length X column to the second symbol, keeping the same head.
    raw = grouped_worksheet_scatter if grouped else (FIXTURES / "iris.opju").read_bytes()
    (_, _, [layer], stop), *_ = originchart.select_page(raw, None)
    curves = list(opju.plot_headers(raw, layer, stop))
    changes = {}
    if grouped:
        for (_, at, last), (other, *_) in zip(curves[:2], curves[1::-1], strict=True):
            header, _ = opju.record_frame(raw, at)
            body = bytearray(raw[at:last])
            originwrite._replace_sparse(body, 35, other[35:37], allow_resize=True)
            changes[header, last] = b"\x80" + opju.encode_varint(len(body)) + body
    symbol = curves[0][0]
    _, start, end = curves[-1]
    frame, _ = opju.record_frame(raw, start)

    def with_errors(x_id):
        packet = bytearray(raw[start:end])
        for offset, value in (
            (4, symbol[35:37] if grouped else curves[1][0][4:6]),  # magnitude column
            (6, bytes([0])),
            (35, symbol[4:6]),  # centre Y
            (37, bytes([48])),
            (76, bytes([231])),
            (77, x_id),
            (17, bytes([int(band)])),  # connected limits vs individual arms
            (18, bytes([0])),
            (28, bytes([2 if band else 0])),
            (194, opju.AUTO_COLOR),
            (286, bytes([128])),
            (23, bytes([3])),
            (27, bytes([1])),
            (25, struct.pack("<H", 4000)),
            (362, bytes.fromhex("f7ffffff")),
        ):
            originwrite._replace_sparse(packet, offset, value, allow_resize=True)
        changes[frame, end] = b"\x80" + opju.encode_varint(len(packet)) + packet
        return originwrite._assemble(raw, changes)

    fields = {}
    source, chart, _, _ = originchart.import_page(with_errors(symbol[35:37]), ENGINE, fields=fields)
    head, *_, errors = chart["model"]["series"]
    scatter = chart["model"]["series"][int(grouped)]
    anchor = {"symbol": scatter["id"], "color": "edge"}
    if band:
        anchor["band_fill"] = 65
    assert errors["error_anchor"] == anchor
    assert (errors["x"], errors["y"], errors["yerr"]) == (
        scatter["x"],
        scatter["y"],
        "Book2_A" if grouped else "Book2_D",
    )
    if band:
        assert "capsize" not in errors["style"] and "style_sources" not in errors
        assert errors["style"]["alpha"] == 127 / 255
        assert fields["series:" + errors["id"], "alpha"][1] == 286
        from xml.etree import ElementTree

        order = [child.get("id") for child in ElementTree.fromstring(source)]
        assert order.index(errors["node"]) < order.index(scatter["node"])
        _check_error_band(chart["model"])
    else:
        assert errors["style"]["capsize"] == 4
        assert errors["style_sources"] == {"alpha": head["id"]}
        if grouped:
            assert scatter["style_sources"]["alpha"] == head["id"]
        for item in (errors, scatter):
            assert fields["series:" + item["id"], "alpha"] == fields["series:plot1", "alpha"]
    with pytest.raises(opju.OriginFormatError, match="parent"):
        originchart.import_page(with_errors(curves[2 if grouped else 1][0][35:37]), ENGINE)


def _check_error_band(model):
    from xml.etree import ElementTree

    from tavotto.engine import chartprofile, svgchart

    gid = "axes_0.errorbar_0"
    rendered = svgchart.scaffold_fragment(
        model,
        {"w_pt": 600, "h_pt": 450, "view_box": [0, 0, 600, 450]},
        render_profile=chartprofile.NATIVE_PROFILE,
        patches=[
            dict(gid="axes_0.lines_0", prop="color", value="#BC168A"),
            dict(gid="axes_0.lines_0", prop="alpha", value=0.3),
            dict(gid="axes_0", prop="ylim", value=[-6, 9]),  # include both limits
        ],
    )
    el = next(e for e in rendered["manifest"]["elements"] if e["gid"] == gid)
    assert el["label"] == "误差带 1"
    assert not {"capsize", "cap_thickness"}.intersection(f["prop"] for f in el["editable"])
    root = ElementTree.fromstring(rendered["fragment"])
    group = root.find(f".//*[@id='{gid}.members_1']")
    fill, upper, lower = group.findall(".//{*}path")
    assert "fill: #e7add6" in fill.get("style")
    assert "opacity: 0.498039" in fill.get("style")
    for edge in (upper, lower):
        assert "stroke: #bc168a" in edge.get("style")
        assert "opacity" not in edge.get("style")
        assert "z" not in edge.get("d").lower()


def test_one_sided_native_errors_draw_only_the_referenced_half(monkeypatch):
    from matplotlib.axes import Axes

    from tavotto.engine import originwrite, svgchart

    raw = (FIXTURES / "tips.opju").read_bytes()
    fields = {}
    originchart.import_page(raw, ENGINE, fields=fields)
    modified = bytearray(raw)
    for sid, direction in (("plot2", 1), ("plot4", 2)):
        (a, z), _, _ = fields["series:" + sid, "color"]
        packet = modified[a:z]
        originwrite._replace_sparse(packet, 23, bytes([direction]))
        modified[a:z] = packet

    _, chart, _, _ = originchart.import_page(bytes(modified), ENGINE)
    model = chart["model"]
    observed = []
    original = Axes.errorbar

    def capture(ax, *args, **kwargs):
        result = original(ax, *args, **kwargs)
        observed.append(result.lines[2][0].get_segments())
        return result

    monkeypatch.setattr(Axes, "errorbar", capture)
    frame = {"w_pt": 600, "h_pt": 450, "view_box": [0, 0, 600, 450]}
    svgchart.scaffold_fragment(model, frame, salt="one-sided")
    columns = model["dataset"]["columns"]
    errors = [s for s in model["series"] if s["kind"] == "errorbar"]
    assert len(observed) == len(errors) == 2
    for index, (series, segments) in enumerate(zip(errors, observed, strict=True)):
        assert series["style"]["error_direction"] == ("plus", "minus")[index]
        for segment, x, y, sem in zip(
            segments,
            columns[series["x"]],
            columns[series["y"]],
            columns[series["yerr"]],
            strict=True,
        ):
            assert segment[:, 0].tolist() == [x, x]
            assert segment[:, 1].tolist() == pytest.approx(
                [y, y + sem] if index == 0 else [y - sem, y]
            )


def test_literal_tick_frames_from_native_matrix_roundtrip_in_a_column_graph():

    matrix = (FIXTURES / "flights.opju").read_bytes()
    graphs, _, _ = opju.read_graphs(matrix)
    _, _, (start,), stop = graphs[0]
    ticks = {}
    originchart._texts(matrix, start, stop, {}, ticks)
    assert ticks["y"][0].split() == "Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec".split()
    assert ticks["x"][0].split() == [str(n) for n in range(1949, 1961)]
    # Transfer the literal encoding (including its two newlines) to the matching
    # real chart, then edit through its same native field and reopen the copy.
    raw = (FIXTURES / "tips.opju").read_bytes()
    fields = {}
    originchart.import_page(raw, ENGINE, fields=fields)
    span, _, _ = fields["axes_0.xticklabels_0", "text"]
    source, padding, end = opju.indexed_text_frame(raw, span[0], span[1])
    assert end == span[1]
    token = source + padding
    a, z = ticks["x"][1]
    template = matrix[a:z]
    assert template[:1] == b"\0" and template[5:6] == template[-1:] == b"\n"
    literal = template[:1] + struct.pack("<I", len(token)) + template[5:6] + token + template[-1:]
    copy = originwrite._assemble(raw, {span: literal})
    _, _, base, _ = originchart.import_page(copy, ENGINE, fields=fields)
    saved = originwrite.prepare(
        copy,
        fields,
        {},
        base,
        base + [{"gid": "axes_0.xticklabels_0", "prop": "text", "value": "Thursday"}],
    )
    _, _, reopened, _ = originchart.import_page(saved, ENGINE, fields=fields)
    assert [p["value"] for p in reopened if p["gid"].startswith("axes_0.xticklabels_")] == [
        "Thursday",
        "Fri",
        "Sat",
        "Sun",
    ]
    span, _, _ = fields["axes_0.xticklabels_0", "text"]
    assert saved[span[0]] == 0


def test_flights_matrix_keeps_the_data_coordinates_labels_and_native_fill_levels():
    raw = (FIXTURES / "flights.opju").read_bytes()
    _, chart, patches, omissions = originchart.import_page(raw, ENGINE)
    # A saved date formatter precedes the two pens. Each major pen is explicit
    # and each minor pen takes the 2.2-pt width of its own spine.
    assert omissions == ["colorbar_style"]
    axis = chart["model"]["axes"][0]
    assert axis["minor_tick_length_ratio"] == {"x": 0.5, "y": 0.5}
    assert {key: mark["width"] for key, mark in axis["tick_marks"].items()} == {
        "x_major": 2.0,
        "x_minor": 2.2,
        "y_major": 2.0,
        "y_minor": 2.2,
    }
    (image,) = chart["model"]["series"]
    spec = image["image_spec"]
    assert image["kind"] == "image" and spec["colorbar_title"] == "Passengers"
    assert spec["extent"] == [0.5, 12.5, 0.5, 12.5]
    assert spec["levels"] == pytest.approx([104 + i * (622 - 104) / 12 for i in range(13)])
    assert spec["colors"] == [
        "#440154",
        "#482172",
        "#423D84",
        "#37588C",
        "#2D6F8E",
        "#24858D",
        "#1E9A89",
        "#2AB07E",
        "#4FC369",
        "#86D449",
        "#C2DF22",
        "#FDE724",
    ]
    grid = chart["model"]["dataset"]["grids"][image["grid"]]["values"]
    labels = {(p["gid"], p["prop"]): p["value"] for p in patches}
    assert labels["axes_0.xticks", "rotation"] == 90
    with (FIXTURES / "flights.csv").open(newline="") as stream:
        records = list(csv.DictReader(stream))
    assert len(records) == 144
    observed = {
        (labels[f"axes_0.xticklabels_{x}", "text"], labels[f"axes_0.yticklabels_{y}", "text"]): v
        for y, row in enumerate(grid)
        for x, v in enumerate(row)
    }
    assert observed == {(r["year"], r["month"][:3]): int(r["passengers"]) for r in records}


def test_heatmap_needs_the_referenced_matrix_object_and_an_enabled_fill():

    raw = (FIXTURES / "flights.opju").read_bytes()
    graphs, _, _ = opju.read_graphs(raw)
    _, _, (start,), stop = graphs[0]
    [(_, at, end)] = opju.plot_headers(raw, start, stop)
    for offset, value in ((4, bytes([9, 0])), (19, bytes(1))):
        copy = bytearray(raw)
        record = copy[at:end]
        originwrite._replace_sparse(record, offset, value)
        copy[at:end] = record
        with pytest.raises(opju.OriginFormatError, match="matrix plot"):
            originchart.import_page(bytes(copy), ENGINE)


def test_native_palette_respects_the_table_and_enclosing_record_lengths():

    raw = (FIXTURES / "flights.opju").read_bytes()
    fields = {}
    _, chart, _, _ = originchart.import_page(raw, ENGINE, fields=fields)
    span, table, _ = fields["series:plot1", "cmap"]
    assert fields["colorbar:plot1", "cmap"] == fields["series:plot1", "cmap"]
    _, start = opju.varint(raw, span[0])
    body = opju.sparse(raw[start : span[1]], 0, table.expanded_size)
    tag_size = table.length_fields[-1]
    spec = chart["model"]["series"][0]["image_spec"]

    def colors(raw):
        return originmatrix.palette(opju.plot_settings(raw, 0, len(raw)))

    def extension(buf):
        packet = originwrite._literal_runs(buf)
        return b"\0" + originwrite._varbytes(len(packet)) + packet

    # The property list from OriginLab's Heatmap with Group stores a separate
    # worksheet reference. Even a length-changing palette edit must leave it alone.
    properties = (
        bytes.fromhex("010b53595354454d0300ce0201d0020603")
        + b"\x0b175|Book1_B\x0653|VM1\x0633|VM1\0\0\0\0"
    )
    prefix = originwrite._varbytes(len(properties)) + properties + b"\n"
    separate = prefix + raw[slice(*span)]
    initial, located = colors(separate)
    assert located.span == (len(prefix), len(separate))
    rewritten = originwrite._rewrite_palette(
        separate,
        located,
        dict(
            name="plasma",
            colors=initial["colors"],
            under="#112233",
            over="#445566",
        ),
    )
    replaced = separate[: located.span[0]] + rewritten
    changed, _ = colors(replaced)
    assert changed == {**initial, "palette": "plasma", "under": "#112233", "over": "#445566"}
    assert replaced.startswith(prefix)
    with pytest.raises(opju.OriginFormatError, match="property list"):
        colors(prefix[:-1])

    # The v118 child in a grouped heatmap follows a counted list of dataset
    # bindings. Verify a relocation without relying on the v114 child's offset.
    parent = table.length_fields[2] + 4
    child = table.length_fields[3] + 4
    bound = bytearray(body)
    struct.pack_into("<H", bound, child + 4, 118)
    bindings = struct.pack("<6I", 175, 4, 53, 2, 33, 2)
    struct.pack_into("<II", bound, parent + 8, 4 + len(bindings), 3)
    for pos in table.length_fields[:3]:
        size = struct.unpack_from("<I", bound, pos)[0]
        struct.pack_into("<I", bound, pos, size + len(bindings))
    bound[parent + 16 : parent + 16] = bindings
    packet = extension(bound)
    _, table118 = colors(packet)
    rewrite = originwrite._rewrite_palette(
        packet,
        table118,
        dict(name="plasma", colors=initial["colors"], under="#112233", over="#445566"),
    )
    assert colors(b"\0" + rewrite)[0] == changed
    struct.pack_into("<I", bound, parent + 12, 4)
    packet = extension(bound)
    _, inconsistent = colors(packet)
    assert not inconsistent.length_fields

    # A damaged parent still allows reading the palette. Changing the filename
    # length would invalidate that parent, so the native copy must fail.
    corrupt = bytearray(body)
    struct.pack_into("<I", corrupt, table.length_fields[1], 0)
    packet = extension(corrupt)
    values, actual = colors(packet)
    assert values["colors"] == spec["colors"]
    with pytest.raises(opju.OriginFormatError, match="palette container"):
        originwrite._rewrite_palette(
            packet, actual, dict(name="plasma", colors=values["colors"], under="none", over="none")
        )
    # Unrelated bytes beyond the tagged object cannot supply missing colour rows.
    corrupt = bytearray(body)
    struct.pack_into("<I", corrupt, tag_size, 64)
    packet = extension(corrupt)
    with pytest.raises(opju.OriginFormatError, match="colour intervals"):
        colors(packet)


def test_box_statistics_and_raw_points_match_the_saved_page():
    from PIL import Image

    raw = (FIXTURES / "penguins_box.opju").read_bytes()
    _, chart, patches, omissions = originchart.import_page(raw, ENGINE)
    model = chart["model"]
    by_id = {s["id"]: s for s in model["series"]}
    columns = model["dataset"]["columns"]
    axis = model["axes"][0]
    assert axis["ylabel"] == "Body mass (g)" and omissions == ["box_layout"]
    labels = {(e["gid"], e["prop"]): e["value"] for e in patches}
    assert labels["axes_0.ylabel", "weight"] == "bold"
    assert labels["axes_0.ylabel", "fontfamily"] == "Arial"
    with (FIXTURES / "penguins.csv").open(newline="") as f:
        observations = list(csv.DictReader(f))
    # Compare the actual encoded coordinates with a separate OriginPro PNG.
    # Sampling all five horizontal lines catches a misplaced edge or whisker.
    with Image.open(FIXTURES / "penguins_box.png") as picture:
        image = picture.convert("RGB")
    ((_, page, _, _),), _, _ = opju.read_graphs(raw)
    scale = image.width / (opju.uint16(page, 35) * 72 / opju.uint16(page, 87))
    left, top, width, height = axis["rect"]
    for i, group in enumerate(("Adelie", "Chinstrap", "Gentoo"), 1):
        sid = f"plot{i}"
        assert labels[f"axes_0.xticklabels_{i - 1}", "text"] == group
        scatter = by_id[sid + "_observations"]
        ys, xs = columns[scatter["y"]], columns[scatter["x"]]
        actual = [
            float(row["body_mass_g"])
            for row in observations
            if row["species"] == group and row["body_mass_g"] not in ("NA", "")
        ]
        assert ys == actual
        assert len(xs) == len(ys) and min(xs) < i < max(xs)
        box, median = by_id[sid], by_id[sid + "_median"]
        lower, upper = by_id[sid + "_lower"], by_id[sid + "_upper"]
        positions = [columns[s["y"]][1] for s in (upper, box, median)]
        positions.extend((columns[box["y2"]][0], columns[lower["y"]][1]))
        cx = round(scale * (left + (i - 0.5) * width / 3))
        for value in positions:
            cy = round(scale * (top + (6500 - value) * height / 4000))
            assert (
                max(
                    sum(max(image.getpixel((x, row))) < 64 for x in range(cx - 95, cx + 96))
                    for row in range(cy - 2, cy + 3)
                )
                >= 50
            )
        assert columns[box["x"]] == [i - 0.25, i + 0.25]
        assert scatter["style"]["markeredgewidth"] == 0


def test_box_observation_edits_update_only_the_owning_native_statistics():

    raw = (FIXTURES / "penguins_box.opju").read_bytes()

    def open_bins(project):
        layout = {}
        _, state, _, _ = originchart.import_page(project, ENGINE, fields={}, layout=layout)
        return state["model"]["dataset"], layout, dict(layout["box_histograms"])

    before, layout, original = open_bins(raw)
    columns = before["columns"]
    edits = {"Book2_A": [6450, 2510, *columns["Book2_A"][2:]]}
    after = {"columns": {**columns, **edits, "plot1_lower": [3350, 2510, 2510, 2510]}}
    # Previously the Viewer displayed 341/342 observations after just the
    # first edit. One edit is above the stored bins and one is below them.
    copy = originwrite._assemble(raw, originworksheet.changes(raw, before, after, layout))
    restored, _, bins = open_bins(copy)
    assert restored == after
    lo, hi, step, count = struct.unpack_from("<3dI", bins["Book2_A"].histogram)
    assert (lo, hi, step, count) == (2400, 6600, 200, 21)
    stats = bins["Book2_A"].stats
    descriptive_length = struct.unpack_from("<I", stats, 8)[0]
    count_pos = 12 + descriptive_length
    assert struct.unpack_from("<I", stats, count_pos)[0] == count * 4
    counts = struct.unpack_from(f"<{count}I", stats, count_pos + 4)
    assert counts == tuple(
        sum(edge <= x < edge + step for x in edits["Book2_A"])
        for edge in range(int(lo), int(hi), int(step))
    )
    for key in ("Book2_B", "Book2_C"):
        assert bins[key].root == original[key].root

    # An older copy already contains the edited cell but still has the old
    # bins. The next edit to its observations repairs its stored counts too.
    rec, _ = layout["worksheet_views"]["Book2_A"]
    span, data = originworksheet._rewrite_column(raw, rec, {0: 6450})
    stale = originwrite._assemble(raw, {span: data})
    prior, old_layout, _ = open_bins(stale)
    fixed = originwrite._assemble(stale, originworksheet.changes(stale, prior, after, old_layout))
    assert open_bins(fixed)[2]["Book2_A"].root == bins["Book2_A"].root
    with pytest.raises(opju.OriginFormatError, match="bin budget"):
        original["Book2_A"].update_bins(columns["Book2_A"], [1e300, *columns["Book2_A"][1:]])


def test_box_uses_the_displayed_median_and_honours_its_visibility():

    raw = (FIXTURES / "penguins_box.opju").read_bytes()
    ((_, _, (start,), stop),), _, _ = opju.read_graphs(raw)
    _, _, end = next(opju.plot_headers(raw, start, stop))
    n, pos = opju.varint(raw, end)
    settings = pos + n + 1
    n, pos = opju.varint(raw, settings)
    limit = pos + n
    _, body = opju.varint(raw, limit + 1)
    # This independent field probe used the free Viewer's median-only control.
    changed = bytearray(raw)
    assert struct.unpack_from("<d", changed, body + 336)[0] == 3700
    struct.pack_into("<d", changed, body + 336, 3850)
    _, chart, _, _ = originchart.import_page(bytes(changed), ENGINE)
    cols = chart["model"]["dataset"]["columns"]
    assert cols["plot1_median"] == [3850, 3850] and cols["plot1_q3"] == [4000, 4000]
    assert not any("box_summary" in sr for sr in chart["model"]["series"])

    packet = raw[pos:limit]
    buf = opju.sparse(packet, 0, list(opju.sparse_tokens(packet))[-1][3])
    buf[244] &= ~16
    encoded = originwrite._literal_runs(buf)
    changed = originwrite._assemble(
        raw, {(settings, limit): originwrite._varbytes(len(encoded)) + encoded}
    )
    _, chart, _, _ = originchart.import_page(changed, ENGINE)
    ids = {s["id"] for s in chart["model"]["series"]}
    assert "plot1_median" not in ids and "plot2_median" in ids and "plot1_observations" in ids

    # An incomplete statistics section must not read from the next DataPlot.
    changed = bytearray(raw)
    struct.pack_into("<I", changed, body + 124, 0xFFFFFF00)
    with pytest.raises(opju.OriginFormatError, match="statistics length"):
        originchart.import_page(bytes(changed), ENGINE)


def _box_layer_settings(raw):

    ((_, _, (start,), stop),), _, _ = opju.read_graphs(raw)
    [end] = [
        end for h, _, end in opju.framed_prefixes(raw, start, stop, 77) if h[70:77] == b"__BCO2\0"
    ]
    length, at = opju.varint(raw, end + 2)
    frame = at + length
    size, at = opju.varint(raw, frame + 1)
    packed, at = opju.varint(raw, at)
    cfg = opju.lz4_object(raw, frame, stop, limit=8192)

    def change(payload):
        # A literal-only LZ4 block lets the test vary one flag in the real layer.
        whole, extra = divmod(size - 15, 255)
        block = b"\xf0" + b"\xff" * whole + bytes([extra]) + payload
        new = b"\x81" + originwrite._varbytes(size) + originwrite._varbytes(len(block)) + block
        return originwrite._assemble(raw, {(frame, at + packed): new})

    return cfg, change


def test_box_layer_settings_are_read_from_the_selected_graph():
    raw = (FIXTURES / "penguins_box.opju").read_bytes()
    cfg, change = _box_layer_settings(raw)
    assert (
        originchart.import_page(change(cfg), ENGINE)[1] == originchart.import_page(raw, ENGINE)[1]
    )
    cfg[13] = 0
    with pytest.raises(opju.OriginFormatError, match="box layer drawing mode"):
        originchart.import_page(change(cfg), ENGINE)


def test_horizontal_box_stroke_length_is_independent_of_group_box_height():

    raw = (FIXTURES / "originlab/BarStick.opju").read_bytes()
    cfg, change = _box_layer_settings(raw)
    struct.pack_into("<I", cfg, 88, 25)
    shorter = change(cfg)
    ((_, _, (start,), stop),), _, _ = opju.read_graphs(raw)
    _, at, end = next(opju.plot_headers(raw, start, stop))
    header = bytearray(raw[at:end])
    originwrite._replace_sparse(header, 20, bytes([25]), allow_resize=True)
    frame, _ = opju.record_frame(raw, at)
    narrower = originwrite._assemble(
        raw, {(frame, end): b"\x80" + opju.encode_varint(len(header)) + header}
    )
    for source, stroke, half_box in ((raw, 0.4, 0.2), (shorter, 0.2, 0.2), (narrower, 0.4, 0.1)):
        _, chart, _, _ = originchart.import_page(source, ENGINE)
        model = chart["model"]
        boxes, *events = model["series"]
        assert model["dataset"]["columns"][boxes["region"]["radius_y"]] == [half_box] * 5
        assert [sr["event_span"] for sr in events] == [{"axis": "y", "length": stroke}] * 5
    struct.pack_into("<I", cfg, 88, 257)
    with pytest.raises(opju.OriginFormatError, match="horizontal box spacing"):
        originchart.import_page(change(cfg), ENGINE)


def test_lz4_object_bounds_overlapping_matches_and_invalid_offsets():
    def frame(payload):
        return bytes([129, 13, len(payload)]) + payload

    encoded = frame(b"\x13a\x01\0\x50vwxyz")
    assert opju.lz4_object(encoded, 0, len(encoded), limit=13) == b"aaaaaaaavwxyz"
    for bad in (frame(b"\x13a\0\0\x50vwxyz"), frame(b"\xf0\xff"), encoded[:-1]):
        with pytest.raises(opju.OriginFormatError):
            opju.lz4_object(bad, 0, len(bad), limit=13)


def test_native_grid_color_comes_from_the_displayed_field_and_keeps_axes_separate():

    raw = (FIXTURES / "iris.opju").read_bytes()
    layout = {}
    originchart.import_page(raw, ENGINE, layout=layout)
    # The official Line with Grid Lines template renders the colour at 362.
    # A controlled native Viewer copy changing only the duplicate at 146 retained its colour.
    frame, start, end = layout["grid_frames"]["y_minor"]
    record = bytearray(raw[start:end])
    for offset, value in (
        (38, b"\x80"),
        (146, bytes.fromhex("cc000001")),
        (362, bytes.fromhex("1967b201")),
    ):
        originwrite._replace_sparse(record, offset, value, allow_resize=True)
    packet = b"\x80" + originwrite._varbytes(len(record)) + record
    copied = originwrite._assemble(raw, {(frame, end): packet})
    _, chart, _, _ = originchart.import_page(copied, ENGINE)
    styles = chart["model"]["axes"][0]["gridlines"]
    assert styles["y_minor"] == dict(visible=True, color="#1967B2", linestyle="--", linewidth=0.3)
    assert all(not styles[key]["visible"] for key in ("x_minor", "x_major", "y_major"))


def test_linked_captions_follow_column_ids_and_keep_their_native_formulas():

    raw = (FIXTURES / "iris.opju").read_bytes()
    fields = {}
    _, source, defaults, _ = originchart.import_page(raw, ENGINE, fields=fields)
    formulas = {
        "axes_0.xlabel": "X: %(2X,@LA)",
        "axes_0.ylabel": "%(6Y,@LM)",
        "axes_0.legend.texts_1": "%(1.3Y,@LS) / %(3,@LL)",
        "axes_0.legend.texts_3": "%(1,@LM)",
    }
    changes = [dict(gid=gid, prop="text", value=value) for gid, value in formulas.items()]
    linked = originwrite.prepare(raw, fields, {}, defaults, defaults + changes)
    fields = {}
    _, model, defaults, omissions = originchart.import_page(linked, ENGINE, fields=fields)
    assert not omissions
    assert model["model"]["dataset"] == source["model"]["dataset"]
    axes = model["model"]["axes"][0]
    assert (axes["xlabel"], axes["ylabel"]) == ("X: versicolor_x", "Pooled linear fit")
    entries = model["binding"]["legend"][0]["entries"]
    assert [chartmodel.legend_caption(e, model["model"]["column_metadata"]) for e in entries] == [
        "Setosa",
        "F / Virginica",
        "Virginica",
        "Setosa",
    ]
    assert [e["series"] for e in entries] == ["plot1", "plot2", "plot3", "plot6"]

    no_op = dict(gid="axes_0.legend.texts_3", prop="text", value="Setosa")
    assert originwrite.prepare(linked, fields, {}, defaults, defaults + [no_op]) == linked
    rename = dict(gid="axes_0.legend.texts_1", prop="text", value="第三组")
    saved = originwrite.prepare(linked, fields, {}, defaults, defaults + [rename])
    _, reopened, _, _ = originchart.import_page(saved, ENGINE)
    assert reopened["binding"]["legend"][0]["entries"][1]["label"] == "第三组"
    assert formulas[rename["gid"]].encode() not in saved
    for gid, formula in formulas.items():
        if gid != rename["gid"]:
            assert formula.encode() in saved


@pytest.mark.parametrize(
    ("reference", "expected"),
    [
        ("%(1,@WT,C,L) / %(1,@WT,3,L)", "Energy / Energy"),
        ("%(2,@WT,d,L)", "Label"),
        ("%(1,@WT,C,U)", ""),
        ("%(1,@WT,C,L) / %(1,@WT,Unknown,L)", None),
    ],
)
def test_worksheet_reference_uses_the_plot_sheet_and_physical_column(reference, expected):

    raw = (FIXTURES / "originlab/EnergyDiagram.opju").read_bytes()
    fields = {}
    _, _, defaults, _ = originchart.import_page(raw, ENGINE, fields=fields)
    # Both sheets have C. Its long name is Label in Sheet1 and Energy in
    # PlotData, the sheet owning these two plots. D is an unplotted label column.
    change = dict(gid="axes_0.ylabel", prop="text", value=reference)
    candidate = originwrite.prepare(raw, fields, {}, defaults, [*defaults, change])
    _, chart, _, omissions = originchart.import_page(candidate, ENGINE)
    assert chart["model"]["axes"][0]["ylabel"] == (reference if expected is None else expected)
    assert ("unresolved_caption" in omissions) == (expected is None)


def test_unsupported_reference_keeps_the_entire_caption_and_reports_it():

    raw = (FIXTURES / "iris.opju").read_bytes()
    fields = {}
    _, _, defaults, _ = originchart.import_page(raw, ENGINE, fields=fields)
    value = "%(1,@LS) / %(2.1Y,@LA)"
    saved = originwrite.prepare(
        raw, fields, {}, defaults, defaults + [dict(gid="axes_0.xlabel", prop="text", value=value)]
    )
    _, chart, _, omissions = originchart.import_page(saved, ENGINE)
    assert chart["model"]["axes"][0]["xlabel"] == value
    assert "unresolved_caption" in omissions


def test_automatic_title_keeps_first_plots_worksheet_column_when_other_header_changes():
    raw = (FIXTURES / "originlab/EnergyDiagram.opju").read_bytes()
    # The two floating endpoints have independent worksheet columns named Energy.
    records = originchart.select_page(raw, None)[2]
    (start, end), label = opju.worksheet_label_packet(raw, records["Book1_C@2"].labels)
    assert label == b"Energy\0"
    renamed = raw[:start] + raw[start:end].replace(b"Energy", b"Height") + raw[end:]
    for source in (raw, renamed):
        _, chart, _, notes = originchart.import_page(source, ENGINE)
        axis = chart["model"]["axes"][0]
        assert axis["ylabel"] == "Energy"
        assert axis["axis_label_links"]["y"]["column"] == "Book1_B@2"
        assert "caption_defaults" not in notes


def test_implicit_x_title_in_a_mixed_layer_keeps_its_first_plots_row_source():
    raw = (FIXTURES / "originlab/BeAfBar.opju").read_bytes()
    _, chart, _, notes = originchart.import_page(raw, ENGINE)
    first, second, inset = chart["model"]["axes"]
    assert first["ylabel"] == second["ylabel"] == "Student"
    # The first two plots in the inset use implicit row positions. The two
    # later scatter overlays have worksheet X columns of their own.
    assert inset["xlabel"] == "% (?X)"
    assert inset["axis_label_links"] == {
        "y": dict(column="Book1_E@2", fallback="E", include_unit=True, prefer_comment=False)
    }
    assert not {"unresolved_caption", "caption_defaults"}.intersection(notes)


def test_both_top_titles_of_the_mirrored_bar_layers_are_shown():
    # Origin 2027 draws both. The mirrored layer's title differs only by a
    # header bit that does not hide it.
    raw = (FIXTURES / "originlab/BeAfBar.opju").read_bytes()
    _, chart, overrides, _ = originchart.import_page(raw, ENGINE)
    titles = {
        f"fig.texts_{i}": text["text"]
        for i, text in enumerate(chart["model"]["texts"])
        if text["id"].endswith("axis_title_x_top")
    }
    assert sorted(titles.values()) == ["Post-module Score", "Pre-module Score"]
    hidden = {p["gid"] for p in overrides if p["prop"] == "visible" and p["value"] is False}
    assert not hidden & set(titles)


@pytest.mark.parametrize(
    ("name", "page", "columns"),
    [
        ("HorBox", "Graph2", [{"x": "Book1_A"}]),
        ("IShape", "Graph1", [{"y": "Book1_A"}]),
        ("ViolinSplitConf", "Graph1", [{"y": "Book1_A@2"}, {"y": "Book1_B@2"}]),
        ("StackedColMultiP", "Graph1", [{"x": "Book1_A@2", "y": "Book1_B@2"}]),
        (
            "waterfallinset",
            "Graph2",
            [{"x": "Book1_A", "y": "Book1_B"}, {"x": "Book1_A@3", "y": "Book1_B@3"}],
        ),
    ],
)
def test_automatic_titles_keep_their_plotted_header_in_each_layer(name, page, columns):
    raw = (FIXTURES / "originlab" / (name + ".opju")).read_bytes()
    _, chart, _, notes = originchart.import_page(raw, ENGINE, page=page)
    assert "caption_defaults" not in notes
    model = chart["model"]
    for axis, owners in zip(model["axes"], columns, strict=True):
        assert {dim: part["column"] for dim, part in axis["axis_label_links"].items()} == owners
        for dim, key in owners.items():
            values = chartmodel.edited_depth_headers(model, {key: {"label": "Field", "unit": "kg"}})
            assert chartmodel.axis_label(axis, dim, values) == "Field (kg)"


@pytest.mark.parametrize(
    ("name", "page", "index", "dim", "column", "baseline"),
    [
        ("HorBox", "Graph2", 0, "x", "A", 4625),
        ("BeAfBar", "Graph1", 2, "y", "E", 2391),
        ("ViolinSplitConf", "Graph1", 0, "y", "A", 767),
        ("ViolinSplitConf", "Graph1", 1, "y", "B", 933),
        ("StackedColMultiP", "Graph1", 0, "y", "B", 961),
    ],
)
def test_shown_worksheet_title_baseline_matches_viewer(name, page, index, dim, column, baseline):
    from xml.etree import ElementTree

    from tavotto import app, svgscene
    from tavotto.engine import chartprofile, svgchart

    raw = (FIXTURES / "originlab" / (name + ".opju")).read_bytes()
    source, chart, patches, _ = originchart.import_page(raw, ENGINE, page=page)
    model = chart["model"]
    key = model["axes"][index]["axis_label_links"][dim]["column"]
    label = "Ref" + column
    model["column_metadata"] = chartmodel.edited_depth_headers(
        model, {key: dict(label=label, unit="kg")}, chart["binding"]
    )
    gid = f"axes_{index}.{dim}label"
    drawn = svgchart.scaffold_fragment(
        model,
        app._chart_source_frame(source, svgscene.scene_inventory(source)),
        patches=[*patches, dict(gid=gid, prop="visible", value=True)],
        render_profile=chartprofile.NATIVE_PROFILE,
        legend=chart["binding"].get("legend", []),
    )
    title = ElementTree.fromstring(drawn["fragment"]).find(f".//*[@id='{gid}']/{{*}}text")
    assert title.text == label + " (kg)"
    # Viewer 10.4 Copy Page, EMR_EXTTEXTOUTW at 600 dpi. Measure perpendicular
    # to the baseline, independent of the width of the substituted typeface.
    normal = "y" if dim == "x" else "x"
    assert float(title.get(normal)) == pytest.approx(baseline * 72 / 600, abs=0.6)


def test_tick_caption_edits_require_the_original_locator_and_consistent_owners():
    raw = (FIXTURES / "originlab/DistBoxData.opju").read_bytes()
    _, chart, defaults, _ = originchart.import_page(raw, ENGINE)
    model = chart["model"]
    edit = dict(gid="axes_0.yticklabels_0", prop="text", value="Batch A")
    metadata, rest = chartmodel.resolve_tick_captions(model, [*defaults, edit])
    assert metadata["Book1_A"]["label"] == "Batch A" and rest == defaults
    assert "column_metadata" not in model
    for axis in model["axes"]:
        assert chartmodel.axis_label(axis, "x", metadata) == "Batch A"
    changed = [*defaults, edit, dict(gid="axes_0.yticks", prop="major_values", value=[2, 3, 4])]
    assert chartmodel.resolve_tick_captions(model, changed) == ({}, changed)
    with pytest.raises(chartmodel.ChartModelError, match="conflicting names"):
        chartmodel.resolve_tick_captions(
            model, [*defaults, edit, dict(edit, gid="axes_1.yticklabels_0", value="Other")]
        )


def test_qualified_legend_reads_the_second_plot_in_the_other_layer():

    raw = (FIXTURES / "originlab/StackedColMultiP.opju").read_bytes()
    graph = originchart.select_page(raw, "Graph2")[0]
    changes = {}
    for i, (start, end) in enumerate(zip(graph[2], [*graph[2][1:], graph[3]], strict=True), 1):
        locations = {}
        texts = originchart._texts(raw, start, end, locations, {})
        first = texts["Legend"][0].splitlines()[0]
        assert first == r"\l(3) %(3)"
        record = locations["Legend"][0]
        a, z = record
        formula = f"Layer{i} from %({3 - i}.2Y,@LS)"
        changes[record] = originwrite._rewrite_text(
            raw[a:z], {(first.index("%"), len(first)): formula.encode()}
        )
    edited = originwrite._assemble(raw, changes)
    _, chart, _, _ = originchart.import_page(edited, ENGINE, page="Graph2")
    # Origin Viewer's two native legends use F and C. The symbols continue to
    # belong to the third DataPlot of each legend's own graph layer.
    entries = [legend["entries"][0] for legend in chart["binding"]["legend"]]
    assert [(entry["series"], entry["label"]) for entry in entries] == [
        ("layer1_plot3", "Layer1 from F"),
        ("layer2_plot3", "Layer2 from C"),
    ]


def test_worksheet_label_packets_are_bounded_and_follow_the_formula():
    # A worksheet formula may be absent or present; it is never evaluated.
    body = "应力\r\nMPa\r\nMeasured mass\nSecond line".encode() + b"\0"
    packet = bytes([len(body) + 2, 4]) + body[:4] + bytes([len(body) - 4]) + body[4:] + b"\n"
    for formula in (b"\0", b"\x04test\n"):
        raw = formula + packet + b"unrelated bytes"
        stop = len(formula + packet)
        record = opju.WorksheetHeader("Book", "Sheet", "B", 0, stop)
        assert opju.worksheet_labels(raw, record) == (
            "B",
            "应力",
            "MPa",
            "Measured mass\nSecond line",
        )
        with pytest.raises(opju.OriginFormatError):
            opju.worksheet_labels(raw, opju.WorksheetHeader("Book", "Sheet", "B", 0, stop - 1))
    for invalid in (b"\x04test", b"\0\x05\x04ABC\0!", b"\x00\x03\x02AB\n"):
        with pytest.raises(opju.OriginFormatError):
            opju.worksheet_labels(
                invalid, opju.WorksheetHeader("Book", "Sheet", "B", 0, len(invalid))
            )


@pytest.mark.parametrize(
    "title_flags,alternate,extended,expected_y,first_entry",
    [
        (0xD0, False, False, "Response (kg)", "Measured mass"),
        (0x90, False, False, "Response (kg)", "Response (kg)"),
        (0x10, True, False, "Response", "B"),
        (0x50, True, False, "Measured mass", "Response"),
        (0xD0, False, True, "Response (kg)", '[Book1]Measurements!Col("Response")[3:10]'),
        (0x90, True, True, "Response (kg)", "Response - Measured mass"),
    ],
)
def test_caption_uses_native_page_options(
    title_flags, alternate, extended, expected_y, first_entry
):
    # Each combination was isolated with the same column and the same plot in Origin Viewer.
    page = bytearray(195)
    page[135], page[136], page[56] = title_flags, int(alternate), 8 if extended else 0
    header = opju.WorksheetHeader("Book1", "Measurements", "B", 0, 0)
    values = ("B", "Response", "kg", "Measured mass\nSecond line")
    curve = (None, "X", "Y", 2, 10)

    def render(text):
        omissions = []
        result = originchart._caption(
            text, [curve], lambda _: (header, values), page, "@LA - @LM", omissions
        )
        assert not omissions
        return result

    assert render("%(?Y)") == expected_y
    assert render("%(1)") == first_entry
    assert render("%(1Y,@LS)") == "B"


def test_custom_legend_format_is_selected_from_its_own_page_property_group():
    def packet(body):
        return bytes([len(body)]) + body + b"\n"

    # An unrelated property string can contain the same bytes as a legend record.
    legend = bytes.fromhex("7401980203") + b"\x07@LC-@LL" + bytes.fromhex("920303000000")
    other = bytes.fromhex("ce02018a0303") + bytes([len(legend)]) + legend + b"\0\0"
    options = b"\x01\x0bSYSTEM\x03\0"
    for groups in (legend + other, other + legend):
        raw = packet(b"Window name\0") + packet(options + groups + b"\0")
        assert opju.legend_custom_format(raw, (0, len(raw))) == "@LC-@LL"
    wrong = b"\0" + packet(options + other + b"\0")
    with pytest.raises(opju.OriginFormatError):
        opju.legend_custom_format(wrong, (0, len(wrong)))
    with pytest.raises(opju.OriginFormatError):
        opju.legend_custom_format(raw, (0, len(raw) - 1))


def test_custom_legend_reads_named_siblings_and_only_the_top_level_legend_group():
    def packet(body):
        return opju.encode_varint(len(body)) + body + b"\n"

    def legend(text):
        return bytes.fromhex("7401980203") + bytes([len(text)]) + text + b"\0\0"

    system = b"\x0bSYSTEM\x03\0"
    # One decoy is opaque data, another is a real but nested legend group.
    decoy = system + legend(b"other")
    before = b"\x07TREE\x05\x01" + bytes([len(decoy)]) + decoy + b"\0"
    child = (
        bytes.fromhex("11010202") + bytes(8) + bytes.fromhex("04040000") + legend(b"child") + b"\0"
    )

    def read(groups, *, prefix=before):
        raw = b"\0" + packet(b"\x01" + prefix + system + groups + b"\0")
        return opju.page_legend_template(raw, (0, len(raw)))

    actual = legend(b"@LP1 / @LP2")
    for groups, prefix in ((child + actual, before), (actual, before), (child + actual, b"")):
        assert read(groups, prefix=prefix) == opju.PageLegendTemplate("@LP1 / @LP2", False)
    assert read(actual, prefix=b"") == opju.PageLegendTemplate("@LP1 / @LP2", True)
    later = bytes.fromhex("11010206") + b"\x02ab\0\0"
    assert read(actual + later, prefix=b"") == opju.PageLegendTemplate("@LP1 / @LP2", True)
    assert read(actual + later) == opju.PageLegendTemplate("@LP1 / @LP2", False)
    for groups in (child, actual + actual, actual[:-2], bytes.fromhex("1101027f") + actual):
        with pytest.raises(opju.OriginFormatError):
            read(groups)
    with pytest.raises(opju.OriginFormatError):
        read(actual, prefix=b"\x07TREE\x05\x01\x7f")

    raw = (FIXTURES / "originlab/2YsWaterfall3D.opju").read_bytes()
    *_, properties = originchart.select_page(raw, "Graph1")
    assert opju.page_legend_template(raw, properties["Graph1"]) == opju.PageLegendTemplate(
        "@LA - @LC", False
    )


def test_empty_page_template_uses_the_plotted_columns_comment_name_or_short_name():

    raw = (FIXTURES / "originlab/StackedColMultiP.opju").read_bytes()
    *_, records, properties = originchart.select_page(raw, "Graph2")
    size, pos = opju.varint(raw, properties["Graph2"][0])
    start = pos + size + bool(size)
    size, pos = opju.varint(raw, start)
    packet = raw[pos : pos + size]
    assert packet.count(b"\x04@LP2") == 1
    packet = packet.replace(b"\x04@LP2", b"\0")
    changes = {(start, pos + size): opju.encode_varint(len(packet)) + packet}
    for key, rows in (
        ("B", b"\r\nkg"),
        ("C", b"Weight\r\ng"),
        ("D", b"Intensity\r\nmV\r\nMeasured D\r\nSecond line"),
    ):
        span, _ = opju.worksheet_label_packet(raw, records[f"Book1_{key}@2"].labels)
        value = originwrite._literal_runs(rows + b"\0")
        changes[span] = opju.encode_varint(len(value)) + value + b"\n"
    source = originwrite._assemble(raw, changes)

    def labels(mode):
        _, chart, _, _ = originchart.import_page(
            source, ENGINE, page="Graph2", layout={}, legacy_caption_mode=mode
        )
        return [[e["label"] for e in legend["entries"]] for legend in chart["binding"]["legend"]]

    # Official Viewer omits units and takes only the first line of the comment.
    assert labels(None) == [["Measured D", "Weight", "B"], ["G", "F", "E"]]
    assert labels("flat_templates") == [[""] * 3] * 2

    # The two archived readers displayed different titles for the same native string.
    fields = {}
    _, _, base, _ = originchart.import_page(source, ENGINE, page="Graph2", fields=fields)
    formula = "%(3) | %(1,@WT,D,L)"
    edited = originwrite.prepare(
        source, fields, {}, base, [*base, dict(gid="text:layer1_note1", prop="text", value=formula)]
    )
    for mode, expected in (
        (None, "Measured D | Intensity"),
        ("flat_templates", " | Intensity"),
        ("numbered_columns", formula),
        ("local_layers", formula),
    ):
        _, chart, _, _ = originchart.import_page(
            edited, ENGINE, page="Graph2", layout={}, legacy_caption_mode=mode
        )
        assert chart["model"]["texts"][0]["text"] == expected


def test_page_template_resolves_panel_title_when_all_its_legend_rows_are_literal():

    raw = (FIXTURES / "originlab/StackedColMultiP.opju").read_bytes()
    fields = {}
    _, _, base, _ = originchart.import_page(raw, ENGINE, page="Graph2", fields=fields)
    edits = [
        dict(gid=f"axes_0.legend.texts_{i}", prop="text", value=name)
        for i, name in enumerate(("Third", "Second", "First"))
    ]
    edits.append(dict(gid="text:layer1_note1", prop="text", value="Owner %(2)"))
    source = originwrite.prepare(raw, fields, {}, base, [*base, *edits])
    for mode, expected in ((None, "Owner 2"), ("flat_templates", "Owner %(2)")):
        _, chart, _, omissions = originchart.import_page(
            source, ENGINE, page="Graph2", layout={}, legacy_caption_mode=mode
        )
        assert [t["text"] for t in chart["model"]["texts"]] == [expected, "G2"]
        assert [e["label"] for e in chart["binding"]["legend"][0]["entries"]] == [
            "Third",
            "Second",
            "First",
        ]
        if mode is None:
            assert "unresolved_caption" not in omissions


def test_text_header_uses_displayed_rgb_and_keeps_the_older_palette_slot():

    raw = (FIXTURES / "iris.opju").read_bytes()
    fields = {}
    _, chart, baseline, _ = originchart.import_page(raw, ENGINE, fields=fields)
    note = chart["model"]["texts"][0]
    assert note["color"] == "#333333"
    (h, e), offset, _ = fields["text:note1", "color"]
    assert offset == 107 and opju.color(opju.sparse(raw[h:e], 0, 55), 51) == "#404040"
    edits = baseline + [dict(gid="text:note1", prop="color", value="#8A22C4")]
    saved = originwrite.prepare(raw, fields, {}, baseline, edits)
    new_fields = {}
    _, new_chart, _, _ = originchart.import_page(saved, ENGINE, fields=new_fields)
    assert new_chart["model"]["texts"][0]["color"] == "#8A22C4"
    (h, e), _, _ = new_fields["text:note1", "color"]
    assert opju.color(opju.sparse(saved[h:e], 0, 55), 51) == "#404040"


def test_native_label_percentages_and_whole_font_runs_survive_edits():

    native = r"\b(\p150(\p50(%(1Y,@LA))))".encode()
    label = origintext.parse(native.decode())
    assert label.fontsize(22) == 16.5
    assert native[slice(*label.span)] == b"%(1Y,@LA)"
    assert origintext.edited(native, 22, {"fontsize": 16.5, "weight": "bold"}) == (native, 22)
    changed, base = origintext.edited(
        native,
        22,
        {"fontsize": 18.75, "weight": "normal", "style": "italic", "fontfamily": "Arial"},
    )
    out = origintext.parse(changed.decode())
    assert (out.text, out.fontsize(base), out.style) == (
        "%(1Y,@LA)",
        18.75,
        {"style": "italic", "fontfamily": "Arial"},
    )
    with pytest.raises(opju.OriginFormatError):
        origintext.edited(native, 22, {"fontfamily": "Calibri(Body)"})
    with pytest.raises(opju.OriginFormatError):
        origintext.parse(r"\b(first) and second")


@pytest.mark.parametrize(
    "selector,expected", [(2, "#FF0000"), (24, "#404040"), (0x1000800, "#FF0700")]
)
def test_origin_text_run_uses_the_one_based_native_color_selector(selector, expected):

    label = origintext.parse(rf"\c{selector}(word)")
    assert label.style["color"] == expected
    payload, _ = origintext.edited(rf"\c{selector}(word)".encode(), 22, {"color": "#00ff80"})
    assert origintext.parse(payload.decode()).style["color"] == "#00FF80"


@pytest.mark.parametrize(
    "native, displayed",
    [
        (r"R\-(1-2)", "R₁₋₂"),
        (r"Angle (\g(\(a176)))", "Angle (°)"),
        (r"\g(\(a177))", None),
        (r"\+([5],[6])Ga", "[⁵],[⁶]Ga"),
        (r"\g(\f:Default: Arial(Ga1\-((500-air))))", "Ga1₍₅₀₀₋ₐᵢᵣ₎"),
        (r"Ga1\-((650))-H\-(2(650))", "Ga1₍₆₅₀₎-H₂₍₆₅₀₎"),
        (r"J\-(ij )(meV)", "Jᵢⱼ (meV)"),
        (r"T\-(s) |R\-(ij)| \g(n)\-(peak)", "T_s |R_(ij)| ν_(peak)"),
        (r"m\+(n) cm\+(-1)", "m^n cm⁻¹"),
        (r"\+([5],6])Ga", None),
        (r"I\-(0.8)Br\-(0.2)", "I₀.₈Br₀.₂"),
        (r"Wavenumber (cm\+(-1)\(41)", "Wavenumber (cm⁻¹)"),
        (r"2\g(q) \(40)degrees)", "2θ (degrees)"),
        (r"2\f:g(θ) (degrees)", "2θ (degrees)"),
        (r"\f:g(not greek)", None),
        (r"\g(\f:默认: Times New Roman(F)\f:Times New Roman(requency))", "Frequency"),
        (r"\b(2\f:Symbol(\g(q )\(40)\f:Default: Arial(degree\(41))))", "2θ (degree)"),
        (r"IrO(OH)\-(x)@ SiO\-(2)", "IrO(OH)ₓ@ SiO₂"),
        (r"\b(E)\=(\p106(\b(2g)),\p106(\b(1)))", "E_(2g)¹"),
        (r"\b(A)\=(\p106(\b(1g)),)", "A_(1g)"),
        (r"A\=(m,1,2)", None),
        (r"\b(I\+(3)))(x", None),
        (r"\b(\p126(\f:Times New Roman(\p108(c)\(41))))", "c)"),
        (r"\i(\(40)a)", "(a"),
        (r"(a \b(x)", None),
        (r"\g(\i(n)) / Hz", "ν / Hz"),
        (r"\g(\f:Symbol(\i(c)\f:Arial(\-(\i(M))\i(') / cm\+(3)mol\+(-1))))", "χ_M' / cm³mol⁻¹"),
        (r"\p118(\f:Arial(\(40)2K\(41)))\g(\f:Arial(12K))", "(2K)12K"),
        (r"\i(α)\-(xy) (m)", "α_(xy) (m)"),
        (r"\f:Arial(\b(A (Å)))\p75( )\g(w)", "A (Å) ω"),
        (r"\f:默认: 宋体(\p86(F:fast transition))", "F:fast transition"),
        (r"\l(1)\i(visible)", None),
        (r"\b(A)\t(unknown)", None),
        (r"\b(a)\g(u", None),
        (r"\g(\f:Wingdings(C))", None),
        (r"\g(j)", None),
        (r"\b(%(?X))", None),
        (r"\b($(c))", None),
        (r"\i(" * 1000 + "x" + ")" * 1000, None),
    ],
)
def test_only_unambiguous_scientific_runs_get_plain_previews(native, displayed):
    preview = origintext.inline_caption(native, 1)
    assert (preview and preview.text) == displayed


def test_stacked_label_uses_a_shared_ink_and_keeps_its_source_runs():
    native = r"\p145(\c19548912(R)\=(\c19548912(total),))\p145(\c19548912( 1))"
    preview = origintext.inline_caption(native, 1)
    assert preview.text == "Rₜₒₜₐₗ 1"
    assert preview.style == {"color": "#EF4A2A"} and preview.fontsize(22) == 31.9
    assert not origintext.inline_caption(native.replace("19548912", "2", 1), 1).style
    assert not origintext.inline_caption(native + "x", 1).style
    other, size = origintext.edited(native.encode(), 22, {"color": "#314159"})
    changed = origintext.inline_caption(other.decode(), 1)
    assert changed.text == preview.text and changed.style == {"color": "#314159"}
    assert changed.fontsize(size) == 31.9
    restored, _ = origintext.edited(other, size, preview.style)
    assert restored == native.encode()


def test_multiline_note_keeps_only_a_shared_percentage_and_reserves_unbound_samples():
    native = "  " + r"\p118(\f:Arial(peak))" + "\r\n" + r"\l(2)\p118(   area)"
    preview = origintext.inline_caption(native, 1)
    assert preview.text == "  peak\n\u2003\u2003   area" and preview.fontsize(20) == 23.6
    assert origintext.inline_caption(native.replace("p118", "p80", 1), 1).fontsize(20) == 20
    assert origintext.inline_caption(native, 2) is None


def test_caption_emphasis_requires_every_visible_character_including_parentheses():
    assert origintext.inline_caption("\\b(Proportion)\r\n", 0).style == {"weight": "bold"}
    assert origintext.inline_caption(r"\i(\b(A))\i(B)", 0).style == {"style": "italic"}
    assert not origintext.inline_caption(r"\p112((\b(A)))", 0).style
    assert not origintext.inline_caption(r"\b(A)\(41)", 0).style


def test_mixed_native_caption_keeps_the_source_string_and_reports_partial_formatting():

    raw = (FIXTURES / "iris.opju").read_bytes()
    fields = {}
    _, source, defaults, _ = originchart.import_page(raw, ENGINE, fields=fields)
    expression = r"mass \b(before) correction"
    edit = dict(gid="axes_0.xlabel", prop="text", value=expression)
    saved = originwrite.prepare(raw, fields, {}, defaults, defaults + [edit])
    _, chart, _, notices = originchart.import_page(saved, ENGINE)
    assert chart["model"]["axes"][0]["xlabel"] == expression
    assert notices == ["text_appearance"]
    assert chart["model"]["dataset"] == source["model"]["dataset"]


def test_native_inherited_point_size_is_disclosed_and_can_be_replaced():

    raw = (FIXTURES / "iris.opju").read_bytes()
    _, _, (start,), stop = opju.read_graphs(raw)[0][0]
    locations = {}
    originchart._texts(raw, start, stop, locations, {})
    (a, e), _ = locations["XB"]
    n, pos = opju.varint(raw, a + 1)
    packet = opju.sparse(raw[pos : pos + n], 0, 1024, minimum=6)
    packet[4:6] = b"\xff\xff"
    packed = originwrite._literal_runs(packet)
    controlled = originwrite._assemble(
        raw, {(a, e): b"\x80" + originwrite._varbytes(len(packed)) + packed + raw[pos + n : e]}
    )
    fields = {}
    _, _, defaults, notices = originchart.import_page(controlled, ENGINE, fields=fields)
    assert "text_appearance" in notices
    size = next(e for e in defaults if (e["gid"], e["prop"]) == ("axes_0.xlabel", "fontsize"))
    assert size["value"] == origintext.INHERITED_SIZE_PT == 10
    saved = originwrite.prepare(
        controlled, fields, {}, defaults, defaults + [dict(size, value=15.5)]
    )
    _, _, after, notices = originchart.import_page(saved, ENGINE)
    assert dict(size, value=15.5) in after
    assert "text_appearance" not in notices


def _virtual_matrix_packets(selection, version=0x10004):

    uid, sheet = 246, 83
    group = bytearray(258)
    struct.pack_into("<7I", group, 0, 0x11111127, 0x10000, uid, 12, sheet, sheet, sheet)
    struct.pack_into("<II", group, 52, 0x11111133, 0x10005)
    struct.pack_into("<I", group, 65, 3)
    for offset, bounds, role in zip((69, 132, 195), selection, b"XYZ", strict=True):
        struct.pack_into("<II4iIBB", group, offset, 0x11111134, 0x10005, *bounds, 2, role, 0)
    native_range = b"\x01\x27\xc0\x11\x09" + group[4:13] + originwrite._literal_runs(group[13:])
    identity = struct.pack("<5I", 0x11111150, version, 1, 0, uid)
    compressed = b"\xf0\x05" + identity
    payload = (
        origingroupmatrix._VIRTUAL
        + struct.pack("<HI", len(compressed) + 4, len(identity))
        + compressed
        + b"\0"
    )
    vm = b"\x05\x01" + bytes(8) + opju.encode_varint(len(payload)) + payload + b"\n\0\0\0"
    return vm, native_range


def test_virtual_matrix_range_identity_and_named_dataset_links():

    selection = [(-4, 2, -4, 5), (0, 0, 3, 0), (0, 2, 3, 5)]
    vm, native_range = _virtual_matrix_packets(selection)
    rec = opju.ColumnRecord(0, len(vm), 16, 16, 0, 0, False, None)
    assert origingroupmatrix._ranges(vm + native_range, rec) == (83, selection)
    with pytest.raises(opju.OriginFormatError, match="identity"):
        origingroupmatrix._ranges(vm + native_range * 2, rec)
    with pytest.raises(opju.OriginFormatError):
        origingroupmatrix._ranges(vm + native_range[:-127], rec)
    with pytest.raises(opju.OriginFormatError, match="identity"):
        origingroupmatrix._ranges(
            vm.replace(struct.pack("<I", 246), struct.pack("<I", 247)) + native_range, rec
        )

    links = {33: "VM", 53: "VM", 175: "Data_B"}
    props = origingroupmatrix._LINK_LIST + b"\x03\x0533|VM\x0553|VM\x0a175|Data_B" + bytes(4)
    good = bytes([len(props)]) + props + b"\n"
    origingroupmatrix._check_link_names(good, 0, len(good), links)
    with pytest.raises(opju.OriginFormatError, match="dataset IDs"):
        origingroupmatrix._check_link_names(good.replace(b"Data_B", b"Data_A"), 0, len(good), links)


def test_group_gap_tracks_both_zoom_dimensions_and_frame_size():
    from matplotlib.figure import Figure

    from tavotto.engine import chartcells

    ax = Figure(figsize=(6, 4)).add_axes([0.1, 0.1, 0.8, 0.8])
    ax.set(xlim=(0, 4), ylim=(0, 2))
    cells = chartcells.draw(
        ax,
        [[1, 2, 3, 4], [5, 6, 7, 8]],
        [0, 4, 2, 0],
        {"x": ["A", "A", "B", "B"], "y": [1, 2], "gap_fraction": 0.10},
        None,
        None,
        {},
    )
    for xlim, ylim, width in [
        ((0, 4), (0, 2), 0.8),
        ((1, 3), (2, 0), 0.8),
        ((4, 0), (0.5, 1.5), 0.65),
    ]:
        ax.set_xlim(*xlim)
        ax.set_ylim(*ylim)
        ax.set_position([0.1, 0.1, width, 0.8])
        vertices = [p.vertices for p in cells.get_paths()]
        assert vertices[0][2, 0] == vertices[1][0, 0]
        left, right = ax.transData.transform([vertices[1][2], vertices[2][0]])
        upper, lower = ax.transData.transform([vertices[0][1], vertices[4][0]])
        assert abs(right[0] - left[0]) == pytest.approx(abs(upper[1] - lower[1]))
        assert sorted((v[0, 1] + v[1, 1]) / 2 for v in vertices[::4]) == pytest.approx(
            ax.get_yticks()
        )
    assert list(cells.get_array()) == list(range(1, 9))


def test_named_grouped_heatmap_follows_its_active_virtual_matrix():
    raw = (FIXTURES / "originlab/HeatmapGroup.opju").read_bytes()
    # The unused VM2 also has coordinate series in this project.
    for data in (raw, raw.replace(b"VM2.sub(x)", b"VM9.sub(x)")):
        layout = {}
        _, chart, defaults, _ = originchart.import_page(data, ENGINE, fields={}, layout=layout)
        model = chart["model"]
        spec = model["series"][0]["image_spec"]
        groups = spec["cell_groups"]
        cols = model["dataset"]["columns"]
        assert cols[groups["label_columns"]["x"]] == [
            "ki_1",
            "ki_2",
            "ki_3",
            "col_1",
            "col_2",
            "col_3",
            "hip_1",
            "hip_2",
        ]
        assert cols[groups["label_columns"]["y"]] == [
            "ss_1",
            "ss_2",
            "bc_1",
            "bc_2",
            "ch_1",
            "ch_2",
        ]
        assert cols[groups["x"]] == ["ki"] * 3 + ["col"] * 3 + ["hip"] * 2
        assert cols[groups["y"]] == ["ss", "ss", "bc", "bc", "ch", "ch"]
        assert [rec.labels.short for rec, _, _ in layout["grid_sources"]["grid1"]] == list(
            "CDEFGHIJ"
        )
        assert spec["colorbar_ticks"] == spec["levels"][::10]
        # Origin Viewer's Graph1 metafile places the 100-swatch scale here, in points.
        assert spec["colorbar_rect"] == pytest.approx([561.24, 35.4, 29.76, 352.92])
        assert spec["colorbar_extend"] == "neither"
        props = {(p["gid"], p["prop"]): p["value"] for p in defaults}
        assert props["axes_1.colorbar", "tick_fontsize"] == 14
        assert props.get(("axes_0.xticks", "rotation"), 0) == 0
    with pytest.raises(opju.OriginFormatError, match="virtual matrix coordinate series"):
        originchart.import_page(raw.replace(b"VM1.sub(x)", b"VM2.sub(x)"), ENGINE)


@pytest.mark.parametrize("edge, lengths", [(3, (8, 24)), (5, (24, 8))])
def test_named_matrix_tick_lengths_follow_the_visible_edge(edge, lengths):

    raw = (FIXTURES / "originlab/HeatmapGroup.opju").read_bytes()
    fields, layout = {}, {}
    originchart.import_page(raw, ENGINE, fields=fields, layout=layout)
    frames = layout["axis_frames"]
    # The Viewer moves only the Y labels for the near perturbation and only
    # the X labels for the far perturbation. Both source lengths start at 8 pt.
    assert fields["axes_0.xticks", "length"][0] == frames[5][1:]
    assert fields["axes_0.yticks", "length"][0] == frames[9][1:]
    changes = {}
    for dim in (0, 6):
        _, start, end = frames[dim + edge]
        record = bytearray(raw[start:end])
        originwrite._replace_sparse(record, 74, struct.pack("<H", 240), allow_resize=True)
        changes[start, end] = record
    _, _, defaults, _ = originchart.import_page(originwrite._assemble(raw, changes), ENGINE)
    props = {(p["gid"], p["prop"]): p["value"] for p in defaults}
    assert tuple(props["axes_0." + dim + "ticks", "length"] for dim in "xy") == lengths


@pytest.mark.parametrize("contour", [False, True])
def test_virtual_matrix_resolves_the_selected_worksheet_and_row_range(monkeypatch, contour):
    from dataclasses import replace

    # Build a virtual plot over rows 2..5. Column and record order differ and
    # another sheet has a column in the same slot. Only the native links identify Z.
    rows, headers = (1, 0, 4, 0), (-4, 2, -4, 3)
    selection = [rows, headers] if contour else [headers, rows]
    vm, ranges = _virtual_matrix_packets(
        [*selection, (1, 2, 4, 3)], 0x10003 if contour else 0x10004
    )
    raw = bytearray(vm + ranges)
    records = {"VM": opju.ColumnRecord(0, len(vm), 8, 8, 0, 0, False, None)}

    def add_column(key, sheet, slot, values, labels):
        start = len(raw)
        raw.extend(b"\x05\x05")
        for val in values:
            raw.extend(b"\x01\x50" + struct.pack("<d", val))
        raw.extend(bytes(4))
        end = len(raw)
        packet = originwrite._literal_runs(labels.encode() + b"\0")
        raw.extend(b"\0" + originwrite._varbytes(len(packet)) + packet + b"\n")
        header = opju.WorksheetHeader("Data", f"Sheet{sheet}", key, end, len(raw), sheet, slot)
        records[key] = opju.ColumnRecord(start, end, 5, 5, 8, 0, False, None, header)

    add_column("Data_B", 83, 1, [9, 1, 1, 2, 2], "")
    add_column("Data_D", 83, 3, [0, 1, 2, 3, 4], "2\r\n\r\nright")
    add_column("Other", 84, 2, [0, 6, 6, 6, 6], "1\r\n\r\nwrong")
    add_column("Data_A", 83, 0, [0, 1, 2, 4, 8] if contour else [0, 1, 2, 3, 4], "")
    add_column("Data_C", 83, 2, [0, 11, 12, 13, 14], "1\r\n\r\nleft")
    start = len(raw)
    props = origingroupmatrix._LINK_LIST + b"\x03\x0533|VM\x0553|VM\x0a175|Data_B" + bytes(4)
    raw.extend(bytes([len(props)]) + props + b"\n")

    flights = (FIXTURES / "flights.opju").read_bytes()
    [(_, _, [layer], stop)] = opju.read_graphs(flights)[0]
    [(_, _, end)] = opju.plot_headers(flights, layer, stop)
    settings = opju.plot_settings(flights, end, stop)
    _, table = originmatrix.palette(settings)
    _, body = settings
    parent, child = (v + 4 for v in table.length_fields[2:4])
    links = struct.pack("<6I", 33, 1, 53, 1, 175, 2)
    struct.pack_into("<II", body, parent + 8, 4 + len(links), 3)
    struct.pack_into("<I", body, child + 4, 0x10076)
    body[child + 92 : child + 103] = bytes.fromhex("08030f0014002004010311")
    for pos in table.length_fields[:3]:
        size = struct.unpack_from("<I", body, pos)[0]
        struct.pack_into("<I", body, pos, size + len(links))
    body[parent + 16 : parent + 16] = links
    encoded = originwrite._literal_runs(body)
    raw.extend(originwrite._varbytes(len(encoded)) + encoded)
    plot = bytearray(519)
    struct.pack_into("<H", plot, 4, 1)
    struct.pack_into("<II", plot, 7, 0, 8)
    plot[38], plot[76] = 0x60, 226 if contour else 105
    if contour:
        plot[17:21] = bytes.fromhex("8100c000")

    def decode(data, sources=None):
        data = bytes(data)
        return origingroupmatrix.read_virtual(
            data,
            start,
            len(data),
            (plot, 0, start),
            {2: "Data_B"},
            records,
            read_colorbar=partial(originmatrix.read_colorbar, data, start, len(data), None),
            grid_sources=sources,
        )

    sources = []
    (values, spec, table, scale), y_column = decode(raw, sources)
    if contour:
        assert y_column is None
        assert values == [[11, 12, 13, 14], [1, 2, 3, 4]]
        assert spec["contour_axes"] == [[1, 2, 4, 8], [1, 2]]
        assert spec["extent"] == [1, 8, 1, 2]
    else:
        assert y_column == "Data_A"
        assert values == [[11, 1], [12, 2], [13, 3], [14, 4]]

    # Two grid cells in different worksheet columns; row one is outside this range.
    def dataset(rows):
        return {"columns": {}, "grids": {"g": {"values": rows}}}

    changed = [row[:] for row in values]
    changed[0][0], changed[-1][-2 if contour else -1] = 91, 92
    replacements = originworksheet.changes(
        bytes(raw), dataset(values), dataset(changed), {"grid_sources": {"g": sources}}
    )
    for key, expected in [
        ("Data_C", [0, 91, 12, 13, 14]),
        ("Data_D", [0, 1, 2, 92, 4] if contour else [0, 1, 2, 3, 92]),
    ]:
        record = records[key]
        (begin, end), data = next((k, v) for k, v in replacements.items() if k[0] == record.start)
        column = bytes(raw[record.start : begin]) + data + bytes(raw[end : record.end])
        new_record = replace(record, start=0, end=len(column))
        assert opju._column(column, new_record, 5) == expected
    assert len(replacements) == 2
    with pytest.raises(opju.OriginFormatError, match="original cell grid"):
        originworksheet.changes(
            bytes(raw), dataset(values), dataset(changed[1:]), {"grid_sources": {"g": sources}}
        )
    assert scale is None
    assert table.count == len(spec["colors"])
    if contour:
        plot[17] = 0
        with pytest.raises(opju.OriginFormatError, match="virtual contour"):
            decode(raw)
        plot[17] = 0x81
    else:
        assert spec["extent"] == [0.5, 2.5, 0.5, 4.5]
        assert spec["cell_groups"] == {
            "x": ["left", "right"],
            "y": [1, 1, 2, 2],
            "gap_fraction": 0.15,
        }
        with pytest.raises(opju.OriginFormatError, match="dataset IDs"):
            decode(raw.replace(b"175|Data_B", b"175|Data_C"))
        with monkeypatch.context() as limits:
            limits.setattr(opju, "MAX_JSON_NODES", 16)
            with pytest.raises(opju.OriginFormatError, match="budget"):
                decode(raw)
    records["Data_C"] = replace(
        records["Data_C"], labels=replace(records["Data_C"].labels, sheet_uid=85)
    )
    with pytest.raises(opju.OriginFormatError, match="worksheet columns"):
        decode(raw)


def test_native_end_label_rename_preserves_selector_and_nested_extent():
    from tavotto.engine import originplotlabel, originwrite

    def word(n):
        return struct.pack("<I", n)

    def tagged(payload):
        return word(len(payload)) + payload

    root, parent, child = 88, 116, 148
    body = bytearray(child)
    for pos, value in ((0, root), (parent + 8, 4), (child - 16, 2), (child - 12, 4)):
        struct.pack_into("<I", body, pos, value)
    body[root : root + 8] = bytes.fromhex("3d111111 01000200")
    body[parent : parent + 8] = bytes.fromhex("46111111 06000100")
    body.extend(bytes.fromhex("51111111 54000100") + tagged(b"%(?)\0"))
    style = bytearray(word(25) + tagged(bytes(280)))
    style[46] = 9
    body.extend(style)
    for length in (16, 12, 16, 4, 4, 1, 4):
        body.extend(tagged(bytes(length)))
    body.extend(tagged(b"0\0") + b"\x81\x11\x11\x11\0")
    for pos, start in ((8, root), (16, root), (parent - 4, parent), (child - 4, child)):
        struct.pack_into("<I", body, pos, len(body) - 1 - start)

    def packet(data):
        packed = originwrite._literal_runs(data)
        return b"\0" + originwrite._varbytes(len(packed)) + packed

    raw = packet(body)
    old = originplotlabel.end_expression(raw, 0, len(raw))
    assert old.text == "%(?)"
    copy = b"\0" + originwrite._rewrite_end_label(raw, old, "峰 A")
    renamed = originplotlabel.end_expression(copy, 0, len(copy))
    assert renamed.text == "峰 A"
    changed = b"\0" + originwrite._rewrite_end_label(copy, renamed, "Peak A")
    assert originplotlabel.end_expression(changed, 0, len(changed)).text == "Peak A"
    assert (
        opju.plot_settings(changed, 0, len(changed))[1][old.start + len(b"Peak A") :]
        == body[old.start + len(b"%(?)") :]
    )
    body[-7] = ord("1")  # Same style and formula, but points are chosen by row index.
    other = packet(body)
    with pytest.raises(opju.OriginFormatError, match="different worksheet rows"):
        originplotlabel.end_expression(other, 0, len(other))


def test_native_axis_tick_ink_uses_the_current_pen_independently_of_the_legacy_copy():

    raw = (FIXTURES / "iris.opju").read_bytes()
    fields = {}
    layout = {}
    _, _, baseline, _ = originchart.import_page(raw, ENGINE, fields=fields, layout=layout)
    gid = "axes_0.xticks"
    assert {"gid": gid, "prop": "color", "value": "#333333"} in baseline
    span, offset, _ = fields[gid, "color"]
    assert offset == 362
    frame, payload, end = next(row for row in layout["axis_frames"] if row[1:] == span)
    packet = bytearray(raw[payload:end])
    originwrite._replace_sparse(packet, 146, bytes.fromhex("ff00ff01"), allow_resize=True)

    def ticks(packet):
        changed = originwrite._assemble(
            raw, {(frame, end): b"\x80" + originwrite._varbytes(len(packet)) + packet}
        )
        edits = originchart.import_page(changed, ENGINE)[2]
        return {p["gid"]: p["value"] for p in edits if p["prop"] == "color"}

    assert ticks(packet)[gid] == "#333333"
    originwrite._replace_sparse(packet, 362, bytes.fromhex("b43fa701"), allow_resize=True)
    assert ticks(packet)[gid] == "#B43FA7"
    assert ticks(packet)["axes_0.yticks"] == "#333333"


def test_tick_marks_choose_the_visible_edges_native_length():
    from tavotto.engine import originmarks

    def side(flags, visible, tenths):
        record = bytearray(76)
        record[37:39] = bytes((flags, visible))
        record[74:76] = tenths.to_bytes(2, "little")
        return record

    dormant = side(0x93, 0, 80)
    active = side(0x60, 1, 50)
    groups, length = originmarks.read(dormant, active)
    assert length == 5
    assert groups == {
        "major": dict(direction="out", near=False, far=True),
        "minor": dict(direction="in", near=False, far=True),
    }
    assert originmarks.native_flags(dormant, groups, "near") == 0x93
    assert originmarks.read(side(0x60, 1, 80), active) is None
    assert originmarks.read(side(0x90, 1, 50), active) is None


def test_grouped_lines_bind_the_worksheet_row_intersection_and_live_style_list():

    raw = (FIXTURES / "originlab" / "XXXYPlots.opju").read_bytes()
    fields = {}
    _, chart, _, _ = originchart.import_page(raw, ENGINE, fields=fields)
    model = chart["model"]
    series = model["series"]
    columns = model["dataset"]["columns"]
    observations = [0, 182, 256, 332, 401, 464, 524, 579, 641, 695]
    expected_x = [
        [1, 2.3, 2.9, 3.8, 4.9, 5.8, 7.2, 8.5, 10.3, 12.6],
        [1, 3.1, 3.9, 4.9, 5.9, 6.8, 8.4, 10.9, 15.4],
        [1, 3.9, 5.1, 6.2, 7.4, 8.8, 10.4, 14.8],
    ]
    assert [columns[s["x"]] for s in series] == expected_x
    assert [columns[s["y"]] for s in series] == [observations[: len(xs)] for xs in expected_x]

    # Origin Viewer continues to draw the group's grey line if only its
    # DataPlot cache changes. Resolve the project binding even with a stale cache.
    key = ("series:plot1", "color")
    span, (offset, slot), _ = fields[key]
    changed_cache = originwrite.prepare(
        raw,
        {key: (span, offset, "color")},
        {},
        [],
        [dict(gid=key[0], prop="color", value="#089D76")],
    )
    assert changed_cache != raw
    assert originchart.import_page(changed_cache, ENGINE)[1] == chart
    restyled = originwrite.ProjectEdits(slots={slot: bytes.fromhex("089d7601")}).apply(raw)
    live = originchart.import_page(restyled, ENGINE)[1]["model"]["series"]
    assert [s["style"]["color"] for s in live] == ["#089D76", "#F14040", "#1A6FDF"]
    assert [s["style"]["marker"] for s in live] == ["s", "o", "^"]


def test_grouped_lines_keep_interior_missing_rows_distinct_from_unused_trailing_rows(monkeypatch):
    raw = (FIXTURES / "originlab" / "XXXYPlots.opju").read_bytes()
    read = origincolumns.read_curves

    def with_gap(*args, **kwargs):
        curves, columns = read(*args, **kwargs)
        columns[curves[1][1]][2] = float("nan")
        return curves, columns

    monkeypatch.setattr(origincolumns, "read_curves", with_gap)
    _, chart, _, _ = originchart.import_page(raw, ENGINE)
    curve = chart["model"]["series"][1]
    xs = chart["model"]["dataset"]["columns"][curve["x"]]
    assert xs == [1, 3.1, "", 4.9, 5.9, 6.8, 8.4, 10.9, 15.4]
    assert curve["missing_rows"] in ("break", "connect")


def test_scaled_axis_preview_preserves_an_explicit_size_in_an_old_column_panel():

    def labels(x, y, title):
        return [
            dict(gid="axes_0." + role, prop="fontsize", value=pt)
            for role, pt in zip(("xticks", "yticks", "xlabel"), (x, y, title), strict=True)
        ]

    nominal = labels(18, 18, 22)
    native = labels(14.94, 14.94, 18.26)
    fields = {
        ("axes_0.xticks", "fontsize"): ((1, 2), (21, 0.83, "integer_points"), "scaled_points"),
        ("axes_0.yticks", "fontsize"): (
            (3, 4),
            ((5, 6), (21, 0.83, "integer_points"), "scaled_points"),
            "paired_tick",
        ),
        ("axes_0.xlabel", "fontsize"): ((7, 8), 0.83, "text_format"),
    }
    preview = originaxisstyle.scaled_font_preview
    assert preview(fields, native, nominal, labels(16.6, 18, 22)) == native[1:]
    assert not preview(fields, native, nominal, labels(16.6, 14.94, 18.26))
    # Asking for the original nominal value in a new panel is an explicit edit.
    assert preview(fields, native, native, labels(18, 14.94, 18.26)) == [
        dict(gid="axes_0.xticks", prop="fontsize", value=18.26)
    ]
    inherited = dict(gid="axes_0.yticks", prop="fontfamily", value="Arial")
    chosen = dict(inherited, value="Times New Roman")
    assert preview(fields, native + [inherited], nominal, native) == [inherited]
    assert not preview(fields, native + [inherited], nominal, native + [chosen])
    assert not preview(fields, native + [inherited], nominal + [chosen], native)


def test_indexed_stacks_follow_sheet_comments_and_separate_positive_and_negative_heights():
    from matplotlib.figure import Figure

    raw = (FIXTURES / "originlab" / "gStackedCol.opju").read_bytes()
    _, chart, _, _ = originchart.import_page(raw, ENGINE)
    model = chart["model"]
    cols = model["dataset"]["columns"]
    assert [s["indexed_stack"]["group"] for s in model["series"]] == ["g1"] * 3 + ["g2"] * 3
    assert [entry["label"] for entry in chart["binding"]["legend"][0]["entries"]] == [
        "g1",
        "g1",
        "g1",
        "g2",
        "g2",
        "g2",
    ]
    ax = Figure().subplots()

    def positions(model):
        return chartbars.indexed_positions(
            chartbars.indexed_clusters(model["series"]), model["dataset"]["columns"], {"axis": ax}
        )

    geometry = positions(model)
    assert [geometry[f"plot{i}"][1][0] for i in range(1, 7)] == [0, 25, 31, 0, 5, 7]
    assert geometry["plot1"][0][0] == pytest.approx(0.8375)
    assert geometry["plot4"][0][0] == pytest.approx(1.1625)
    assert geometry["plot1"][2] == pytest.approx(0.325)

    cols["Book1_B"][0], cols["Book1_D"][0] = -25, -10
    cols["Book1_A"][1] = 1.25
    changed = positions(model)
    assert [changed[f"plot{i}"][1][0] for i in range(1, 7)] == [0, 0, -25, 0, 5, 7]
    assert changed["plot1"][0] == geometry["plot1"][0]
    assert ax.xaxis.get_major_formatter()(2) == "1.25"

    # Replace only the worksheet comment. Viewer now assigns C its own stack
    # between the two original groups, retaining the cluster's outer edges.
    (_, _, _, _), _, records, _ = originchart.select_page(raw, None)
    label = records["Book1_C"].labels
    start = raw.index(b"g1", label.start, label.stop)
    _, regrouped, _, _ = originchart.import_page(raw[:start] + b"g3" + raw[start + 2 :], ENGINE)
    moved = positions(regrouped["model"])
    assert [moved[f"plot{i}"][0][0] for i in (1, 2, 3, 4)] == pytest.approx(
        [1 - 0.65 / 3, 1, 1 - 0.65 / 3, 1 + 0.65 / 3]
    )
    assert moved["plot3"][1][0] == 25


@pytest.mark.parametrize(
    ("source", "precision", "expected"),
    [
        (2, 0, ["0.12346", "-2.35679E-4", "129.98765", "3", "0", "26.75432", "25.125"]),
        (2, 5, ["0.12", "-0.00", "129.99", "3.00", "0.00", "26.75", "25.13"]),
        (2, 131, ["0.123", "-2.36E-4", "130", "3.00", "0.00", "26.8", "25.1"]),
        (0, 0, [""] * 7),
    ],
)
def test_native_stack_can_label_rows_from_an_independent_worksheet_column(
    source, precision, expected
):
    from matplotlib.figure import Figure

    raw = (FIXTURES / "originlab/gStackedCol.opju").read_bytes()
    (_, _, [layer], end), _, records, _ = originchart.select_page(raw, None)
    label = list(opju.AXIS_FORMAT.finditer(raw, layer, end))[2].start()
    size, start = opju.varint(raw, label + 1)
    b = records["Book1_B"]
    head = b.labels.header_start
    changes = dict(
        [
            originworksheet._rewrite_column(
                raw,
                b,
                dict(
                    enumerate([0.12345678, -0.0002356789, 129.98765432, 3.0, 0.0, 26.75432, 25.125])
                ),
            )
        ]
    )
    for (frame, stop), begin, off, value in [
        ((label, start + size), start, 35, struct.pack("<H", source)),
        (opju.record_frame(raw, head), head, 31, bytes([precision])),
    ]:
        packet = bytearray(raw[begin:stop])
        originwrite._replace_sparse(packet, off, value, allow_resize=True)
        changes[frame, stop] = b"\x80" + opju.encode_varint(len(packet)) + packet
    _, chart, _, _ = originchart.import_page(originwrite._assemble(raw, changes), ENGINE)
    model = chart["model"]
    # Native Copy Page emits these labels independently of the real X data.
    assert {s["x"] for s in model["series"]} == {"Book1_A"}
    column = model["axes"][0]["row_tick_labels"]["x"]
    axis = Figure().subplots().xaxis
    if source:
        assert column["column"] == "Book1_B"
    chartbars.set_row_tick_labels(
        axis, model["dataset"]["columns"][column["column"]] if source else [], column
    )
    fmt = axis.get_major_formatter()
    assert [fmt(row) for row in range(1, 8)] == expected
    assert fmt(0) == fmt(1.25) == fmt(8) == ""


@pytest.mark.parametrize("scale_labels", [False, True])
def test_native_stack_positions_belong_to_each_plot_and_width_to_the_first(scale_labels):
    from matplotlib.figure import Figure

    raw = (FIXTURES / "originlab/gStackedCol.opju").read_bytes()
    (_, _, [layer], end), _, records, _ = originchart.select_page(raw, None)
    plots = list(opju.plot_headers(raw, layer, end))
    frame = list(opju.AXIS_FORMAT.finditer(raw, layer, end))[2].start()
    size, payload = opju.varint(raw, frame + 1)
    ticks = bytearray(raw[payload : payload + size])
    originwrite._replace_sparse(ticks, 35, bytes(2), allow_resize=True)
    if scale_labels:
        originwrite._replace_sparse(ticks, 37, bytes(1), allow_resize=True)
    cells = originworksheet._rewrite_column(raw, records["Book1_A"], {0: 2.25, 6: 6.75})
    changes = dict([cells])
    changes[frame, payload + size] = b"\x80" + opju.encode_varint(len(ticks)) + ticks
    # Keep the ordinal flag on the second member only. Native Viewer moves
    # this member to row 1 and leaves the first and third at X=2.25.
    for i, (record, at, stop) in enumerate(plots):
        if i == 1:
            continue
        packet = bytearray(raw[at:stop])
        originwrite._replace_sparse(packet, 491, bytes([record[491] & ~8]), allow_resize=True)
        changes[opju.record_frame(raw, at)] = b"\x80" + opju.encode_varint(len(packet)) + packet
    changed = originwrite._assemble(raw, changes)
    fields = {}
    _, chart, _, _ = originchart.import_page(changed, ENGINE, fields=fields, layout={})
    model = chart["model"]
    assert model["axes"][0].get("row_tick_labels") == (None if scale_labels else {"x": None})
    assert [s["indexed_stack"].get("x_mode") for s in model["series"]] == [
        "data",
        "row" if scale_labels else None,
        "data",
        "data",
        "data",
        "data",
    ]
    cols = model["dataset"]["columns"]
    geometry = chartbars.indexed_positions(
        chartbars.indexed_clusters(model["series"]), cols, {"axis": Figure().subplots()}
    )
    width = (6.75 - 2) / 6 * 0.65 / 2
    assert geometry["plot1"][2] == pytest.approx(width)
    assert [geometry[f"plot{i}"][0][0] for i in (1, 2, 3, 4)] == pytest.approx(
        [2.25 - width / 2, 1 - width / 2, 2.25 - width / 2, 2.25 + width / 2]
    )

    # The native header stores a fraction of the leading plot's interval.
    # Use a non-unit interval to distinguish it from a fraction of one row.
    saved = originwrite.prepare(
        changed,
        fields,
        {},
        [],
        [dict(gid="series:plot2", prop="bar_width", value=(6.75 - 2) / 6 * 0.2)],
        columns=cols,
    )
    reopened = originchart.import_page(saved, ENGINE)[1]["model"]
    assert all(s["indexed_stack"]["span"] == 0.4 for s in reopened["series"])


def test_indexed_cluster_width_comes_from_the_live_group_controller():

    raw = (FIXTURES / "originlab" / "gStackedCol.opju").read_bytes()
    (_, _, anchors, stop), *_ = originchart.select_page(raw, None)
    plots = list(opju.plot_headers(raw, anchors[0], stop))
    changes = {}
    for i, (_, start, _) in enumerate(plots):
        frame, end = opju.record_frame(raw, start)
        packet = bytearray(raw[start:end])
        # Native Viewer draws 0.42 for this control. The cached float and all
        # follower widths deliberately contradict the leading plot's setting.
        originwrite._replace_sparse(packet, 47, struct.pack("<f", 0.5), allow_resize=True)
        if i == 0:
            originwrite._replace_sparse(packet, 282, struct.pack("<H", 2100), allow_resize=True)
        changes[frame, end] = b"\x80" + originwrite._varbytes(len(packet)) + packet
    _, chart, _, omissions = originchart.import_page(originwrite._assemble(raw, changes), ENGINE)
    assert "bar_width" not in omissions
    assert all(s["indexed_stack"]["span"] == 0.42 for s in chart["model"]["series"])


def test_incomplete_native_column_layout_fails_during_import():

    raw = (FIXTURES / "originlab" / "gStackedCol.opju").read_bytes()
    (_, _, [layer], _), *_ = originchart.select_page(raw, None)
    frame, end = opju.record_frame(raw, layer)
    prefix = opju.sparse(raw[layer:end], 0, 252)
    short = raw[layer : layer + 4] + originwrite._literal_runs(prefix[3:])
    changed = originwrite._assemble(
        raw, {(frame, end): b"\x80" + originwrite._varbytes(len(short)) + short}
    )
    with pytest.raises(opju.OriginFormatError, match="Incomplete indexed column layer settings"):
        originchart.import_page(changed, ENGINE)


def test_variable_column_binding_requires_agreement_between_worksheet_name_and_id():
    raw = (FIXTURES / "originlab/VarHist.opju").read_bytes()
    (name, _, (layer,), stop), _, _, _ = originchart.select_page(raw, None)
    _, _, end = next(opju.plot_headers(raw, layer, stop))
    length, begin = opju.varint(raw, end)
    pos = raw.index(b"39|Book1_F@2", begin, begin + length)
    changed = raw[:pos] + b"39|Book1_A@2" + raw[pos + 12 :]
    with pytest.raises(opju.OriginFormatError, match="differs from its worksheet reference"):
        originchart.import_page(changed, ENGINE, page=name)


def test_category_column_capacity_can_match_a_numeric_storage_width():

    data = (FIXTURES / "originlab/RngLabelsHisto.opju").read_bytes()
    _, _, records, _ = originchart.select_page(data, None)
    source = records["Book1_A@2"]
    start, stop = source.storage_header
    _, payload = opju.varint(data, start + 1)
    header = bytearray(data[payload:stop])
    originwrite._replace_sparse(header, 61, b"\x05", allow_resize=True)
    narrow = originwrite._assemble(
        data, {(start, stop): b"\x80" + opju.encode_varint(len(header)) + header}
    )
    layout = {}
    _, state, _, _ = originchart.import_page(narrow, ENGINE, fields={}, layout=layout)
    before = state["model"]["dataset"]
    key = state["model"]["axes"][0]["category_column"]
    labels = before["columns"][key]
    assert labels[:3] == ["<=16", "16-18", "18-20"]
    for value in ("001", "粒径≤16"):
        after = {"columns": {**before["columns"], key: [value, *labels[1:]]}}
        saved = originwrite._assemble(
            narrow, originworksheet.changes(narrow, before, after, layout)
        )
        _, _, updated, _ = originchart.select_page(saved, None)
        assert updated[key].width == max(5, len(value.encode()))
        assert (
            origincategories.read(saved, updated[key], 32)[0][: len(labels)]
            == after["columns"][key]
        )


@pytest.mark.parametrize(
    "word_length, packed_length", [(41, 127), (42, 128), (169, 255), (170, 256)]
)
def test_mixed_worksheet_labels_use_native_lengths_and_repair_previous_copies(
    word_length, packed_length
):

    raw = (FIXTURES / "originlab" / "BarStyle.opju").read_bytes()

    def dataset(project):
        layout = {}
        _, state, _, _ = originchart.import_page(project, ENGINE, fields={}, layout=layout)
        return state["model"]["dataset"], layout

    before, layout = dataset(raw)
    labels = [*before["columns"]["Book1_A"][:3], "花" + "a" * word_length]
    after = {**before, "columns": {**before["columns"], "Book1_A": labels}}
    saved = originwrite._assemble(raw, originworksheet.changes(raw, before, after, layout))
    restored, saved_layout = dataset(saved)
    assert restored == after
    rec, _ = saved_layout["worksheet_views"]["Book1_A"]
    size, p = opju.varint(saved, rec.end)
    packet = saved[p : p + size]
    tag = b"\x01\x23_MSER_STRINGS_PSET\x05\x01"
    assert packet.startswith(tag)
    length, marker = opju.varint(packet, len(tag))
    # Independent native reader: varint, zero separator, sized body, final zero.
    assert length == packed_length
    assert packet[marker] == 0 and packet[marker + 1 + length :] == b"\0"
    assert saved[p + size] == 10

    # Reproduce the exact length field emitted by the old Tavotto writer.
    legacy = tag + struct.pack("<H", length) + packet[marker + 1 :]
    old_copy = originwrite._assemble(
        saved, {(rec.end, p + size): opju.encode_varint(len(legacy)) + legacy}
    )
    recovered, layout = dataset(old_copy)
    assert recovered == after
    repairs = originworksheet.changes(old_copy, recovered, recovered, layout)
    assert bool(repairs) == (length >= 128)
    assert originwrite._assemble(old_copy, repairs) == saved
    assert originworksheet.changes(saved, restored, restored, saved_layout) == {}


@pytest.mark.parametrize("flags", [0x20, 0x40, 0x60])
def test_grouped_columns_preserve_the_distinction_between_bars_and_top_overlays(flags):

    raw = (FIXTURES / "originlab" / "BarStyle.opju").read_bytes()
    (_, _, layers, end), *_ = originchart.select_page(raw, None)
    modified = {}
    for _, start, stop in opju.plot_headers(raw, layers[0], end):
        packet = bytearray(raw[start:stop])
        originwrite._replace_sparse(packet, 425, bytes([flags]), allow_resize=True)
        frame, _ = opju.record_frame(raw, start)
        modified[frame, stop] = b"\x80" + opju.encode_varint(len(packet)) + packet
    # Toggling 0x20 and 0x40 independently in Origin Viewer's ColumnLine page
    # removes its markers and centre-to-centre polylines independently.
    with pytest.raises(opju.OriginFormatError, match="Column-top"):
        originchart.import_page(originwrite._assemble(raw, modified), ENGINE)


@pytest.mark.parametrize(
    "units,comments,vertices,legend",
    [
        (True, False, ["nameB (unitB)", "nameC (unitC)", "nameA (unitA)"], "commentC"),
        (False, False, ["nameB", "nameC", "nameA"], "commentC"),
        (True, True, ["commentB (unitB)", "nameC (unitC)", "nameA (unitA)"], "nameC"),
        (False, True, ["commentB", "nameC", "nameA"], "nameC"),
    ],
)
def test_ternary_component_substitutions_match_origin_viewer(units, comments, vertices, legend):

    source = (FIXTURES / "originlab/Ternary0at1node.opju").read_bytes()
    layout = {}
    _, original, _, _ = originchart.import_page(source, ENGINE, fields={}, layout=layout)
    data = original["model"]["dataset"]
    cells = {
        view[0].labels: {
            i: prefix + key[-1] for i, prefix in enumerate(("name", "unit", "comment"))
        }
        for key, view in layout["worksheet_views"].items()
    }
    packets = originworksheet.plan(source, data, data, layout, depth_cells=cells).packets
    _, page, _ = next(window for window in opju._windows(source) if window[2] == "Graph1")
    frame, end = opju.record_frame(source, page)
    record = bytearray(source[page:end])
    settings = opju.sparse(record, 0, 137)
    options = bytes(
        [(settings[135] & 127) | (128 if units else 0), (settings[136] & 254) | comments]
    )
    originwrite._replace_sparse(record, 135, options, allow_resize=True)
    packets[frame, end] = b"\x80" + opju.encode_varint(len(record)) + record
    raw = originwrite._assemble(source, packets)
    _, chart, _, _ = originchart.import_page(raw, ENGINE)
    model = chart["model"]
    metadata = model["column_metadata"]
    titles = [chartmodel.page_caption(note["caption_parts"], metadata) for note in model["texts"]]
    # The Windows Viewer's three vertex strings, plus the native Z-column legend.
    assert titles == ["% of " + vertices[1], "% of " + vertices[0], *vertices]
    assert (
        chartmodel.legend_caption(chart["binding"]["legend"][0]["entries"][0], metadata) == legend
    )


@pytest.mark.usefixtures("point_density_reader")
def test_cyclic_ternary_binds_titles_and_all_native_density_centres():
    import hashlib

    raw = (FIXTURES / "originlab/TerDensity.opju").read_bytes()
    _, chart, _, omissions = originchart.import_page(raw, ENGINE)
    assert "density_estimate" in omissions
    model = chart["model"]
    (axis,) = model["axes"]
    (series,) = model["series"]
    assert axis["component_layout"] == "cyclic"
    assert set(axis["linear_ticks"]) == set("xyz")
    scale = series["point_scale"]
    assert scale["density"] == "simplex_kde"
    assert len(scale["colors"]) == 88
    assert (scale["levels"][0], scale["levels"][-1]) == (8.8, 85.2)
    columns = model["dataset"]["columns"]
    assert set(columns) == {"Book1_A", "Book1_B", "Book1_C"}
    notes = [t for t in model["texts"] if "caption_parts" in t]
    assert [t["caption_parts"][0]["column"] for t in notes] == ["Book1_C", "Book1_A", "Book1_B"]
    # Viewer Copy Page at 600 dpi, Graph1. Each hash covers all 1422 EMF+
    # FillEllipse centres (little-endian signed int16 pairs in drawing order).
    # The second page is from a native copy with just the first Ca value edited.
    left, top, w, h = [v / 0.12 for v in axis["rect"]]
    for digest in (
        "0c389b4a2f8c6cc19d23fa432e8328c6fd48c0848b56754fd73a0abab820a8ad",
        "192ac33b587c002b77427c647ff9ddf0d3e32552a26f8aca2936694648570b5e",
    ):
        x, y = chartmodel.series_coordinates(series, columns)
        assert len(x) == len(y) == 1422
        packed = b"".join(
            struct.pack("<hh", round(left + w * u), round(top + h * (1 - v)))
            for u, v in zip(x, y, strict=True)
        )
        assert hashlib.sha256(packed).hexdigest() == digest
        columns["Book1_A"][0] = 0.25
    arrows = axis["direction_arrows"]
    tips = [(round(left + w * a["end"][0]), round(top + h * (1 - a["end"][1]))) for a in arrows]
    assert tips == [
        (4861, 3577),
        (3216, 727),
        (1571, 3577),
        (1502, 2702),
        (4203, 3939),
        (4099, 1238),
    ]
    assert [round(a["head_pt"][1] / 0.12) for a in arrows] == [129, 129, 129, 86, 86, 86]


@pytest.mark.usefixtures("point_density_reader")
def test_ternary_density_rejects_a_mismatched_colour_column():
    raw = (FIXTURES / "originlab/TerDensity.opju").read_bytes()
    assert raw.count(b"18|Book1_C") == 1
    with pytest.raises(opju.OriginFormatError, match="differs from its worksheet reference"):
        originchart.import_page(raw.replace(b"18|Book1_C", b"18|Book1_A"), ENGINE)


def test_ternary_density_is_relative_permutation_invariant_and_bounded():
    import numpy as np

    from tavotto.engine.chartdensity import simplex_kde

    levels = [2, 3, 5]
    assert simplex_kde([], [], levels).size == 0
    assert list(simplex_kde([0.5], [1], levels)) == [2]
    assert list(simplex_kde([0.5] * 4, [1] * 4, levels)) == [2] * 4
    x = np.array([0.1, 0.1, 0.2, 0.25, 0.9])
    y = np.array([0.15, 0.15, 0.2, 0.3, 0.1])
    # Direct scalar evaluation of the normalized Gaussian rule of thumb.
    wx, wy = np.std([x, y], axis=1, ddof=1) / (2 * len(x) ** (1 / 6))
    weights = np.array(
        [
            sum(
                math.exp(-0.5 * (((x0 - x1) / wx) ** 2 + ((y0 - y1) / wy) ** 2))
                for x1, y1 in zip(x, y, strict=True)
            )
            ** 0.25
            for x0, y0 in zip(x, y, strict=True)
        ]
    )
    expected = 2 + 3 * (weights - min(weights)) / np.ptp(weights)
    assert simplex_kde(x, y, levels) == pytest.approx(expected)
    assert simplex_kde(1 - x[::-1], y[::-1], levels) == pytest.approx(expected[::-1])
    # Large tied samples use the bounded grid even when one axis collapses.
    large = simplex_kde(np.repeat([0.1, 0.9], [16000, 4000]), np.full(20000, 0.1), levels)
    assert np.all(large[:16000] == 5) and np.all(large[16000:] == 2)


def test_ternary_density_grid_keeps_each_dimensions_bandwidth():
    import numpy as np

    from tavotto.engine.chartdensity import _binned, _exact

    # All points are exactly on nodes. The two spacings in bandwidth units
    # differ, so applying the horizontal kernel vertically changes the result.
    data = np.array([[0, 1, 1, 150], [0, 0, 2, 300]], dtype=float)
    np.testing.assert_allclose(_binned(data), _exact(data), rtol=1e-12)


def test_ternary_components_keep_independent_native_grid_and_label_intervals():
    from xml.etree import ElementTree

    raw = (FIXTURES / "originlab/Ternary0at1node.opju").read_bytes()
    (_, _, [start], stop), *_ = originchart.select_page(raw, None)
    frame, end = opju.record_frame(raw, start)
    record = bytearray(raw[start:end])
    for offset in (31, 74):
        originwrite._replace_sparse(record, offset, struct.pack("<d", 0.2), allow_resize=True)
    edited = originwrite._assemble(
        raw, {(frame, end): b"\x80" + opju.encode_varint(len(record)) + record}
    )
    svg, chart, _, _ = originchart.import_page(edited, ENGINE)
    root = ElementTree.fromstring(svg)
    guides = [root.find(f".//*[@id='{gid}']") for gid in ("axis_frame", "ternary_guides")]
    labels = [t for group in guides for t in group.findall("{*}text")]
    # On this Viewer page Y labels the slope, and the base follows the separate Z scale.
    assert [t.text for t in labels if t.get("text-anchor") == "end"] == [
        "0.0",
        "0.2",
        "0.4",
        "0.6",
        "0.8",
        "1.0",
    ]
    assert [t.text for t in labels if t.get("text-anchor") == "middle"] == [
        "0.00",
        "0.25",
        "0.50",
        "0.75",
        "1.00",
    ]
    # Recover each grid's constant component from its drawn segment in the triangle.
    left, top, width, height = chart["model"]["axes"][0]["rect"]
    grid = {"x": [], "y": [], "z": []}
    for line in (el for group in guides for el in group.findall("{*}line")):
        if line.get("stroke") != "#808080":
            continue
        x1, y1, x2, y2 = (float(line.get(key)) for key in ("x1", "y1", "x2", "y2"))
        y = 1 - ((y1 + y2) / 2 - top) / height
        z = ((x1 + x2) / 2 - left) / width - y / 2
        if y1 == y2:
            grid["y"].append(y)
        elif (x1 - x2) * (y1 - y2) > 0:
            grid["x"].append(1 - y - z)
        else:
            grid["z"].append(z)
    for dim, expected in (
        ("x", [0.2, 0.4, 0.6, 0.8]),
        ("y", [0.2, 0.4, 0.6, 0.8]),
        ("z", [0.25, 0.5, 0.75]),
    ):
        assert grid[dim] == pytest.approx(expected)


@pytest.mark.parametrize("z_step", [1 / 3, 0, float("nan"), 0.3, 0.4, 0.7])
def test_ternary_base_ticks_use_the_recorded_z_scale(z_step):
    from xml.etree import ElementTree

    raw = (FIXTURES / "originlab/Ternary0at1node.opju").read_bytes()
    (_, _, [start], stop), *_ = originchart.select_page(raw, None)
    (header_end,) = (
        end
        for header, _, end in opju.framed_prefixes(raw, start, stop, 104)
        if bytes(header[70:]).split(b"\0", 1)[0] == b"_Z_AXIS_VAR"
    )
    size, pos = opju.varint(raw, header_end + 2)
    frame = pos + size
    length, pos = opju.varint(raw, frame + 1)
    packed, pos = opju.varint(raw, pos)
    scale = bytearray(opju.lz4_object(raw, frame, stop, limit=1024))
    struct.pack_into("<d", scale, 16, z_step)
    literal = opju.lz4_literal_prefix(length) + scale
    record = b"\x81" + opju.encode_varint(length) + opju.encode_varint(len(literal)) + literal
    edited = originwrite._assemble(raw, {(frame, pos + packed): record})
    if not 0 < z_step <= 1:
        with pytest.raises(opju.OriginFormatError, match="ternary (component scale|tick interval)"):
            originchart.import_page(edited, ENGINE)
        return
    svg, _, _, _ = originchart.import_page(edited, ENGINE)
    labels = ElementTree.fromstring(svg).find(".//*[@id='axis_frame']").findall("{*}text")
    assert [t.text for t in labels if t.get("text-anchor") == "middle"] == {
        1 / 3: ["0.000000000", "0.333333333", "0.666666667", "1.000000000"],
        0.3: ["0.0", "0.3", "0.6", "0.9"],
        0.4: ["0.0", "0.4", "0.8"],
        0.7: ["0.0", "0.7"],
    }[z_step]


def test_ternary_tick_decimal_places_match_the_viewer_at_halfway_values():
    from xml.etree import ElementTree

    raw = (FIXTURES / "originlab/Ternary0at1node.opju").read_bytes()
    (_, _, [start], stop), *_ = originchart.select_page(raw, None)
    formats = list(opju.AXIS_FORMAT.finditer(raw, start, stop))
    packets = {}
    for index, digits in ((10, 3), (16, 1)):
        frame = formats[index].start()
        size, pos = opju.varint(raw, frame + 1)
        record = bytearray(raw[pos : pos + size])
        originwrite._replace_sparse(record, 37, bytes((0x80, 0x40 | digits)), allow_resize=True)
        packets[frame, pos + size] = b"\x80" + opju.encode_varint(len(record)) + record
    svg, _, _, _ = originchart.import_page(originwrite._assemble(raw, packets), ENGINE)
    root = ElementTree.fromstring(svg)
    labels = [
        node
        for gid in ("axis_frame", "ternary_guides")
        for node in root.find(f".//*[@id='{gid}']").findall("{*}text")
    ]
    assert [t.text for t in labels if t.get("text-anchor") == "middle"] == [
        "0.0",
        "0.3",
        "0.5",
        "0.8",
        "1.0",
    ]
    assert [t.text for t in labels if t.get("text-anchor") == "end"] == [
        "0.000",
        "0.250",
        "0.500",
        "0.750",
        "1.000",
    ]


def test_ternary_phase_direction_and_non_square_layer_match_origin_vertices():

    raw = (FIXTURES / "originlab" / "Ternary0at1node.opju").read_bytes()
    (_, _, [start], _), *_ = opju.read_graphs(raw)[0]
    frame, end = opju.record_frame(raw, start)

    def project(offset, value):
        layer = bytearray(raw[start:end])
        originwrite._replace_sparse(layer, offset, value, allow_resize=True)
        changed = originwrite._assemble(
            raw, {(frame, end): b"\x80" + originwrite._varbytes(len(layer)) + layer}
        )
        _, state, _, _ = originchart.import_page(changed, ENGINE)
        model = state["model"]
        (sr,) = model["series"]
        (axis,) = model["axes"]
        left, top, width, height = axis["rect"]
        xs, ys = chartmodel.series_coordinates(sr, model["dataset"]["columns"])
        return sr["ternary"]["x_vertex"], [
            (left + x * width, top + (1 - y) * height) for x, y in zip(xs, ys, strict=True)
        ]

    # From independent Viewer vector captures after changing just one file field.
    for offset, value, side, first, second in (
        (45, b"\0", "right", (3140, 4039), (3340, 2697)),
        (117, struct.pack("<H", 5700), "left", (3462, 4039), (3231, 2697)),
        (119, struct.pack("<H", 3000), "left", (3160, 2888), (2960, 1960)),
    ):
        x_vertex, positions = project(offset, value)
        assert x_vertex == side and len(positions) == 32
        for actual, expected in zip(positions[:2], (first, second), strict=True):
            assert actual == pytest.approx([v * 0.12 for v in expected], abs=0.061)


@pytest.mark.parametrize(
    "size,major_direction,length,viewer_baseline",
    [
        (27, 0xA0, 120, 581.28),
        (15, 0x90, 120, 557.40),
        (28, 0xB0, 240, 603.48),
        (24, 0, 60, 562.92),
    ],
)
def test_ternary_lower_titles_follow_base_ticks_with_a_stale_saved_anchor(
    size, major_direction, length, viewer_baseline
):

    raw = (FIXTURES / "originlab/Ternary0at1node.opju").read_bytes()
    (_, _, [start], stop), *_ = originchart.select_page(raw, None)
    formats = list(opju.AXIS_FORMAT.finditer(raw, start, stop))
    edits = {}
    for index, fields in (
        (16, [(21, struct.pack("<H", size))]),
        (17, [(37, bytes([major_direction])), (74, struct.pack("<H", length))]),
    ):
        frame = formats[index].start()
        size_bytes, p = opju.varint(raw, frame + 1)
        record = bytearray(raw[p : p + size_bytes])
        for offset, value in fields:
            originwrite._replace_sparse(record, offset, value, allow_resize=True)
        edits[frame, p + size_bytes] = b"\x80" + opju.encode_varint(len(record)) + record

    def cells(data):
        import xml.etree.ElementTree as ET

        from tavotto import app, svgscene
        from tavotto.engine import chartprofile, svgchart

        source, chart, patches, _ = originchart.import_page(data, ENGINE)
        frame = app._chart_source_frame(source, svgscene.scene_inventory(source))
        drawn = svgchart.scaffold_fragment(
            chart["model"],
            frame,
            patches=patches,
            render_profile=chartprofile.NATIVE_PROFILE,
            legend=chart["binding"]["legend"],
        )
        root = ET.fromstring(drawn["fragment"])
        return {
            t["text"]: float(root.find(f".//*[@id='fig.texts_{i}']/{{*}}text").get("y"))
            for i, t in enumerate(chart["model"]["texts"])
            if t.get("font_cell_edge")
        }

    before, after = cells(raw), cells(originwrite._assemble(raw, edits))
    assert after["B"] == before["B"]
    # The unchanged 22 pt title face cancels in this displacement. Viewer 10.4
    # placed both lower baselines at 564.60 pt before the base tick edits.
    for vertex in ("A", "C"):
        assert after[vertex] - before[vertex] == pytest.approx(viewer_baseline - 564.60, abs=0.6)


@pytest.mark.parametrize("rows,visible", [(1, 31), (32, 0)])
def test_empty_ternary_compositions_keep_their_worksheet_rows(rows, visible):

    raw = (FIXTURES / "originlab" / "Ternary0at1node.opju").read_bytes()
    _, ids, records, _ = originchart.select_page(raw, "Graph1")
    changes = dict(
        originworksheet._rewrite_column(raw, records[key], dict.fromkeys(range(rows), 0.0))
        for key in (ids[1], ids[2], ids[3])
    )
    _, chart, _, _ = originchart.import_page(originwrite._assemble(raw, changes), ENGINE)
    model = chart["model"]
    columns = model["dataset"]["columns"]
    assert all(len(values) == 32 and values[:rows] == [0] * rows for values in columns.values())
    xs, ys = chartmodel.series_coordinates(model["series"][0], columns)
    assert len(xs) == len(ys) == visible


def test_mean_line_collection_requires_its_declared_scope_and_expression():
    from dataclasses import replace

    raw = (FIXTURES / "originlab/MeanRef.opju").read_bytes()
    (_, _, [anchor], stop), *_ = originchart.select_page(raw, "Graph2")
    cart = originaxisstyle.read(raw, anchor, stop, linestyles=originchart.LINESTYLES)
    assert set(cart.mean_lines) == {"x", "y"}
    expr = b"Mean(plotdata(*, X))"
    for changed in (expr.replace(b"*", b"1") + b"\x03All", expr + b"\x03Sel"):
        body = cart.body.replace(expr + b"\x03All", changed)
        assert body != cart.body
        span, packet = replace(cart, body=body).write(raw, {}, opju.encode_varint)
        other = originwrite._assemble(raw, {span: packet})
        _, chart, _, omissions = originchart.import_page(other, ENGINE, page="Graph2")
        assert set(chart["model"]["axes"][0]["mean_lines"]) == {"y"}
        assert "reference_lines" in omissions


def test_shared_mean_weights_each_plotted_observation_and_handles_finite_extremes():
    from tavotto.engine.svgchart import _pooled_mean

    columns = {"first": [1, 3, 8], "second": [30], "empty": []}
    assert _pooled_mean(columns, ["first", "second", "second", "empty"]) == 72 / 5
    assert math.isnan(_pooled_mean(columns, ["empty"]))
    assert _pooled_mean({"large": [1.7e308, 1.7e308]}, ["large"]) == 1.7e308


@pytest.mark.parametrize("name", ["ellipse", "ErrorRectangle"])
def test_region_radii_require_agreement_between_named_and_numbered_plot_bindings(name):
    raw = (FIXTURES / "originlab" / (name + ".opju")).read_bytes()
    (graph, ids, _, _) = originchart.select_page(raw, None)
    _, _, stop = next(opju.plot_headers(raw, graph[2][0], graph[3]))
    _, chart, _, omissions = originchart.import_page(raw, ENGINE, page=graph[0])
    region = chart["model"]["series"][0]
    columns = chart["model"]["dataset"]["columns"]
    assert not omissions
    assert region["region"]["radius_x"] == ids[3] and region["region"]["radius_y"] == ids[4]
    assert set(columns) == {ids[k] for k in (1, 2, 3, 4)}
    assert ("center_series" in region["region"]) == (name == "ErrorRectangle")
    # The fifth physical column in the ellipse sheet is unbound. A changed
    # reference name cannot silently redirect either radius to another column.
    n, pos = opju.varint(raw, stop)
    packet = raw[pos : pos + n]
    old = b"92|" + ids[3].encode()
    other = packet.replace(old, b"92|" + ids[1].encode())
    assert len(other) == n and other != packet
    with pytest.raises(opju.OriginFormatError, match="differs from its worksheet reference"):
        originchart.import_page(raw[:pos] + other + raw[pos + n :], ENGINE, page=graph[0])


def test_dormant_marker_list_can_grow_without_overwriting_another_plot_style():

    original = (FIXTURES / "originlab/ScaSmoLines.opju").read_bytes()
    fields = {}
    _, source, _, _ = originchart.import_page(original, ENGINE, fields=fields)
    _, (_, slot), _ = fields["series:plot3", "marker"]
    activation = slot.activate
    (frame, _, _), body = origingroupstyle._settings(original)
    length = struct.unpack_from("<I", body, activation.palette - 4)[0]
    # A one-entry, unused shape palette is legal for three plots sharing one symbol.
    body = bytearray(body)
    for at in (activation.style_size, activation.section_size, activation.palette - 4):
        current = struct.unpack_from("<I", body, at)[0]
        struct.pack_into("<I", body, at, current - (length - 4))
    del body[activation.palette + 4 : activation.palette + length]
    packet = originwrite._literal_runs(body)
    raw = bytearray(original[:frame] + opju.encode_varint(len(packet)) + packet + b"\n")
    header, *_ = opju.preview_directory_header(original)
    struct.pack_into("<Q", raw, header + 136, len(raw))
    fields.clear()
    _, chart, _, _ = originchart.import_page(bytes(raw), ENGINE, fields=fields)
    assert chart["model"]["series"] == source["model"]["series"]
    edits = [
        dict(gid="series:plot3", prop="marker", value="D"),
        dict(gid="series:plot2", prop="color", value="#2861A4"),
    ]
    updated = originwrite.prepare(bytes(raw), fields, {}, [], edits)
    values = originchart.import_page(updated, ENGINE)[1]["model"]["series"]
    assert [s["style"]["marker"] for s in values] == ["o", "o", "D"]
    assert [s["style"]["color"] for s in values] == ["#515151", "#2861A4", "#1A6FDF"]


@pytest.mark.parametrize("field,value", [("property", 65534), ("size", 0xFFFFFFFF)])
def test_signed_column_palette_requires_an_active_well_framed_fill_list(field, value):
    from tavotto.engine import originbarcolors, originwrite

    raw = (FIXTURES / "originlab/PosNegBar.opju").read_bytes()
    (_, _, (start,), end), _, _, _ = originchart.select_page(raw, None)
    _, _, begin = next(opju.plot_headers(raw, start, end))
    _, (frame, stop), slot = originbarcolors.signed_fill(raw, begin, end)
    _, payload = opju.varint(raw, frame)
    packet = bytearray(raw[payload:stop])
    # The selected RGB values follow the nested list header (12 bytes)
    # and its directory entry (kind, property, size). The file still holds
    # other valid copies of the exact same colours.
    offset = slot - (20 if field == "property" else 16)
    originwrite._replace_sparse(packet, offset, struct.pack("<I", value), allow_resize=True)
    changed = raw[:frame] + opju.encode_varint(len(packet)) + packet + raw[stop:]
    with pytest.raises(opju.OriginFormatError, match="colour"):
        originbarcolors.signed_fill(changed, begin, end + len(changed) - len(raw))


def test_box_summary_rebuilds_even_if_every_observation_stays_in_its_previous_bin():

    raw = (FIXTURES / "penguins_box.opju").read_bytes()
    for shift in (0, 1):
        layout = {}
        _, chart, _, _ = originchart.import_page(raw, ENGINE, fields={}, layout=layout)
        before = chart["model"]["dataset"]
        old = before["columns"]
        # The 68 observations make p25/p50/p75 fall exactly on empirical
        # steps. Each expected midpoint separates averaging from nearest rank.
        values = [3601 + shift + i for i in range(68)]
        q1, median, q3 = (k + shift for k in (3617.5, 3634.5, 3651.5))
        new = {
            **old,
            "Book2_B": values,
            "plot2_q1": [q1] * 2,
            "plot2_q3": [q3] * 2,
            "plot2_median": [median] * 2,
            "plot2_lower": [q1] + [values[0]] * 3,
            "plot2_upper": [q3] + [values[-1]] * 3,
        }
        after = {"columns": new}
        if shift:
            with pytest.raises(opju.OriginFormatError, match="summary does not match"):
                originworksheet.changes(
                    raw, before, {"columns": {**new, "plot2_median": [999, 999]}}, layout
                )
        raw = originwrite._assemble(raw, originworksheet.changes(raw, before, after, layout))
        updated = {}
        _, restored, _, _ = originchart.import_page(raw, ENGINE, fields={}, layout=updated)
        assert restored["model"]["dataset"] == after
        previous = dict(layout["box_histograms"])["Book2_B"]
        current = dict(updated["box_histograms"])["Book2_B"]
        assert previous.stats != current.stats
        if shift:
            assert previous.histogram == current.histogram
        count, low, high, total, mean, sd, se, left, right = struct.unpack_from(
            "<Q8d", current.stats, 12
        )
        assert (count, low, high, total, mean) == (68, values[0], values[-1], sum(values), median)
        assert sd == pytest.approx((68 * 69 / 12) ** 0.5)
        assert se == pytest.approx(sd / 68**0.5)
        assert (left, right) == pytest.approx(
            (mean - 1.9960083540253 * se, mean + 1.9960083540253 * se)
        )


def test_box_mean_uses_the_native_result_until_its_worksheet_is_edited():
    import statistics

    from matplotlib.figure import Figure

    from tavotto.engine import chartmeanmarkers

    raw = (FIXTURES / "penguins_box.opju").read_bytes()
    ((_, _, (start,), stop),), _, _ = opju.read_graphs(raw)
    _, _, curve_end = next(opju.plot_headers(raw, start, stop))
    _, result = originbox._results(raw, curve_end, stop, 0x72)
    description, _ = originbox.originboxstorage.section(result.stats, 8)
    offset = raw.index(bytes(description), result.frame, result.end)
    edited = bytearray(raw)
    # Independently changing only this double moves the first square in the
    # official Viewer, while all 151 observations stay at their original Y.
    struct.pack_into("<d", edited, offset + 32, 3400)
    _, chart, _, _ = originchart.import_page(bytes(edited), ENGINE)
    model = chart["model"]
    guide = model["axes"][0]["mean_markers"]
    columns = model["dataset"]["columns"]
    ax = Figure().subplots()
    owners = {
        "series:" + s["edge_series"]: [ax.fill_between([0, 1], [0, 0], [1, 1], edgecolor="black")]
        for s in guide["samples"]
    }

    def centres():
        return [
            line.get_ydata()[0] for line, _ in chartmeanmarkers.draw(ax, guide, columns, owners, 1)
        ]

    original = centres()
    assert original[0] == 3400 and statistics.mean(columns["Book2_A"]) != 3400
    columns["Book2_A"][0] += 75
    assert centres() == [statistics.mean(columns["Book2_A"]), *original[1:]]


def test_secondary_x_title_follows_unplotted_worksheet_column_long_name():
    raw = (FIXTURES / "originlab/YSharedDoubleX.opju").read_bytes()
    column = originchart.select_page(raw, None)[2]["Book1_B"]
    (start, stop), value = opju.worksheet_label_packet(raw, column.labels)
    assert value == b"X2\0"
    # Independently reopened in Origin Viewer with this single equal-length edit.
    renamed = raw[:start] + raw[start:stop].replace(b"X2", b"BX") + raw[stop:]
    for data, title in ((raw, "X2"), (renamed, "BX")):
        _, chart, _, omissions = originchart.import_page(data, ENGINE)
        model = chart["model"]
        assert model["texts"][0]["text"] == title
        assert not omissions
        assert set(model["dataset"]["columns"]) == {"Book1_A", "Book1_C"}
        assert [(s["x"], s["y"]) for s in model["series"]] == [("Book1_A", "Book1_C")]
        assert model["axes"][0]["secondary_ticks"] == {"x": {"major": "in", "minor": "in"}}


def test_weekly_dates_display_the_last_day_even_between_mondays():
    from tavotto.engine import chartcalendar, origincalendar

    raw = (FIXTURES / "originlab/TimeSeriesExplorer.opju").read_bytes()
    # The simple month/day display has no separate date-format property.
    row = bytes([39]) + bytes(37) + b"\x03\x43"
    axis = originaxisstyle.Cartesian(0, 0, 0, 0, b"", {})
    limits = (2460359, 2460369 + 23 / 24)
    (_, _, (first, second), _), *_ = originchart.select_page(raw, None)
    _, start, end = opju.axis_format_frames(raw, first, second)[2]
    record = raw[:start] + row + raw[start + len(row) :]
    policy = origincalendar.policy(record, axis, "x", 7.0, 0, limits, (start, end))
    assert policy is not None
    ticks = chartcalendar.DayTicks(policy, policy["step_days"])
    ticks.create_dummy_axis()
    ticks.axis.set_view_interval(*limits)
    label = chartcalendar.CalendarLabels(policy)
    assert [label(day) for day in ticks()] == ["2/19", "2/26", "2/29"]
    ticks.axis.set_view_interval(2460366, 2460359)
    assert [label(day) for day in ticks()] == ["2/19", "2/26"]


def test_project_date_system_is_read_from_the_numeric_parameter_directory():
    from tavotto.engine import origincalendar, originwrite

    raw = (FIXTURES / "originlab/TimeSeriesExplorer.opju").read_bytes()
    assert origincalendar.project_epoch(raw) == 2440587
    marker = b"width\n" + struct.pack("<d", 45)
    start = raw.index(marker)
    assert raw.count(marker) == 1

    def with_parameter(name, value, extra=b""):
        payload = name + b"\n" + struct.pack("<d", value) + extra
        return originwrite._assemble(raw, {(start, start + len(marker)): payload})

    assert origincalendar.project_epoch(with_parameter(b"@DSP", 0)) == 2440587
    for configured in (1, 1970, 2018):
        copy = with_parameter(b"@dsp", configured)
        # The two independent Viewer controls with 0 and 1 place the monthly
        # tick half a day apart, despite identical worksheet doubles.
        assert origincalendar.project_epoch(copy) is None
        (page, header, layers, stop), *project = originchart.select_page(copy, None)
        _, chart, _, omissions = originchart.import_selected_page(
            copy, ((page, header, [layers[-1]], stop), *project), ENGINE
        )
        assert "calendar_ticks" in omissions
        assert "calendar_ticks" not in chart["model"]["axes"][0]
    assert origincalendar.project_epoch(with_parameter(b"@DSP", 0, b"\n@dsp\n" + bytes(8))) is None
    assert origincalendar.project_epoch(with_parameter(b"bad name", 1)) is None


def test_unknown_time_series_event_does_not_acquire_the_stock_range_relationship():
    raw = (FIXTURES / "originlab/TimeSeriesExplorer.opju").read_bytes()
    known = b"OriginRangeSliderAfterMove"
    fields = {}
    originchart.import_page(raw, ENGINE, fields=fields)
    (_, end), _, _ = fields["axes:layer1_axis", "x_span_0_pos_frac"]
    size, start = opju.varint(raw, end + 5)
    at = raw.index(known, start, start + size)
    changed = raw[:at] + b"OriginRangeSliderOtherMove" + raw[at + len(known) :]
    with pytest.raises(opju.OriginFormatError, match="Linked graph layers"):
        originchart.import_page(changed, ENGINE)


def _group_ticks(model, patches):
    assert not any("xticklabels_" in p["gid"] and p["prop"] == "text" for p in patches)
    return [
        chartmodel.caption_part(item, model.get("column_metadata", {}))
        for item in model["axes"][0]["row_tick_labels"]["x"]
    ]


def test_i_shaped_boxes_bind_the_observations_and_saved_marks_separately():

    raw = (FIXTURES / "originlab/IShape.opju").read_bytes()
    _, chart, overrides, omissions = originchart.import_page(raw, ENGINE)
    model = chart["model"]
    columns = model["dataset"]["columns"]
    samples = [sr for sr in model["series"] if "stored_box_summary" in sr]
    assert [sr["y"] for sr in samples] == [f"Book1_{key}" for key in "ABCDE"]
    assert [len(columns[sr["y"]]) for sr in samples] == [93] * 5
    assert "stored_box_statistics" not in omissions
    assert all(
        s["stored_box_summary"]["calculation"]
        == {"quantiles": "averaged_inverted_cdf", "whiskers": "min_max"}
        for s in samples
    )
    assert _group_ticks(model, overrides) == list("ABCDE")
    saved = {
        role: columns[key]
        for role, key in samples[0]["stored_box_summary"].items()
        if role not in ("positions", "calculation")
    }
    # The independent Viewer emits the spine from Y=33 to 76 and separate
    # horizontal strokes at 46, 54 and 63. The mean is a distinct square.
    assert saved["quartiles"] == [46, 54, 63]
    assert saved["whiskers"] == saved["extrema"] == saved["percentiles"] == [33, 76]
    assert saved["mean"] == pytest.approx([54.5268817])
    assert [columns[sr["x"]] for sr in samples] == [[index] for index in range(1, 6)]
    assert all(len(chartmodel.series_coordinates(sr, columns)[0]) == 93 for sr in samples)
    assert samples[1]["style"]["markerfacecolor"] == "#F89A9A"


def test_i_shape_does_not_infer_live_statistics_from_a_stale_mean():

    raw = (FIXTURES / "originlab/IShape.opju").read_bytes()
    layout = {}
    originchart.import_page(raw, ENGINE, fields={}, layout=layout)
    _, result = layout["box_histograms"][0]
    stats = bytearray(result.stats)
    description, end = originboxstorage.section(stats, 8)
    # Keep rows, count, total and all percentiles intact; replace only the stored mean.
    struct.pack_into("<d", stats, end - len(description) + 32, 61.5)
    edited = originwrite._assemble(raw, result._replace(result.histogram, stats))
    _, chart, _, omissions = originchart.import_page(edited, ENGINE)
    samples = [
        s["stored_box_summary"] for s in chart["model"]["series"] if "stored_box_summary" in s
    ]
    assert [("calculation" in s) for s in samples] == [False, True, True, True, True]
    assert chart["model"]["dataset"]["columns"][samples[0]["mean"]] == [61.5]
    assert "stored_box_statistics" in omissions


def test_notched_box_preserves_the_sample_and_resolves_actual_range_marks():

    raw = (FIXTURES / "originlab/Notch.opju").read_bytes()
    _, chart, edits, _ = originchart.import_page(raw, ENGINE)
    model = chart["model"]
    cols = model["dataset"]["columns"]
    bodies = [s for s in model["series"] if s["notched_box"]["part"] == "body"]
    assert [s["y"] for s in bodies] == ["Book1_A", "Book1_B", "Book1_C"]
    assert [len(cols[s["y"]]) for s in bodies] == [87] * 3
    assert _group_ticks(model, edits) == list("ABC")
    x, y = chartmodel.series_coordinates(bodies[0], cols)
    # Origin Viewer draws a ten-corner polygon, narrowing to 25% at the median.
    assert x == pytest.approx([0.84, 1.16, 1.16, 1.04, 1.16, 1.16, 0.84, 0.84, 0.96, 0.84])
    assert y == pytest.approx(
        [
            3.409,
            3.409,
            3.51140034768,
            3.559,
            3.60659965232,
            3.69,
            3.69,
            3.60659965232,
            3.559,
            3.51140034768,
        ]
    )
    fliers = [s for s in model["series"] if s["notched_box"]["part"] == "outliers"]
    groups = [chartmodel.series_coordinates(s, cols)[1] for s in fliers]
    assert sorted(groups[0]) == sorted(v for v in cols["Book1_A"] if v < 3.003)
    assert list(map(len, groups)) == [4, 0, 0]
    assert [s["style"]["facecolor"] for s in bodies] == ["#8CB4EC", "#2053AB", "#2B2A40"]


def test_notched_box_draws_the_mean_of_each_sample():
    raw = (FIXTURES / "originlab/Notch.opju").read_bytes()
    _, chart, _, _ = originchart.import_page(raw, ENGINE)
    model = chart["model"]
    cols = model["dataset"]["columns"]
    means = [s for s in model["series"] if s["notched_box"]["part"] == "mean"]
    assert [s["y"] for s in means] == ["Book1_A", "Book1_B", "Book1_C"]
    for i, series in enumerate(means, 1):
        x, y = chartmodel.series_coordinates(series, cols)
        assert x == [i] and y == pytest.approx([statistics.mean(cols[series["y"]])])
    assert means[0]["style"] == {
        "marker": "o",
        "markeredgecolor": "#000000",
        "markeredgewidth": 0.48,
        "markersize": 5,
        "markerfacecolor": "#FFFFFF",
    }


def test_notched_box_opens_without_a_mean_symbol_it_cannot_draw(monkeypatch):
    from tavotto.engine import originbox

    raw = (FIXTURES / "originlab/Notch.opju").read_bytes()
    monkeypatch.setattr(originbox, "mean_style", lambda *a, **k: None)
    _, chart, _, notices = originchart.import_page(raw, ENGINE)
    assert "drawing_overlay" in notices
    assert not [s for s in chart["model"]["series"] if s["notched_box"]["part"] == "mean"]


def test_notched_box_says_when_the_stored_mean_differs(monkeypatch):
    from tavotto.engine import originbox

    raw = (FIXTURES / "originlab/Notch.opju").read_bytes()
    real = originbox.mean_sample
    monkeypatch.setattr(originbox, "mean_sample", lambda *a: {**real(*a), "cache": {"value": 1e9}})
    _, chart, _, notices = originchart.import_page(raw, ENGINE)
    assert "box_layout" in notices
    assert [s for s in chart["model"]["series"] if s["notched_box"]["part"] == "mean"]


def test_notched_box_rejects_mismatched_stored_notch():

    raw = (FIXTURES / "originlab/Notch.opju").read_bytes()
    layout = {}
    originchart.import_page(raw, ENGINE, fields={}, layout=layout)
    _, result = layout["box_histograms"][0]
    stats = bytearray(result.stats)
    offset = 8
    for _ in range(4):
        _, offset = originboxstorage.section(stats, offset)
    struct.pack_into("<d", stats, offset + 4 + 16, 3.66)
    edited = originwrite._assemble(raw, result._replace(result.histogram, stats))
    with pytest.raises(opju.OriginFormatError, match="limits differ"):
        originchart.import_page(edited, ENGINE)


def test_notched_box_separates_outliers_and_omits_zero_length_whiskers():
    from tavotto.engine.boxstats import notched_coordinates

    sample = [3.5 + 0.01 * (i % 7) for i in range(87)]
    sample[:2] = [3.64, 3.9]
    assert notched_coordinates({"part": "outliers"}, 1, sample) == ([1, 1], [3.64, 3.9])
    constant = [3.5] * len(sample)
    for part in ("outliers", "upper", "lower"):
        assert notched_coordinates({"part": part}, 1, constant) == ([], [])
    for part in ("median", "low_cap", "high_cap"):
        assert notched_coordinates({"part": part, "width": 0.1}, 1, constant)[1] == [3.5, 3.5]
    assert (
        notched_coordinates({"part": "body", "width": 0.3, "neck_fraction": 0.25}, 1, constant)[1]
        == [3.5] * 10
    )


def test_shared_legend_follows_the_notched_box_fill_and_edited_caption():
    from xml.etree import ElementTree

    from tavotto.engine import chartprofile, svgchart

    _, chart, _, _ = originchart.import_page(
        (FIXTURES / "originlab/Notch.opju").read_bytes(), ENGINE
    )
    entries = [dict(index=i, label=label, series=f"plot{i + 1}") for i, label in enumerate("ABC")]
    result = svgchart.scaffold_fragment(
        chart["model"],
        dict(view_box=[0, 0, 772, 591], w_pt=772, h_pt=591),
        render_profile=chartprofile.COMPLETE_PROFILE,
        legend=[dict(id="boxes", node="legend", rect=[370, 25, 75, 40], entries=entries)],
        patches=[
            dict(gid="axes_0.fill_1", prop="facecolor", value="#19AC65"),
            dict(gid="axes_0.legend.texts_1", prop="text", value="Middle group"),
        ],
    )
    legend = ElementTree.fromstring(result["fragment"]).find(".//*[@id='axes_0.legend']")
    fills = [path.get("style", "").split(";")[0] for path in legend.findall(".//{*}path")]
    assert fills[-3:] == ["fill: #8cb4ec", "fill: #19ac65", "fill: #2b2a40"]
    assert "Middle group" in legend.itertext()


def test_automatic_spectra_follow_worksheet_when_native_height_cache_is_stale():

    raw = (FIXTURES / "originlab/gStackedLines.opju").read_bytes()
    (_, _, _, _), _, records, _ = originchart.select_page(raw, None)
    upper = next(
        record for record in records.values() if record.labels and record.labels.short == "B"
    )
    # Viewer redraws using the changed observations even without updated plot headers.
    edited = originwrite._assemble(
        raw, dict([originworksheet._rewrite_column(raw, upper, {270: 1470.37})])
    )
    layout = {}
    _, chart, defaults, _ = originchart.import_page(edited, ENGINE, layout=layout)
    model = chart["model"]
    # Replaying a stale cache must not refresh unrelated plot records on save.
    assert (
        originwrite.prepare(
            edited,
            {},
            {},
            defaults,
            defaults,
            columns=model["dataset"]["columns"],
            y_stack=layout["y_stack"],
        )
        == edited
    )
    levels = chartstacks.worksheet_levels(
        model["dataset"]["columns"],
        model["series"],
        model["axes"][0]["y_stack"],
        model["axes"][0]["xlim"],
    )
    assert levels == pytest.approx([0, 0, 2217.01, 2217.01, 3954.36, 3954.36])
    assert "y_offset" not in model["series"][2]
    _, archived, _, _ = originchart.import_page(raw, ENGINE, native_y_stack=False)
    assert "y_stack" not in archived["model"]["axes"][0]
    assert archived["model"]["series"][2]["y_offset"] == pytest.approx(1803.0475)


def test_xrd_measured_layer_offsets_each_of_four_worksheet_traces():

    raw = (FIXTURES / "originlab/xrdpdf.opju").read_bytes()
    (name, header, (upper, lower), _), *source = originchart.select_page(raw, None)
    _, chart, _, _ = originchart.import_selected_page(
        raw, ((name, header, [upper], lower), *source), ENGINE
    )
    model = chart["model"]
    spec = model["axes"][0]["y_stack"]
    assert spec == {"gap_fraction": 0.1, "group_starts": [0, 1, 2, 3]}
    data = model["dataset"]["columns"]
    keys = [s["y"] for s in model["series"]]
    assert [len(data[k]) for k in keys] == [3420] * 4
    assert chartstacks.worksheet_levels(
        data, model["series"], spec, model["axes"][0]["xlim"]
    ) == pytest.approx([0, 88017.7, 180914.4, 239036.1])


def test_xrd_page_keeps_both_layers_and_all_source_observations():

    raw = (FIXTURES / "originlab/xrdpdf.opju").read_bytes()
    _, page, _, omissions = originchart.import_page(raw, ENGINE)
    model = page["model"]
    upper, lower = model["axes"]
    assert upper["xlim"] == lower["xlim"]
    assert upper["rect"][1] + upper["rect"][3] == pytest.approx(lower["rect"][1])
    assert model["shared_x_ranges"] == [[upper["id"], lower["id"]]]
    assert "stack_labels" not in omissions
    cols = model["dataset"]["columns"]
    stems = model["series"][4:]
    assert [len(cols[s["y"]]) for s in stems] == [7, 6, 14]
    assert [s["style"]["marker"] for s in stems] == ["v", "^", "o"]
    assert [s["event_span"] for s in stems] == [{"axis": "y", "baseline": 0}] * 3
    assert chartstacks.worksheet_levels(
        cols, stems, lower["y_stack"], lower["xlim"]
    ) == pytest.approx([0, 128.7, 252.4])
    assert (
        list(zip(cols[stems[2]["x"]], cols[stems[2]["y"]], strict=True)).count((37.009, 100)) == 2
    )
    notes = model["texts"]
    assert [t["series_end"] for t in notes] == [s["id"] for s in model["series"]]
    assert [t["end_at_right"] for t in notes[4:]] == [True] * 3
    assert [t["text"] for t in notes[4:]] == [
        "C-PDF#41-1487",
        "MnOOH-PDF#18-0804",
        "MnO2-PDF#53-0633",
    ]


def test_xrd_end_labels_use_the_percentage_offsets_measured_in_origin():
    raw = (FIXTURES / "originlab/xrdpdf.opju").read_bytes()
    _, page, _, _ = originchart.import_page(raw, ENGINE)
    note = page["model"]["texts"][0]
    # 工程里存的是字高百分比 (-537, 77)、16 pt。真 Origin 里把横向值改成 -200、-800
    # 重出图，量得每 100 走 0.22 pt/pt 字号的 1.375 倍。
    assert note["x"] == pytest.approx(-537 * 16 * 1.375 / 100)
    assert note["y"] == pytest.approx(77 * 16 * 1.375 / 100 - 0.345 * 16)


def test_stacked_panel_with_custom_x_formula_needs_its_own_scale_mapping():
    raw = (FIXTURES / "originlab/xrdpdf.opju").read_bytes()
    (_, _, (_, child), stop), *_ = originchart.select_page(raw, None)
    end = next(
        end
        for r, _, end in opju.framed_prefixes(raw, child, stop, 105)
        if r[2] == 6 and bytes(r[70:73]) == b"X2\0"
    )
    assert raw[end + 4 : end + 5] == b"*"
    changed = raw[: end + 4] + b"5" + raw[end + 5 :]
    with pytest.raises(opju.OriginFormatError, match="Linked graph layers"):
        originchart.import_page(changed, ENGINE)


@pytest.mark.parametrize(
    "points, edge_count",
    [
        ([(0, 0), (1, 2)], 0),
        ([(1, 1), (1, 1), (1, 1)], 0),
        ([(0, 1), (1, 2), (2, 3), (1, 2)], 0),
        ([(0, 0), (1, 1), (1, 1), (2, 0)], 3),
    ],
)
def test_delaunay_keeps_marker_rows_when_observations_coincide(points, edge_count):
    import numpy as np
    from matplotlib.path import Path as DrawingPath
    from matplotlib.transforms import Affine2D

    from tavotto.engine import chartconnections

    transform = chartconnections.delaunay()
    assert np.array_equal(transform.transform(points), points)
    display = transform + Affine2D().scale(2, 4).translate(10, 20)
    assert np.array_equal(display.inverted().transform(display.transform(points)), points)
    stroke = transform.transform_path(DrawingPath(points))
    assert len(stroke.vertices) == 2 * edge_count
    if edge_count:
        assert list(stroke.codes) == [DrawingPath.MOVETO, DrawingPath.LINETO] * edge_count


def test_bspline_does_not_discard_observations_after_a_short_record_end():
    # Shortening only the plot record still draws all 11 rows in Viewer.
    raw = (FIXTURES / "originlab/ScaSmoLines.opju").read_bytes()
    (_, _, (start,), stop), *_ = originchart.select_page(raw, None)
    _, pos, _ = next(iter(opju.plot_headers(raw, start, stop)))
    edits = {}
    originpack.replace_header_fields(
        raw,
        edits,
        opju.record_frame(raw, pos),
        [(17, b"\x0a", b"\x08"), (11, struct.pack("<I", 11), struct.pack("<I", 5))],
    )
    with pytest.raises(opju.OriginFormatError, match="spline row range"):
        originchart.import_page(originpack.assemble(raw, edits), ENGINE)


def test_bspline_trims_only_large_monotone_control_polygons_and_keeps_symbols():
    import numpy as np
    from matplotlib.figure import Figure
    from matplotlib.path import Path as DrawingPath

    from tavotto.engine import chartconnections

    ax = Figure().subplots()
    ax.set_xlim(10, 30)
    transform = ax.transData + chartconnections.smooth("bspline", ax)
    for x, ends in [(range(50), (0, 49)), (range(51), (9, 31)), (range(50, -1, -1), (31, 9))]:
        path = DrawingPath(np.column_stack((x, np.sin(x))))
        stroke = transform.transform_path(path)
        limits = ax.transData.inverted().transform(stroke.vertices[[0, -1]])[:, 0]
        assert limits == pytest.approx(ends)
        assert np.array_equal(
            transform.transform(path.vertices), ax.transData.transform(path.vertices)
        )


def test_native_thumbnail_updates_only_its_graph_and_moves_sibling_pointers():
    import io

    from PIL import Image

    raw = (FIXTURES / "originlab/HeatmapGroup_Preview.opju").read_bytes()

    def inventory(blob):
        pages = opju.read_graphs(blob)[0]
        directory = opju.preview_directory(blob)[2]
        all_images = [blob[start:end] for start, end in directory]
        owned = {
            name: next(i for i, (a, z) in enumerate(directory) if layers[-1] < a < z <= stop)
            for name, _, layers, stop in pages
        }
        return owned, all_images

    owners, before = inventory(raw)
    assert len(owners) == len(set(owners.values())) == 6
    idx = owners["Graph4"]
    small = io.BytesIO()
    with Image.open(io.BytesIO(before[idx])) as proper_image:
        Image.new("RGB", proper_image.size, "purple").save(small, format="PNG")
    assert len(small.getvalue()) < len(before[idx])
    for thumbnail in (small.getvalue(), before[idx]):
        saved, status = originwrite.refresh_page_preview(raw, "Graph4", [], lambda _: thumbnail)
        assert status == "updated"
        new_owners, images = inventory(saved)
        assert new_owners == owners
        assert images == before[:idx] + [thumbnail] + before[idx + 1 :]
        raw = saved


def test_dark_preview_and_other_indexed_buffers_survive_primary_thumbnail_refresh():

    raw = (FIXTURES / "originlab/VarHist.opju").read_bytes()

    def buffers(blob):
        pointers = []
        _, _, previews = opju.preview_directory(blob, pointers=pointers)
        return [blob[a:z] for _, a, z in pointers], previews

    images, [(start, end), *_] = buffers(raw)
    assert len(images) >= 3 and images[0] == raw[start:end]
    # This larger real RGB preview has the same width but a different height.
    other = (FIXTURES / "originlab/Delaunay.opju").read_bytes()
    a, z = opju.preview_directory(other)[2][0]
    saved, status = originwrite.refresh_page_preview(raw, "Graph1", [], lambda _: other[a:z])
    updated, [(start, end), *_] = buffers(saved)
    assert status == "updated_with_secondary"
    assert updated == [other[a:z], *images[1:]]
    assert struct.unpack_from("<II", saved, start - 28) == (150, 200)
    assert opju.varint(saved, start - 64 - len(opju.encode_varint(end - start + 64))) == (
        end - start + 64,
        start - 64,
    )
    assert opju.uint16(saved, opju.preview_directory_header(saved)[2] + 16 + 14) == 40


def test_source_thumbnail_retained_when_graph_objects_or_packet_are_unresolved():

    def unexpected_render(_):
        pytest.fail("Requested a thumbnail without a complete page and an owned frame")

    raw = (FIXTURES / "originlab/Delaunay.opju").read_bytes()
    assert originwrite.refresh_page_preview(
        raw, None, ["unresolved_caption"], unexpected_render
    ) == (raw, "retained")
    start, _ = opju.preview_directory(raw)[2][0]
    changed = bytearray(raw)
    changed[start - 64] = 25
    assert originwrite.refresh_page_preview(bytes(changed), None, [], unexpected_render) == (
        changed,
        "retained",
    )
    iris = (FIXTURES / "iris.opju").read_bytes()
    assert originwrite.refresh_page_preview(iris, None, [], unexpected_render) == (iris, "absent")
    with pytest.raises(opju.OriginFormatError, match="rendered graph thumbnail"):
        originwrite.refresh_page_preview(raw, None, [], lambda _: b"")


def test_unsupported_sibling_is_retained_but_losing_a_readable_sibling_is_rejected():

    raw = (FIXTURES / "originlab/HeatmapGroup_Preview.opju").read_bytes()
    (_, _, [layer], _), *_ = originchart.select_page(raw, "Graph3")
    start, end = opju.record_frame(raw, layer)
    record = bytearray(raw[layer:end])
    originwrite._replace_sparse(record, 170, b"\x01", allow_resize=True)
    unknown = originwrite._assemble(
        raw, {(start, end): b"\x80" + opju.encode_varint(len(record)) + record}
    )
    edited = originchart.ProjectPages(unknown)
    [(page, omissions)] = originchart.changed_sibling_pages(edited, edited, "Graph4", ENGINE)
    assert page == "Graph3"

    def unexpected_render(*_):
        pytest.fail("An unreadable sibling must keep its original preview")

    assert originwrite.refresh_page_preview(
        unknown, page, omissions, unexpected_render, render_local=unexpected_render
    ) == (unknown, "retained")
    with pytest.raises(opju.OriginFormatError, match="coordinate system"):
        list(
            originchart.changed_sibling_pages(
                originchart.ProjectPages(raw), edited, "Graph4", ENGINE
            )
        )


def test_axis_settings_identify_a_layer_without_reserving_a_graph_name():

    raw = (FIXTURES / "originlab/Speedometer.opju").read_bytes()
    [(name, _, layers, _)] = opju.read_graphs(raw)[0]
    assert name == "Graph1" and len(layers) == 2
    assert [name for _, _, name in opju._windows(raw)] == ["Book1", "Graph1"]

    # Give the actual window the same encoded prefix as its second layer.
    # Its counted window caption still follows it, and both layers belong to it.
    _, header, _ = opju._windows(raw)[1]
    start, end = opju.record_frame(raw, header)
    packed = raw[header:end]
    last = list(opju.sparse_tokens(packed))[-1][3]
    fields = opju.sparse(packed, 0, last)
    fields[2:27] = b"_" + bytes(24)
    packed = b"\x03\0\0_" + originwrite._literal_runs(fields[3:])
    renamed = originwrite._assemble(
        raw, {(start, end): b"\x80" + opju.encode_varint(len(packed)) + packed}
    )
    [(name, _, layers, _)] = opju.read_graphs(renamed)[0]
    assert name == "_" and len(layers) == 2


def test_worksheet_scans_use_the_full_book_name_across_sheets(monkeypatch):
    raw = (FIXTURES / "originlab/multiBridge.opju").read_bytes()
    (first, book, _), (_, _, graph) = opju._windows(raw)
    # Preserve byte lengths. The table and window spell the book name differently.
    raw = raw[:first].replace(b"Book1", b"run_2") + raw[first:].replace(b"Book1", b"Run_2")
    scan = opju.worksheet_headers
    scans = []

    def observe(data, start, stop, *, columns):
        scans.append((start, columns))
        return scan(data, start, stop, columns=columns)

    monkeypatch.setattr(opju, "worksheet_headers", observe)
    [(page, *_)], ids, records = opju.read_graphs(raw)
    assert page == graph
    assert [ids[i] for i in (1, 5, 12)] == ["run_2_A", "run_2_A@2", "run_2_A@3"]
    assert [records[ids[i]].labels.sheet_number for i in (1, 5, 12)] == [1, 2, 3]
    assert scans == [(book, True)]


def test_embedded_layer_does_not_take_ownership_of_the_enclosing_worksheet():
    raw = (FIXTURES / "originlab/Speedometer.opju").read_bytes()
    graphs, ids, records = opju.read_graphs(raw)
    assert ids
    # An embedded layer can share the prefix and nominal DPI of a window.
    # Its following packet contains binary settings, not a window caption.
    start, end = opju.record_frame(raw, graphs[0][2][1])
    embedded = b"\n" + raw[start:end] + b"\x04\x02\xf0\x6a\n\x80"
    (_, worksheet, _), _ = opju._windows(raw)
    at = opju.record_end(raw, worksheet)
    size, body = opju.varint(raw, at)
    insert = body + size + 1
    modified = raw[:insert] + embedded + raw[insert:]
    assert [name for _, _, name in opju._windows(modified)] == ["Book1", "Graph1"]
    _, reopened_ids, reopened_records = opju.read_graphs(modified)
    assert reopened_ids == ids and reopened_records.keys() == records.keys()


def test_connected_box_maps_actual_samples_and_five_distinct_whisker_parts():

    raw = (FIXTURES / "originlab/MeanConnBox.opju").read_bytes()
    _, chart, edits, _ = originchart.import_page(raw, ENGINE)
    model = chart["model"]
    data = model["dataset"]["columns"]
    series = {item["id"]: item for item in model["series"]}
    means = series["means"]
    samples = means["sample_means"]["columns"]
    assert samples == ["Book1_" + letter for letter in "ABCDEF"]
    assert [len(data[key]) for key in samples] == [22] * 6
    assert chartmodel.series_coordinates(means, data)[1] == pytest.approx(
        [91.59454545, 77.09772727, 31.25545455, 19.88772727, 13.40909091, 13.01590909]
    )
    assert _group_ticks(model, edits) == [f"g{i}" for i in range(1, 7)]
    assert len(series) == 37
    for i, (q1, q3, low, high) in enumerate(
        (
            (79.17, 102.06, 64.9, 119.21),
            (49.69, 107.56, 27.69, 122.28),
            (17.3, 43.06, 8.27, 60.18),
            (15.62, 24, 13.97, 30.12),
            (12.6, 16.16, 7.82, 18.92),
            (9.03, 16.32, 5.24, 26.12),
        ),
        1,
    ):

        def coords(suffix):
            return chartmodel.series_coordinates(series[f"plot{i}" + suffix], data)

        assert coords("")[0] == pytest.approx([i - 0.275, i + 0.275, i + 0.275, i - 0.275])
        assert coords("")[1] == pytest.approx([q1, q1, q3, q3])
        assert coords("_lower")[1] == pytest.approx([q1, low])
        assert coords("_upper")[1] == pytest.approx([q3, high])
        assert coords("_low_cap")[0] == pytest.approx([i - 0.1375, i + 0.1375])
        assert coords("_high_cap")[1] == pytest.approx([high, high])
    assert [
        len(chartmodel.series_coordinates(series[f"plot{i}_outliers"], data)[1])
        for i in range(1, 7)
    ] == [0, 0, 0, 0, 2, 1]


def test_mapped_line_resolves_both_native_colour_references_and_interval_table():
    raw = (FIXTURES / "originlab/ColormapLine.opju").read_bytes()
    _, chart, _, _ = originchart.import_page(raw, ENGINE)
    model = chart["model"]
    (series,) = model["series"]
    scale = series["stroke_scale"]
    assert (series["x"], series["y"], scale["column"]) == ("Book1_A", "Book1_B", "Book1_C")
    assert all(len(c) == 500 for c in model["dataset"]["columns"].values())
    assert series["style"]["linewidth"] == 1.5
    assert len(scale["levels"]) == 73 and len(scale["colors"]) == 72
    assert (scale["colors"][0], scale["colors"][-1]) == ("#FF0000", "#0000FF")
    assert (scale["under"], scale["over"]) == ("#000000", "#C0C0C0")
    assert scale["colorbar_ticks"] == pytest.approx([i / 4 for i in range(-4, 5)])
    assert series["cbar_node"] == "color_scale"
    assert b"10|Book1_C" in raw
    # A stale textual reference must never silently bind the pen to a different column.
    for bad in (b"10|Book1_B", b"17|Book1_C"):
        with pytest.raises(opju.OriginFormatError):
            originchart.import_page(raw.replace(b"10|Book1_C", bad), ENGINE)


def test_labelled_heatmap_requires_the_referenced_sheet_and_a_literal_cell_reference():

    raw = (FIXTURES / "originlab/HeatmapLabel.opju").read_bytes()
    page, _, _, _ = originchart.select_page(raw, "Graph2")
    _, _, at = next(opju.plot_headers(raw, page[2][0], page[3]))
    frame, body = opju.plot_settings(raw, at, page[3])
    link = b"%([]$(page.active+1),ix+1,iy,.2)"
    assert body.count(link) == 1
    for reference, reason in (
        (link.replace(b"active+1", b"active+2"), "label worksheet range|text worksheet range"),
        (link.replace(b"ix+1", b"ix*1"), "label formula"),
    ):
        packet = originwrite._literal_runs(body.replace(link, reference))
        controlled = originwrite._assemble(raw, {frame: opju.encode_varint(len(packet)) + packet})
        with pytest.raises(opju.OriginFormatError, match=reason):
            originchart.import_page(controlled, ENGINE)

    # A file can contain the text bytes but still hide the last row in its
    # worksheet window. Reimport must inspect both headers, as the Viewer does.
    _, _, records, _ = originchart.select_page(raw, "Graph2")
    rec = records["Book1_H@2"]
    start = rec.labels.header_start
    tag, stop = opju.record_frame(raw, start)
    payload = bytearray(raw[start:stop])
    originwrite._replace_sparse(payload, 11, struct.pack("<I", 4), allow_resize=True)
    mismatched = originwrite._assemble(
        raw, {(tag, stop): b"\x80" + opju.encode_varint(len(payload)) + payload}
    )
    with pytest.raises(opju.OriginFormatError, match="row bounds"):
        originchart.import_page(mismatched, ENGINE)


def test_reusing_a_pooled_heatmap_label_extends_its_native_text_row_extent():
    from copy import deepcopy

    raw = (FIXTURES / "originlab/HeatmapLabel.opju").read_bytes()
    layout = {}
    _, chart, _, _ = originchart.import_page(raw, ENGINE, layout=layout)
    before = chart["model"]["dataset"]
    after = deepcopy(before)
    after["grids"]["grid1"]["labels"][5][6] = "***"
    rec = layout["grid_label_sources"]["grid1"][6]
    original_pool = originstrings.read(raw, rec, limit=100)
    assert (rec.used, original_pool.last_row) == (5, 4)
    changes = originworksheet.changes(raw, before, after, layout)
    saved = originwrite._assemble(raw, changes)
    _, _, records, _ = originchart.select_page(saved, "Graph2")
    reopened = records["Book1_H@2"]
    pool = originstrings.read(saved, reopened, limit=100)
    assert (reopened.used, pool.last_row, pool.words) == (6, 5, original_pool.words)
    assert originchart.import_page(saved, ENGINE)[1]["model"]["dataset"] == after

    # With only the two worksheet counts updated, the Viewer hides the last
    # cell even though the string and its row reference are both present.
    del changes[rec.end, original_pool.bounds[1]]
    with pytest.raises(opju.OriginFormatError, match="native text row bounds"):
        originchart.import_page(originwrite._assemble(raw, changes), ENGINE)


def test_triangle_uses_the_plot_range_and_both_linked_axes_before_trusting_a_stale_allocation():

    raw = (FIXTURES / "originlab/triHeatmap.opju").read_bytes()
    page, _, records, _ = originchart.select_page(raw, "Graph1")
    plot, begin, end = next(opju.plot_headers(raw, page[2][0], page[3]))
    assert records["VM2"].used == 48 and struct.unpack_from("<II", plot, 7) == (0, 64)
    # The other virtual matrix still has a 64-cell allocation. Its shorter
    # Y coordinate series cannot identify the rows selected by this plot.
    assert records["VM1"].used == 64 and records["VM1__1"].used == 6
    for wrong in (b"VM1.sub(y)", b"VM2.sub(z)"):
        key = b"VM2.sub(y)"
        assert raw.count(key) == 1
        with pytest.raises(opju.OriginFormatError, match="coordinate series"):
            originchart.import_page(raw.replace(key, wrong), ENGINE)

    span, body = opju.plot_settings(raw, end, page[3])
    token = b"\x04\x00\x00\x00.2*\x00"
    assert body.count(token) == 1
    bad = _replace_plot_settings(raw, span, body.replace(token, token.replace(b".2*", b"*2*")))
    with pytest.raises(opju.OriginFormatError, match="numeric label format"):
        originchart.import_page(bad, ENGINE)


def test_quartile_components_follow_three_samples_and_six_native_legend_keys():
    from tavotto.engine import chartmodel, originquartiles

    raw = (FIXTURES / "originlab/BoxStyle.opju").read_bytes()
    _, chart, patches, omissions = originchart.import_page(raw, ENGINE)
    assert omissions == []
    model = chart["model"]
    series = {s["id"]: s for s in model["series"]}
    data = model["dataset"]["columns"]
    assert len(series) == 27
    assert _group_ticks(model, patches) == [
        "Samsung",
        "Nokia/Microsoft",
        "Apple",
    ]
    for i, (key, q1, q3, low, high) in enumerate(
        (
            ("Book1_A", 79.17, 102.06, 64.9, 119.21),
            ("Book1_B", 49.69, 107.56, 27.69, 122.28),
            ("Book1_C", 17.3, 43.06, 8.27, 60.18),
        ),
        1,
    ):
        assert len(data[key]) == 22

        def ys(suffix):
            s = series[f"plot{i}{suffix}"]
            assert s["y"] == key
            return chartmodel.series_coordinates(s, data)[1]

        assert ys("") == pytest.approx([q1, q1, q3, q3])
        assert ys("_mean") == pytest.approx([mean(data[key])])
        assert ys("_lower") == pytest.approx([q1, low])
        assert ys("_upper") == pytest.approx([q3, high])
        assert ys("_inner_outliers") == []
        assert ys("_extreme_outliers") == ([146.06] if i == 3 else [])
    assert [
        (entry["series"], entry["label"]) for entry in chart["binding"]["legend"][0]["entries"]
    ] == [
        ("plot1", "25%~75%"),
        ("plot1_upper", "Range within 1.5IQR"),
        ("plot1_median", "Median Line"),
        ("plot1_mean", "Mean"),
        ("plot1_inner_outliers", "Outliers"),
        ("plot1_extreme_outliers", "Extreme Values"),
    ]
    assert originquartiles.legend_entry(r"\l(3,OE) Apple", 3) == (
        "plot3_extreme_outliers",
        "Apple",
        "Apple",
    )
    with pytest.raises(opju.OriginFormatError):
        originquartiles.legend_entry(r"\l(4,OE) Apple", 3)
    with pytest.raises(opju.OriginFormatError):
        originquartiles.legend_entry(r'\l(1,O) %(1,@V"Box_OE")', 3)


def test_quartile_outlier_classes_at_the_exact_inner_and_outer_fences():
    from tavotto.engine.boxstats import box_coordinates

    sample = [
        29,
        30,
        44,
        45,
        60,
        60,
        60,
        61,
        62,
        63,
        64,
        65,
        66,
        67,
        68,
        69,
        70,
        70,
        71,
        85,
        100,
        101,
    ]

    def values(part):
        return box_coordinates({"part": part}, 1, sample, notched=False)[1]

    # Q1=60, Q3=70. Independent Viewer output shows triangles at 30, 44 and 100.
    assert values("inner_outliers") == [30, 44, 100]
    assert values("extreme_outliers") == [29, 101]
    assert values("lower") == [60, 45]
    assert values("upper") == [70, 85]


def test_category_rename_keeps_the_active_table_and_dormant_worksheet_cells():

    raw = (FIXTURES / "originlab/Schoeller.opju").read_bytes()

    def locate(content):
        _, _, columns, _ = originchart.select_page(content, "Graph3")
        return columns["Book1_A"]

    src = locate(raw)
    assert (src.used, src.rows) == (9, 30)
    (cells, *_), native = origincategories._read(raw, src, 30)
    assert len(set(cells) - set(native) - {""}) == 17
    assert native == cells[:9]
    edits = {4: "Well α", 8: cells[0]}
    saved = originwrite._assemble(raw, origincategories.rewrite(raw, src, edits))
    dst = locate(saved)
    (updated, *_), active = origincategories._read(saved, dst, 30)
    assert updated == [edits.get(i, value) for i, value in enumerate(cells)]
    assert active == list(dict.fromkeys(updated[:9]))
    assert (dst.used, dst.rows) == (9, 30)
    with pytest.raises(opju.OriginFormatError, match="active worksheet"):
        origincategories.rewrite(raw, src, {9: "outside"})


def test_renaming_one_schoeller_well_preserves_an_explicit_category_order():

    raw = (FIXTURES / "originlab/Schoeller.opju").read_bytes()
    _, _, records, _ = originchart.select_page(raw, "Graph3")
    rec = records["Book1_A"]
    (cells, _, frame, end, prefix, buckets), active = origincategories._read(raw, rec, 30)
    # A saved category list can contain a manually ordered level with no active sample.
    declared = [active[8], "reserved", *active[:8]]

    def entry(i, label):
        word = label.encode()
        return opju.encode_varint(len(word)) + word + opju.encode_varint(2 * (i + 1))

    table = (
        prefix
        + opju.encode_varint(len(declared))
        + opju.encode_varint(buckets)
        + b"".join(entry(i, label) for i, label in enumerate(declared))
        + bytes(2)
    )
    source = originwrite._assemble(
        raw, {(rec.start + frame, rec.start + end): opju.encode_varint(len(table)) + table}
    )
    _, _, records, _ = originchart.select_page(source, "Graph3")
    saved = originwrite._assemble(
        source, origincategories.rewrite(source, records["Book1_A"], {4: "renamed"})
    )
    _, _, records, _ = originchart.select_page(saved, "Graph3")
    (after, *_), names = origincategories._read(saved, records["Book1_A"], 30)
    assert names == ["renamed" if name == active[4] else name for name in declared]
    assert after[9:] == cells[9:]


def test_chord_does_not_read_a_byte_counted_list_as_a_palette():
    raw = (FIXTURES / "originlab/CorrChord.opju").read_bytes()
    (_, _, [a], stop), *_ = originchart.select_page(raw, None)
    [(_, _, end)] = opju.plot_headers(raw, a, stop)
    frame, body = opju.plot_settings(raw, end, stop)
    # Key 40 in the point directory, not the identical earlier palette.
    key = bytes.fromhex("01000000 28000000 48000000")
    offset = body.index(key + bytes.fromhex("63111111 01000100 0e000000")) + len(key)
    # Preserve the payload and its exact extent (14 colours = 56 bytes).
    body[offset : offset + 12] = bytes.fromhex("98111111 00000100 38000000")
    wrong = _replace_plot_settings(raw, frame, body)
    with pytest.raises(opju.OriginFormatError, match="chord colour list"):
        originchart.import_page(wrong, ENGINE)


def test_schoeller_profiles_bind_their_sample_names_by_worksheet_reference_and_id():
    raw = (FIXTURES / "originlab/Schoeller.opju").read_bytes()
    (_, _, [a], z), ids, columns, _ = originchart.select_page(raw, None)
    plots = list(opju.plot_headers(raw, a, z))
    version = 0x55
    assert len(plots) == 7
    for i, (h, _, end) in enumerate(plots):
        role = 18 if i == 0 else 16
        plot = opju.plot_column_bindings(raw, end, z, ids, version, roles={role})
        names = plot.columns
        assert names == {role: "Book1_A"}
        assert opju.worksheet_labels(raw, columns[names[role]].labels)[1] == "well_name"
        data = ids[opju.uint16(h, 4)]
        assert (
            opju.worksheet_labels(raw, columns[data].labels)[1]
            == ["Ca", "Mg", "Na", "K", "HCO3", "Cl", "SO4"][i]
        )
    _, _, end = plots[0]
    # Both the worksheet role and the style version are mandatory, even when
    # every stored name and column ID is consistent.
    for expected, roles in [(version, {16, 18}), (version + 1, {18})]:
        with pytest.raises(opju.OriginFormatError):
            opju.plot_column_bindings(raw, end, z, ids, expected, roles=roles)
    n, begin = opju.varint(raw, end)
    props = raw[begin : begin + n]
    for at in (props.index(b"18|Book1_A") + 9, props.index(b"S_HISTOGRAM") + len(b"S_HISTOGRAM")):
        wrong = raw[: begin + at] + b"Z" + raw[begin + at + 1 :]
        with pytest.raises(opju.OriginFormatError):
            opju.plot_column_bindings(wrong, end, z, ids, version, roles={18})


def test_profile_import_detects_stale_bins_that_hide_native_connectors():

    raw = (FIXTURES / "originlab/Schoeller.opju").read_bytes()
    _, _, records, _ = originchart.select_page(raw, None)
    # Changing just the sodium cell hides this well's two adjacent segments in Origin Viewer.
    frame, payload = originworksheet._rewrite_column(raw, records["Book1_D"], {4: 3.21})
    stale = originwrite._assemble(raw, {frame: payload})
    with pytest.raises(opju.OriginFormatError, match="bin counts differ"):
        originchart.import_page(stale, ENGINE)


def test_bubble_symbol_uses_the_plotted_sheet_and_native_size_factor():

    raw = (FIXTURES / "originlab/MatrixBubble.opju").read_bytes()
    (_, _, [start], stop), _, records, _ = originchart.select_page(raw, "Graph2")
    _, begin, end = next(opju.plot_headers(raw, start, stop))

    def chart(blob):
        return originchart.import_page(blob, ENGINE)[1]["model"]

    baseline = chart(raw)
    assert "xlabel_tick_clearance" in baseline["axes"][0]
    columns = baseline["dataset"]["columns"]
    assert set(columns) == {"Book2_A@2", "Book2_B@2", "Book2_C@2"}
    # The matrix on sheet one has a second copy of the same values.
    source = originworksheet._rewrite_column(raw, records["Book2_B"], {0: 70})
    decoy = chart(originwrite._assemble(raw, dict([source])))
    assert decoy["dataset"] == baseline["dataset"]
    assert decoy["series"] == baseline["series"]
    packet = bytearray(raw[begin:end])
    originwrite._replace_sparse(packet, 86, struct.pack("<f", 0.12), allow_resize=True)
    frame = opju.record_frame(raw, begin)
    altered = chart(
        originwrite._assemble(raw, {frame: b"\x80" + opju.encode_varint(len(packet)) + packet})
    )
    assert altered["dataset"] == baseline["dataset"]
    original = baseline["series"][0]["point_scale"]
    actual = altered["series"][0]["point_scale"]
    assert actual["size_key"] == original["size_key"]
    assert actual["colors"] == original["colors"]
    assert actual["diameter_factor"] / original["diameter_factor"] == pytest.approx(
        0.12 / 0.2211981564760208
    )


def test_floating_column_worksheet_ticks_are_independent_of_label_and_connector_visibility():

    raw = (FIXTURES / "originlab/EnergyDiagram.opju").read_bytes()
    selected, ids, _, _ = originchart.select_page(raw, None)
    (_, _, (layer,), stop) = selected
    fields, layout = {}, {}
    originchart.import_page(raw, ENGINE, fields=fields, layout=layout)
    head = next(opju.plot_headers(raw, layer, stop))
    frame_start, begin, end = layout["axis_frames"][2]
    tag = next(i for i, name in ids.items() if name == "Book1_D@2")
    # The original X scale requests text from dataset zero (no labels). A
    # different reference resolves each integer X tick to a worksheet row.
    replacements = {}
    for frame, start, finish, offset, replacement in [
        ((frame_start, end), begin, end, 35, struct.pack("<H", tag)),
        (opju.record_frame(raw, head[1]), head[1], head[2], 372, bytes([head[0][372] & ~16])),
    ]:
        packet = bytearray(raw[start:finish])
        originwrite._replace_sparse(packet, offset, replacement, allow_resize=True)
        replacements[frame] = b"\x80" + opju.encode_varint(len(packet)) + packet
    changed = originwrite._assemble(raw, replacements)
    _, chart, edits, _ = originchart.import_page(changed, ENGINE)
    model = chart["model"]
    assert model["axes"][0]["row_tick_labels"] == {"x": "Book1_D@2"}
    assert model["dataset"]["columns"]["Book1_D@2"] == ["Base", "A1", "A2", "TS", "P"]
    assert {
        edit["gid"]
        for edit in edits
        if edit["prop"] == "visible"
        and edit["value"] is False
        and edit["gid"].startswith("fig.texts_")
    } == {f"fig.texts_{i}" for i in range(5)}
    assert {"gid": "axes_0.lines_0", "prop": "visible", "value": False} not in edits


@pytest.mark.parametrize("name", ["2ZsXYZBars", "g3DStackedBar"])
def test_xyz_ordinate_requires_the_expected_record_even_with_a_valid_axis_byte(name):
    raw = (FIXTURES / "originlab" / f"{name}.opju").read_bytes()
    (_, _, [start], stop), *_ = originchart.select_page(raw, None)
    *_, (_, _, end) = opju.plot_headers(raw, start, stop)
    frame, settings = opju.plot_settings(raw, end, stop)
    assert settings[379] in (0, 24)
    settings[0] += 1
    wrong = _replace_plot_settings(raw, frame, settings)
    with pytest.raises(opju.OriginFormatError, match="ordinate binding"):
        originchart.import_page(wrong, ENGINE)


def test_double_y_stack_reads_each_plot_settings_even_when_header_and_comments_are_stale():

    raw = (FIXTURES / "originlab/2Ys_StackedCol.opju").read_bytes()
    (_, _, layers, stop), *_ = originchart.select_page(raw, "Graph3")
    plots = list(opju.plot_headers(raw, layers[0], stop))
    frame, settings = opju.plot_settings(raw, plots[1][2], plots[2][1])
    # Moving just C to the left ordinate in Origin Viewer also moves C's
    # baseline onto B. The former header bit and the comment still say right.
    assert settings[379] == 24
    settings[379] = 8
    changed = _replace_plot_settings(raw, frame, settings)
    _, chart, _, _ = originchart.import_page(changed, ENGINE, page="Graph3")
    model = chart["model"]
    assert [s["axes"] for s in model["series"]] == ["axis", "axis", "axis", "right"]
    assert [s["indexed_stack"]["group"] for s in model["series"]] == [
        "axis",
        "axis",
        "axis",
        "right",
    ]


def test_system_parameter_captions_read_the_plotted_sheet_and_ordered_label_rows():

    raw = (FIXTURES / "originlab/StackedColMultiP.opju").read_bytes()
    (page, head, layers, stop), ids, records, _ = originchart.select_page(raw, "Graph1")
    curves = [
        (r, ids[opju.uint16(r, 35)], ids[opju.uint16(r, 4)])
        for r, *_ in opju.plot_headers(raw, layers[0], stop)
    ]
    texts = originchart._texts(raw, layers[0], stop, {}, {})
    actual = records["Book1_B@2"]
    assert originstrings.parameters(raw, actual) == ["G1", "1"]
    assert originstrings.parameters(raw, records["Book1_B"]) == []
    assert originstrings.parameters(raw, records["Book1_E@2"]) == ["G2", "1"]
    size, start = opju.varint(raw, actual.end)
    packet = raw[start : start + size]
    # Both native arrays contain the same strings. Viewer follows only the ordered rows.
    other = packet.replace(b"G1", b"Q7", 1)
    assert other != packet
    controlled = raw[:start] + other + raw[start + size :]
    assert originstrings.parameters(controlled, actual) == ["G1", "1"]

    def caption(formula, custom=None):
        diagnostics = []
        return originchart._caption(
            formula,
            curves,
            lambda key: (records[key].labels, opju.worksheet_labels(raw, records[key].labels)),
            head,
            custom,
            diagnostics,
            parameters=lambda key: originstrings.parameters(raw, records[key]),
        )

    assert caption(texts["_TITLE"][0]) == "G1"
    assert [caption(f"%({i})", "@LP2") for i in range(1, 4)] == ["1", "2", "3"]
    assert caption("%(3,@LP) / %(2,@LP2)") == "G1 / 2"
    assert caption("%(1,@LP3)") == ""
    with pytest.raises(opju.OriginFormatError):
        originstrings.parameters(raw[: start + size - 1], actual)


def test_next_plot_arrows_respect_direction_target_and_active_head_record():

    source = (FIXTURES / "originlab/arrow.opju").read_bytes()
    graph, *_ = originchart.select_page(source, None)
    _, _, (start,), stop = graph
    (_, pos, first_end), (_, second, _) = opju.plot_headers(source, start, stop)
    frame, end = opju.record_frame(source, pos)

    def change_target(selector):
        header = bytearray(source[pos:end])
        originwrite._replace_sparse(header, 422, bytes([selector]), allow_resize=True)
        return originwrite._assemble(
            source, {(frame, end): b"\x80" + opju.encode_varint(len(header)) + header}
        )

    # The unused horizontal direction has an independent low-nibble target.
    _, chart, *_ = originchart.import_page(change_target(0x31), ENGINE)
    assert chart["model"]["series"][0]["event_span"]["end_column"] == "Book1_C"
    with pytest.raises(opju.OriginFormatError, match="exchanged axes"):
        originchart.import_page(change_target(0x20), ENGINE)

    record, settings = opju.plot_settings(source, first_end, second)
    active = len(settings) - 33
    assert struct.unpack_from("<I", settings, active + 12) == (1,)
    value = bytearray(settings)
    struct.pack_into("<I", value, active + 12, 0)
    without_head = _replace_plot_settings(source, record, value)
    _, chart, *_ = originchart.import_page(without_head, ENGINE)
    assert chart["model"]["series"][0]["event_span"] == {"axis": "x", "end_column": "Book1_C"}


def test_full_circle_outer_ticks_follow_the_far_angular_axis_and_older_panels_stay_bare():
    from xml.etree import ElementTree

    from tavotto.engine import chartprofile, svgchart

    source = (FIXTURES / "originlab/pColormapLine.opju").read_bytes()
    _, chart, patches, _ = originchart.import_page(source, ENGINE)
    polar = chart["model"]["axes"][0]["polar"]
    # 8 磅（700 单位/英寸）的主刻度、均分一次的次刻度，都朝圆心
    assert polar["angular_rim"] == {
        "color": "#000000",
        "linewidth": 1.0,
        "length": pytest.approx(8 * 72 / 70),
        "minor_count": 1,
        "major": "in",
        "minor": "in",
    }

    def strokes(model):
        fragment = svgchart.scaffold_fragment(
            model,
            {"w_pt": 772, "h_pt": 591, "view_box": [0, 0, 772, 591]},
            patches=patches,
            render_profile=chartprofile.NATIVE_PROFILE,
        )["fragment"]
        return sum(e.tag.endswith("}use") for e in ElementTree.fromstring(fragment).iter())

    older = {k: v for k, v in polar.items() if k != "angular_rim"}
    model = chart["model"]
    bare = {**model, "axes": [{**model["axes"][0], "polar": older}, *model["axes"][1:]]}
    # 十二个主刻度、十二个次刻度，每个一笔
    assert strokes(model) - strokes(bare) == 24


def test_full_circle_tick_labels_stand_where_origin_puts_them():
    from xml.etree import ElementTree

    from tavotto.engine import chartprofile, svgchart

    source = (FIXTURES / "originlab/pColormapLine.opju").read_bytes()
    _, chart, patches, _ = originchart.import_page(source, ENGINE)
    model = chart["model"]
    polar = model["axes"][0]["polar"]
    # 外圈 8 磅刻度、半径轴 5 磅刻度：角度标签让开 1.125 倍臂长，半径标签让开 0.7 倍
    assert polar["label_box"] == {
        "angle_gap": pytest.approx(1.125 * 8 * 72 / 70),
        "radial_gap": pytest.approx(0.7 * 5 * 72 / 70),
    }

    def anchors(model):
        fragment = svgchart.scaffold_fragment(
            model,
            {"w_pt": 771.84, "h_pt": 590.76, "view_box": [0, 0, 771.84, 590.76]},
            patches=patches,
            render_profile=chartprofile.NATIVE_PROFILE,
        )["fragment"]
        return {
            node.text: (float(node.get("x")), float(node.get("y")))
            for node in ElementTree.fromstring(fragment).iter()
            if node.tag.endswith("text") and node.get("x")
        }

    # Origin 2027 导出的 PDF 里同一页各标签的基线锚点（磅）：
    # 右半圈取左端，左半圈取右端，正上下方取中点
    expected = {
        "0°": (568.8, 293.0),
        "30°": (538.3, 165.6),
        "60°": (455.0, 82.1),
        "90°": (340.9, 51.6),
        "120°": (227.0, 82.1),
        "150°": (143.5, 165.6),
        "180°": (113.0, 293.0),
        "210°": (143.5, 420.7),
        "240°": (226.7, 504.0),
        "270°": (341.0, 534.5),
        "300°": (455.0, 504.0),
        "330°": (538.3, 420.7),
        # 半径标签在轴线顺时针一侧，末端那个沿轴向外让开外圈
        "0": (342.7, 303.4),
        "16": (390.7, 275.5),
        "32": (438.7, 247.9),
        "48": (487.0, 220.1),
        "63": (541.4, 188.9),
    }
    drawn = anchors(model)
    for text, point in expected.items():
        assert drawn[text] == pytest.approx(point, abs=0.7), text

    # 离正上下、正左右不到 22.5 度的标签按边的中点摆，其余按角摆
    step20 = {**model["axes"][0], "polar": {**polar, "angular_step_deg": 20}}
    fine = anchors({**model, "axes": [step20, *model["axes"][1:]]})
    # 圆心与半径取自 Origin 的 PDF（磅）；20 度：左端在圆上，高度与 0 度一样按文字框居中
    ring = 911 * 0.24 + polar["label_box"]["angle_gap"]
    assert drawn["0°"][1] - fine["20°"][1] == pytest.approx(
        ring * math.sin(math.radians(20)), abs=0.7
    )
    # 80 度：水平居中在圆上那一点
    assert fine["80°"][0] == pytest.approx(
        drawn["90°"][0] + ring * math.cos(math.radians(80)), abs=0.7
    )

    # 半径轴转到别处时，标签仍在顺时针一侧：90 度在右、250 度在左，末端沿轴向外
    for angle, expected in (
        (90, {"16": (344.6, 224.9), "63": (344.6, 50.9)}),
        (250, {"16": (318.6, 331.2), "63": (259.1, 494.6)}),
    ):
        turned = {**model["axes"][0], "polar": {**polar, "label_angle_deg": angle}}
        moved = anchors({**model, "axes": [turned, *model["axes"][1:]]})
        for text, point in expected.items():
            assert moved[text] == pytest.approx(point, abs=0.7), (angle, text)

    older = {k: v for k, v in polar.items() if k != "label_box"}
    before = anchors({**model, "axes": [{**model["axes"][0], "polar": older}, *model["axes"][1:]]})
    # 旧面板没记录这项，仍按原来的位置画
    assert abs(before["210°"][1] - drawn["210°"][1]) > 2


def test_overcrowded_outer_minor_ticks_are_left_out_without_stalling():
    import time
    from xml.etree import ElementTree

    from tavotto.engine import chartprofile, svgchart

    source = (FIXTURES / "originlab/pColormapLine.opju").read_bytes()
    _, chart, patches, _ = originchart.import_page(source, ENGINE)
    model = chart["model"]
    polar = model["axes"][0]["polar"]

    def strokes(step, minor_count):
        rim = {**polar["angular_rim"], "minor_count": minor_count}
        axis = {
            **model["axes"][0],
            "polar": {**polar, "angular_step_deg": step, "angular_rim": rim},
        }
        fragment = svgchart.scaffold_fragment(
            {**model, "axes": [axis, *model["axes"][1:]]},
            {"w_pt": 772, "h_pt": 591, "view_box": [0, 0, 772, 591]},
            patches=patches,
            render_profile=chartprofile.NATIVE_PROFILE,
        )["fragment"]
        return sum(e.tag.endswith("}use") for e in ElementTree.fromstring(fragment).iter())

    started = time.perf_counter()
    # 1 度一根辐线、每格 255 个次刻度约 9.2 万根：只画主刻度
    assert strokes(1, 255) == strokes(1, 0)
    # wallclock-ok: 本机实测整条用例 9 s，满载的 pc 33 s；上限 = 90 s；反证 = 临时画出约 9.2 万根次刻度，本机 526 s 后以 svg_resource_limit 失败
    assert time.perf_counter() - started < 90


def test_archived_marker_sizes_update_only_when_nothing_else_differs():
    geometry = [{"shape": "o", "width": 1.16, "height": 1.16, "offset_y": 0}]

    def update(new, old):
        return originprofiles.archived_marker_updates([{"id": "s", **new}], [{"id": "s", **old}])

    anchor = {"series": "p", "order": "x"}
    column = {"kind": "line", "style": {"marker": "o"}}
    sized = {**column, "bar_anchor": {**anchor, "markers": geometry}}
    for before in (anchor, {**anchor, "stem_profiles": geometry}):
        old = {**column, "bar_anchor": before}
        assert update(sized, old) == {"s": {"bar_anchor": sized["bar_anchor"]}}
        assert update(sized, {**old, "style": {"marker": "s"}}) == {}
        assert update(sized, {**column, "bar_anchor": {**before, "order": "y"}}) == {}

    style = {"marker": "o", "markeredgewidth": 0}
    drawn = {"kind": "scatter", "style": style, "marker_geometry": geometry}
    expected = {"s": {"marker_geometry": geometry, "style": style}}
    for before in (style, {"marker": "o"}):
        old = {"kind": "scatter", "style": before}
        assert update(drawn, old) == expected
        assert update(drawn, {**old, "x": "other"}) == {}
        assert update(drawn, {**old, "style": {**before, "color": "#ff0000"}}) == {}


def test_next_plot_arrow_heads_are_stroked():
    source = (FIXTURES / "originlab/arrow.opju").read_bytes()
    _, chart, _, _ = originchart.import_page(source, ENGINE)
    series = chart["model"]["series"]
    # 3500 × 5000（每英寸 70 单位的千分档），头部填充后再用 2 pt 线身笔描边
    assert series[0]["event_span"]["head_pt"] == pytest.approx([7.2, 10.2857], abs=1e-4)
    assert series[0]["event_span"]["filled_head"] is True


def test_zero_wind_speed_and_an_offset_baseline_match_native_page_units():
    import numpy as np
    from matplotlib import colormaps
    from matplotlib.backends.backend_agg import FigureCanvasAgg
    from matplotlib.colors import Normalize
    from matplotlib.figure import Figure

    from tavotto.engine.chartvectors import VectorCollection

    raw = (FIXTURES / "originlab/WindVectorStick.opju").read_bytes()
    _, chart, _, _ = originchart.import_page(raw, ENGINE)
    model = chart["model"]
    series, axis = model["series"][0], model["axes"][0]
    scale = series["stroke_scale"]
    columns = {key: values[7:10] for key, values in model["dataset"]["columns"].items()}
    columns[series["y"]][0] = 1.37
    columns[scale["vectors"]["magnitude"]][1:] = [0.001, 0]
    xy = np.column_stack((columns[series["x"]], columns[series["y"]]))
    width, height = 725.88, 329.88
    fig = Figure(figsize=(width / 72, height / 72), dpi=72)
    left, top, w, h = axis["rect"]
    ax = fig.add_axes((left / width, 1 - (top + h) / height, w / width, h / height))
    ax.set(xlim=axis["xlim"], ylim=axis["ylim"])
    vectors = VectorCollection(ax, xy, columns, scale, {}, colormaps["viridis"], Normalize(), 1)
    ax.add_collection(vectors)
    FigureCanvasAgg(fig).draw()
    paths = [
        path.vertices + anchor
        for path, anchor in zip(vectors.get_paths(), ax.transData.transform(xy), strict=True)
    ]
    # Viewer skips both the zero and the positive speed that quantises to zero.
    assert len(vectors.get_array()) == 3
    assert all(np.ptp(path, axis=0).max() == 0 for path in paths[1:])
    polygon = paths[0]
    tip_and_corners = np.column_stack((polygon[5:8, 0], height - polygon[5:8, 1])) / 0.12
    assert [tuple(np.rint(row)) for row in tip_and_corners[:1]] == [(1146, 1085)]
    assert sorted(tuple(np.rint(row)) for row in tip_and_corners[1:]) == [
        (1082, 1053),
        (1097, 1033),
    ]


def test_worksheet_report_projects_only_its_graph_and_binds_widths_to_samples():
    from dataclasses import replace

    raw = (FIXTURES / "originlab/BoxNWidth.opju").read_bytes()
    (sheet,) = originembedded.sheet_graphs(raw)
    assert sheet.name == "[Book2]GBoxGraph1"
    assert list(originchart._project_pages(raw)) == [sheet.name]
    projected = sheet.project(raw)
    assert sheet.repack(projected) == raw
    with pytest.raises(originchart.PageSelectionRequired) as selection:
        originchart.select_page(projected, None)
    assert selection.value.pages == ["Graph1", sheet.name]
    with pytest.raises(opju.OriginFormatError, match="edited worksheet graph"):
        sheet.repack(raw)
    # An ordinary worksheet object in the same counted property is not a graph.

    desc = bytearray(sheet.prefix)
    struct.pack_into("<I", desc, 20, 1025)

    body = desc + sheet.graph
    encoded = struct.pack("<I", len(body)) + opju.lz4_literal_prefix(len(body)) + body
    payload = b"\x01\x09_SEPD\x05\x01" + opju.encode_varint(len(encoded)) + b"\0" + encoded + b"\0"
    cell_object = originwrite._assemble(
        raw, {sheet.span: opju.encode_varint(len(payload)) + payload}
    )
    assert originembedded.sheet_graphs(cell_object) == []
    with pytest.raises(opju.OriginFormatError, match="owner changed"):
        replace(sheet, sheet="Other").repack(sheet.project(raw))

    _, chart, edits, omissions = originchart.import_page(raw, ENGINE, page=sheet.name)
    model = chart["model"]
    assert omissions == []
    assert model["texts"][0]["text"] == "Sales" and model["axes"][0]["xlabel"] == "Product"
    table = model["axes"][0]["tick_label_table"]
    assert (table["prefix"], table["suffix"]) == ("N=", "")
    assert table["labels"] == ["Ground beef", "Ham", "Bacon", "Sirloin", "Round Steak"]
    columns = model["dataset"]["columns"]
    bodies = [s for s in model["series"] if s.get("quartile_box", {}).get("part") == "body"]
    assert len(bodies) == 5 and len(model["series"]) == 45
    assert table["columns"] == [series["y"] for series in bodies]
    widths = []
    for series, count in zip(bodies, [264, 124, 415, 283, 408], strict=True):
        assert len(columns[series["y"]]) == count
        x, _ = chartmodel.series_coordinates(series, columns)
        widths.append(max(x) - min(x))
    # Actual Viewer fill spans in the original 1028 px worksheet window.
    # Stroke and raster rounding leave a one-to-two pixel difference.
    assert [w * 108.2 for w in widths] == pytest.approx([54, 24, 85, 58, 84], abs=2)
    shorter = {**columns, bodies[2]["y"]: columns[bodies[2]["y"]][:200]}
    x, _ = chartmodel.series_coordinates(bodies[0], shorter)
    assert max(x) - min(x) == pytest.approx(0.8 * 264 / 408)


def test_worksheet_tick_table_preserves_unknown_formula_and_decodes_literal():

    raw = (FIXTURES / "originlab/BoxNWidth.opju").read_bytes()
    (sheet,) = originembedded.sheet_graphs(raw)
    projected = sheet.project(raw)
    (page,), _, _ = opju.read_graphs(projected)
    cartesian = originaxisstyle.read(projected, page[2][0], page[3])
    for text, understood in ((b"Trials=777", True), (b'%(?, @F"count(this,1)")', False)):
        span, value = cartesian.write(
            projected, {("x", "near"): {"row_format": text}}, opju.encode_varint
        )
        control = sheet.repack(originwrite._assemble(projected, {span: value}))
        _, panel, _, omissions = originchart.import_page(control, ENGINE, page=sheet.name)
        axis = panel["model"]["axes"][0]
        if understood:
            assert not omissions and axis["tick_label_table"]["text"] == "Trials=777"
        else:
            assert "axis_format" in omissions and "tick_label_table" not in axis


def test_resized_samples_keep_unused_cells_and_statistics_in_the_native_worksheet():
    import statistics

    raw = (FIXTURES / "originlab/HorBox.opju").read_bytes()

    def load(project):
        layout = {}
        _, chart, _, _ = originchart.import_page(project, ENGINE, fields={}, layout=layout)
        return chart["model"]["dataset"], layout

    before, layout = load(raw)
    source = "Book1_A"
    record, rows = layout["worksheet_views"][source]
    assert len(rows) == 264 and record.rows == record.used == 415
    new = {**before["columns"], source: [*before["columns"][source], 7.5]}
    after = {"columns": new}
    changes = originworksheet.changes(raw, before, after, layout)
    updated = originwrite._assemble(raw, changes)
    actual, metadata = load(updated)
    assert actual == after
    rec, _ = metadata["worksheet_views"][source]
    assert (rec.rows, rec.used) == (415, 415)
    physical = opju._column(updated, rec, 415, include_unused=True)
    assert physical[:265] == new[source] and all(map(opju.is_missing, physical[265:]))
    result = dict(metadata["box_histograms"])[source]
    desc, pos = originboxstorage.section(result.stats, 8)
    bins, _ = originboxstorage.section(result.stats, pos)
    assert (
        struct.unpack_from("<Q", desc)[0]
        == sum(x for (x,) in struct.iter_unpack("<I", bins))
        == 265
    )
    assert struct.unpack_from("<d", desc, 32)[0] == pytest.approx(statistics.mean(new[source]))
    result.check_profile_bins(new[source])

    # Removing the same observation again restores the physical gap without
    # shifting any adjacent series or changing the original sheet's 415 rows.
    restored = originwrite._assemble(
        updated, originworksheet.changes(updated, after, before, metadata)
    )
    restored_data, restored_meta = load(restored)
    assert restored_data == before
    restored_column, _ = restored_meta["worksheet_views"][source]
    assert opju.is_missing(opju._column(restored, restored_column, 415)[264])


def test_partial_box_range_cannot_resize_away_an_unplotted_observation():

    raw = (FIXTURES / "originlab/HorBox.opju").read_bytes()
    layout = {}
    _, panel, _, _ = originchart.import_page(raw, ENGINE, fields={}, layout=layout)
    source = "Book1_A"
    # This full column already has 151 trailing blanks. A plot ending at
    # physical row 264 still has the same 264 points, but owns a selected range.
    ((span, last),) = layout["sample_ranges"][source]
    frame = opju.record_frame(raw, span[0])
    changes = {}
    originworksheet._set_header_counts(raw, changes, frame, [(11, last, 264)])
    partial = originwrite._assemble(raw, changes)
    scoped = {}
    _, chart, _, _ = originchart.import_page(partial, ENGINE, fields={}, layout=scoped)
    before = chart["model"]["dataset"]
    alias = source + "[0:264]"
    assert before["columns"][alias] == panel["model"]["dataset"]["columns"][source]
    after = {"columns": {**before["columns"], alias: before["columns"][alias][:-1]}}
    with pytest.raises(opju.OriginFormatError, match="original plotted rows"):
        originworksheet.changes(partial, before, after, scoped)


def test_marginal_box_guides_match_the_original_project_preview():
    from io import BytesIO
    from xml.etree import ElementTree

    from PIL import Image

    raw = (FIXTURES / "originlab/BoxHist.opju").read_bytes()
    scaffold, state, _, _ = originchart.import_page(raw, ENGINE)
    model = state["model"]
    (_, _, (layer,), stop), *_ = originchart.select_page(raw, "Graph2")
    ((a, b),) = [(a, b) for a, b in opju.preview_directory(raw)[2] if layer < a < b < stop]
    original = Image.open(BytesIO(raw[a:b])).convert("RGB")
    _, _, page_width, _ = map(float, ElementTree.fromstring(scaffold).attrib["viewBox"].split())
    ax = model["axes"][0]
    left, _, width, _ = ax["rect"]
    lo, hi = ax["xlim"]
    columns = model["dataset"]["columns"]
    guides = [sr for sr in model["series"] if "percentile_guide" in sr]
    assert {s["percentile_guide"] for s in guides} == {0, 25, 50, 75, 100}
    # In the clear strip between the box and bars, each full-height stroke
    # must coincide with its projected worksheet statistic in the saved preview.
    for series in guides:
        (value, end), y = chartmodel.series_coordinates(series, columns)
        assert value == end and y == [0, 1]
        x = round((left + width * (value - lo) / (hi - lo)) * original.width / page_width)
        red = series["style"]["color"] == "#F14040"

        def matches(column):
            for row in range(68, 95):
                r, g, b = original.getpixel((column, row))
                if not (r - g > 25 and g == b if red else r == g == b and r < 245):
                    return False
            return True

        assert any(matches(pixel) for pixel in range(x - 1, x + 2))

    # The formula owns the line. A different expression may have the same saved result.
    altered = raw.replace(b"Min(plotdata", b"Sum(plotdata")
    assert altered != raw
    with pytest.raises(opju.OriginFormatError, match="expression"):
        originchart.import_page(altered, ENGINE)


def test_marginal_box_labels_are_backed_and_the_guides_lie_behind_the_data():
    from xml.etree import ElementTree as ET

    raw = (FIXTURES / "originlab/BoxHist.opju").read_bytes()
    scaffold, chart, patches, _ = originchart.import_page(raw, ENGINE)
    paint = [node.get("id") for node in ET.fromstring(scaffold)]
    guides = [s["id"] for s in chart["model"]["series"] if "percentile_guide" in s]
    data = [paint.index(sid) for sid in ("plot1", "plot1_median", "histogram")]
    assert max(paint.index(sid) for sid in guides) < min(data)
    texts = chart["model"]["texts"]
    boxed = {
        f"fig.texts_{i}" for i, t in enumerate(texts) if t["id"].startswith("plot1_percentile_")
    }
    assert len(boxed) == 4
    for prop, value in (("bbox_visible", True), ("bbox_pad", 0)):
        assert {p["gid"] for p in patches if p["prop"] == prop} == boxed
        assert {p["value"] for p in patches if p["prop"] == prop} == {value}
    for item in texts:
        anchor = item.get("data_anchor", {})
        if item["id"].startswith("plot1_percentile_"):
            assert anchor["decimal_places"] == 2


def test_named_ticks_leave_regular_grid_subdivisions_and_coincident_coordinates_intact():
    from matplotlib import ticker
    from matplotlib.figure import Figure

    from tavotto.engine import chartnamedticks, tickmodel

    def regular_axis():
        ax = Figure().subplots()
        ax.set_xlim(4000, 5200)
        ax.xaxis.set_major_locator(ticker.MultipleLocator(500))
        ax.xaxis.set_minor_locator(ticker.AutoMinorLocator(5))
        return ax

    expected = regular_axis()
    actual = regular_axis()
    named = [{"value": 100, "label": "off page"}, {"value": 4500, "label": "peak"}]
    chartnamedticks.install(actual.xaxis, named)
    assert list(actual.xaxis.get_minorticklocs()) == list(expected.xaxis.get_minorticklocs())
    assert tickmodel.tick_major_step(actual, "x") == 500
    positions = list(actual.xaxis.get_majorticklocs())
    assert positions.count(4500) == 1
    assert (
        actual.xaxis.get_major_formatter().format_ticks(positions)[positions.index(4500)] == "peak"
    )


def test_two_native_named_tick_captions_resize_independently_and_keep_the_trailing_pen_settings():
    from dataclasses import replace

    raw = (FIXTURES / "originlab/BoxHist.opju").read_bytes()
    layout = {}
    originchart.import_page(raw, ENGINE, layout=layout)
    cart = layout["cartesian"]
    edge = cart.edges["x", "near"]
    original = edge.scalars[91]
    (slot,) = edge.named_ticks
    # One confirmed literal slot. Add a second using the independent Viewer
    # control encoding, leaving the regular formatter and both pens untouched.
    second = b"\x23" + struct.pack("<d", 3200) + b"\x03Low"
    scalars = {**edge.scalars, 91: b"\x02" + original[1 : slot.end] + second + original[slot.end :]}
    extra = replace(edge, scalars=scalars)
    body = cart.body[: edge.start] + extra.replace({}, opju.encode_varint) + cart.body[edge.end :]
    span, data = replace(cart, body=body).write(raw, {}, opju.encode_varint)
    two = originwrite._assemble(raw, {span: data})
    layout = {}
    _, chart, _, omissions = originchart.import_page(two, ENGINE, layout=layout)
    assert not omissions
    named = chart["model"]["axes"][0]["named_ticks"]["x"]
    assert named == [{"value": 5019, "label": "5019"}, {"value": 3200, "label": "Low"}]
    cart = layout["cartesian"]
    span, data = cart.write(
        two, {("x", "near"): {"named_labels": {0: "峰值 μ", 1: ""}}}, opju.encode_varint
    )
    saved = originwrite._assemble(two, {span: data})
    cold = {}
    _, chart, _, omissions = originchart.import_page(saved, ENGINE, layout=cold)
    assert chart["model"]["axes"][0]["named_ticks"]["x"] == [
        {"value": 5019, "label": "峰值 μ"},
        {"value": 3200, "label": ""},
    ]
    after = cold["cartesian"].edges["x", "near"]
    assert (after.value("major"), after.value("minor"), after.suffix) == (
        edge.value("major"),
        edge.value("minor"),
        edge.suffix,
    )
    assert not omissions


@pytest.mark.parametrize(
    ("column", "row", "word", "baselines"),
    [
        ("A", 1, "A1", [735, 735, 993, 1195, 1397, 1598, 1901]),
        ("A", 5, "A1", [746, 948, 1184, 1385, 1587, 780, 1901]),
        ("B", 6, "G1", [746, 948, 1217, 1419, 1621, 1823, 2081]),
    ],
)
def test_grouped_pyramid_repeated_categories_and_disjoint_runs(column, row, word, baselines):

    source = (FIXTURES / "originlab/gpyramid.opju").read_bytes()
    _, _, records, _ = originchart.select_page(source, None)
    changed = origincategories.rewrite(source, records[f"Book1_{column}@2"], {row: word})
    _, chart, _, _ = originchart.import_page(originwrite._assemble(source, changed), ENGINE)
    model = chart["model"]
    for series in model["series"]:
        _, seats = chartmodel.series_coordinates(series, model["dataset"]["columns"])
        # Row label baselines measured in each altered project in Origin Viewer 10.4.
        # The layer occupies native y=591..4179 and spans 16 category units.
        predicted = [591 + (seat - 0.5) * 3588 / 16 + 31 for seat in seats[: len(baselines)]]
        assert predicted == pytest.approx(baselines, abs=1.9)


def test_split_violin_pending_native_statistics_follow_the_edited_sample():

    raw = (FIXTURES / "originlab/ViolinSplitConf.opju").read_bytes()
    records = opju.read_graphs(raw)[2]
    # This worksheet-only control was independently reopened in Origin Viewer.
    # It changes the KDE, but the saved percentile interval and mean stay put.
    column = "Book1_A@2"
    packets = dict([originworksheet._rewrite_column(raw, records[column], {0: 78.0})])
    pending = originwrite._assemble(raw, packets)
    layout = {}
    _, state, _, _ = originchart.import_page(pending, ENGINE, fields={}, layout=layout)
    model = state["model"]
    columns = model["dataset"]["columns"]
    parts = {
        s["quartile_box"]["part"]: s
        for s in model["series"]
        if s["y"] == column and "quartile_box" in s
    }
    before = opju._column(raw, records[column], opju.MAX_JSON_NODES)
    assert columns[column][0] == 78
    for part, expected in (
        ("mean", [mean(before)]),
        ("percentile_interval", [min(before), max(before)]),
    ):
        assert chartmodel.series_coordinates(parts[part], columns)[1] == pytest.approx(expected)
    new = {**columns, column: [76.0, *columns[column][1:]]}
    assert chartmodel.series_coordinates(parts["mean"], new)[1] == pytest.approx(
        [mean(new[column])]
    )
    assert chartmodel.series_coordinates(parts["percentile_interval"], new)[1] == [
        min(before),
        76.0,
    ]
    with pytest.raises(opju.OriginFormatError, match="differ from their original observations"):
        originworksheet.changes(pending, model["dataset"], {"columns": new}, layout)


def test_split_violin_writes_observations_back_by_month_and_group():

    raw = (FIXTURES / "originlab/ViolinSplitConf.opju").read_bytes()
    layout = {}
    _, state, _, _ = originchart.import_page(raw, ENGINE, fields={}, layout=layout)
    before = state["model"]["dataset"]
    after = {"columns": {k: v.copy() for k, v in before["columns"].items()}}
    for key, value in (("Book1_D@2", 83), ("Book1_E@2", 54)):
        after["columns"][key][3] = value
    packets = originworksheet.changes(raw, before, after, layout)
    saved = originwrite._assemble(raw, packets)
    original, copied = (opju.read_graphs(data)[2] for data in (raw, saved))
    group = original["Book1_D"]
    states = origincategories.read(raw, group, opju.MAX_JSON_NODES)[0][: group.used]
    florida, california = (
        [i for i, state in enumerate(states) if state == name][3] for name in ("FL", "CA")
    )
    for key, row, value in (
        ("Book1_B", florida, 83),
        ("Book1_C", california, 54),
        ("Book1_D@2", 3, 83),
        ("Book1_E@2", 3, 54),
    ):
        baseline = opju._column(raw, original[key], opju.MAX_JSON_NODES)
        assert baseline[row] != value
        baseline[row] = value
        assert baseline == opju._column(saved, copied[key], opju.MAX_JSON_NODES)
    _, reopened, _, _ = originchart.import_page(saved, ENGINE)
    assert reopened["model"]["dataset"] == after


def test_direct_matrix_cell_edits_update_the_owning_worksheet_and_reject_stale_inputs():

    raw = (FIXTURES / "originlab/PolarHeatmap.opju").read_bytes()

    def read(data):
        (_, _, [start], stop), _, records, _ = originchart.select_page(data, "Graph1")
        sources = []
        grid, _, _, _ = originmatrix.read_heatmap(
            data,
            start,
            stop,
            records,
            lambda r: (0, 0, 10, 20),
            plots=opju.plot_headers(data, start, stop),
            grid_sources=sources,
            refusals=[],
        )
        return grid, records, {"grid_sources": {"g": sources}}

    def dataset(values):
        return {"columns": {}, "grids": {"g": {"values": values}}}

    grid, records, layout = read(raw)
    assert (len(grid), len(grid[0])) == (7, 15)
    values = [row[:] for row in grid]
    values[0][0], values[3][6], values[-1][-1] = 5.25, 10.5, 7.0
    packets = originworksheet.changes(raw, dataset(grid), dataset(values), layout)
    copied = originwrite._assemble(raw, packets)
    again, saved, next_layout = read(copied)
    assert again == values
    for col in range(15):
        record = saved[f"Book1_{chr(ord('B') + col)}"]
        assert opju._column(copied, record, 100) == [row[col] for row in values]
    assert len(packets) == 4
    assert not originworksheet.changes(copied, dataset(values), dataset(again), next_layout)

    # A later edit starts from the saved copy, including a missing cell in both tables.
    cleared = [row[:] for row in values]
    cleared[0][0] = None
    cleared[6][7] = 9.5
    cleared_copy = originwrite._assemble(
        copied, originworksheet.changes(copied, dataset(values), dataset(cleared), next_layout)
    )
    result, final_records, _ = read(cleared_copy)
    assert result == cleared
    assert opju.is_missing(opju._column(cleared_copy, final_records["Book1_B"], 100)[0])
    assert opju._column(cleared_copy, final_records["Book1_I"], 100)[6] == 9.5

    span, payload = originworksheet._rewrite_column(raw, records["Book1_F"], {2: 6.0})
    stale = originwrite._assemble(raw, {span: payload})
    current, _, stale_layout = read(stale)
    with pytest.raises(opju.OriginFormatError, match="differs from its source worksheet"):
        originworksheet.changes(stale, dataset(current), dataset(values), stale_layout)

    for axis in ("row", "column"):
        blank = [row[:] for row in grid]
        if axis == "row":
            blank[0] = [None] * len(grid[0])
        else:
            for row in blank:
                row[0] = None
        with pytest.raises(opju.OriginFormatError, match="trim"):
            originworksheet.changes(raw, dataset(grid), dataset(blank), layout)


def test_direct_matrix_declared_output_and_recalculation_identify_its_source(monkeypatch):
    from copy import deepcopy

    from tavotto.engine import originmatrixinput, originoperation

    raw = (FIXTURES / "originlab/PolarHeatmap.opju").read_bytes()
    _, _, records, _ = originchart.select_page(raw, "Graph1")
    target = records["PolarHeatmap"]
    cells = opju._column(raw, target, opju.MAX_JSON_NODES)
    source = [cells[i : i + 15] for i in range(0, len(cells), 15)]
    edited = [row[:] for row in source]
    edited[-1][0] = 7
    op = next(root for root in originoperation.worksheets(raw) if root.findtext("xfName") == "w2m")

    def edited_cells(*ops):
        monkeypatch.setattr(originoperation, "worksheets", lambda _: iter(ops))
        return list(originmatrixinput.source_edits(raw, target, source, edited))

    snapshot = deepcopy(op)
    snapshot.find("Operation/AutoUpdate").text = snapshot.find("xfGetN/AutoUpdate").text = "0"
    assert edited_cells(snapshot) == []
    assert edited_cells(op, snapshot) == [(records["Book1_B"], 6, 7)]
    with pytest.raises(opju.OriginFormatError, match="Ambiguous"):
        edited_cells(op, op)
    other = deepcopy(op)
    other.find("xfGetN/om").text = "Unrelated>"
    assert edited_cells(other) == []
    with pytest.raises(opju.OriginFormatError, match="Multiple matrix outputs"):
        edited_cells(op, other)
    other.find("xfGetN/om").text = "<new>"
    with pytest.raises(opju.OriginFormatError, match="output range"):
        edited_cells(other)
    monkeypatch.setattr(opju, "worksheet_annotations", lambda *_: [(b"B", 0)])
    with pytest.raises(opju.OriginFormatError, match="worksheet formula"):
        edited_cells(op)


def test_polar_heatmap_binds_each_matrix_column_to_its_native_angular_tick_source():
    raw = (FIXTURES / "originlab/PolarHeatmap.opju").read_bytes()
    fields, layout = {}, {}
    _, chart, _, _ = originchart.import_page(raw, ENGINE, fields=fields, layout=layout)
    model = chart["model"]
    axis = model["axes"][0]
    series = model["series"][0]
    assert axis["kind"] == "polar"
    assert series["kind"] == "image"
    assert axis["ylim"] == [0.5, 7.5]
    values = model["dataset"]["grids"][series["grid"]]["values"]
    assert (len(values), len(values[0])) == (7, 15)
    name = axis["polar"]["sector_column"]
    assert model["dataset"]["columns"][name][::7] == ["LHPP", "HOXA10", "CDA"]
    assert layout["worksheet_views"][name][0].labels.sheet == "PolarTickLabels"
    assert series["image_spec"]["horizontal_endcap_pt"] == 0
    assert series["image_spec"]["colorbar_ticks"] == [5.2, 10.88]


def test_float_matrix_declares_first_missing_cell_without_reclassifying_other_values():

    raw = (Path(__file__).parent / "fixtures/origin/originlab/Climate.opju").read_bytes()

    def source(raw):
        return originchart._project_pages(raw)["Graph4"][2]["MBook1"]

    record = source(raw)
    packets = {}
    originwrite.replace_header_fields(raw, packets, record.storage_header, [(131, b"\x01", b"\0")])
    # Occupy the default candidate so replacement must also preserve this value.
    lowest = struct.unpack("<f", bytes.fromhex("ffff7fff"))[0]
    packets.update([originworksheet._rewrite_column(raw, record, {2: lowest})])
    control = originwrite._assemble(raw, packets)
    unmarked = source(control)
    assert unmarked.missing_float is None
    physical = opju._column(control, unmarked, opju.MAX_JSON_NODES)
    rows = [physical[begin : begin + 720] for begin in range(0, len(physical), 720)]
    assert len(rows) == 360
    before = {"columns": {}, "grids": {"grid1": {"values": rows}}}
    after = {"columns": {}, "grids": {"grid1": {"values": [[None, *rows[0][1:]], *rows[1:]]}}}
    raw2 = originwrite._assemble(
        control,
        originworksheet.changes(
            control,
            before,
            after,
            {"grid_sources": {"grid1": [(unmarked, 0, range(unmarked.used))]}},
        ),
    )
    declared = source(raw2)
    result = opju._column(raw2, declared, opju.MAX_JSON_NODES)
    assert declared.missing_float not in physical
    assert result == [declared.missing_float, *physical[1:]]


def test_limit_only_rewrite_preserves_the_entire_palette_outside_the_level_fields():

    raw = (FIXTURES / "originlab/HeatmapGroup.opju").read_bytes()
    fields = {}
    originchart.import_page(raw, ENGINE, fields=fields)
    span, table, _ = fields["series:plot1", "cmap"]

    def unpack(frame):
        size, at = opju.varint(frame, 0)
        assert size == len(frame) - at
        return opju.sparse(frame[at:], 0, table.expanded_size)

    before = unpack(raw[slice(*span)])
    tag = table.first - 426
    major, minor = struct.unpack_from("<II", before, tag + 146)
    assert major * (minor + 1) == table.count == 100
    expected = bytearray(before)
    struct.pack_into("<dd", expected, tag + 114, -2, 2)
    struct.pack_into("<d", expected, tag + 138, 4 / major)
    levels = [-2 + i * 4 / 100 for i in range(101)]
    for i, value in enumerate(levels):
        struct.pack_into("<d", expected, table.first + i * 64 + 8, value)
    written = originwrite._rewrite_palette(raw, table, {"levels": levels}, {"vmin", "vmax"})
    assert unpack(written) == expected
    for offset in [114, 122, 138, 146, 150]:
        bad = bytearray(before)
        struct.pack_into("<I" if offset >= 146 else "<d", bad, tag + offset, 51)
        with pytest.raises(opju.OriginFormatError, match="generator"):
            table.set_levels(bad, levels)
    for invalid in (
        None,
        levels[:-1],
        [False, *levels[1:]],
        [math.nan, *levels[1:]],
        [*levels[:-1], -2],
    ):
        with pytest.raises(opju.OriginFormatError, match="limits"):
            table.set_levels(before, invalid)
    with pytest.raises(opju.OriginFormatError, match="disagree"):
        table.set_levels(before, [levels[0], -1.98, *levels[2:]])
    with pytest.raises(ValueError, match="resolve"):
        chartmodel.scaled_boundaries(levels, 1, math.nextafter(1, 2))
    assert chartmodel.scaled_boundaries([1, 2, 4, 9], -2, 2) == [-2, -1.5, -0.5, 2]


def test_scale_tick_selection_changes_only_the_boundary_flags():
    raw = (FIXTURES / "originlab/HeatmapGroup.opju").read_bytes()
    fields = {}
    originchart.import_page(raw, ENGINE, fields=fields)
    span, table, _ = fields["series:plot1", "cmap"]
    _, at = opju.varint(raw, span[0])
    body = opju.sparse(raw[at : span[1]], 0, table.expanded_size)
    tag = table.first - 426
    capacity = struct.unpack_from("<I", body, tag + 12)[0]
    flags = tag + 170 + 64 * capacity
    assert struct.unpack_from("<I", body, flags)[0] == table.count + 1 == 101
    # Simulate other attributes sharing those bytes, including both endpoints.
    for i in range(101):
        body[flags + 4 + i] |= i + 1
    expected = bytearray(body)
    for i in range(101):
        expected[flags + 4 + i] = (i + 1) | (128 if i in (8, 10, 100) else 0)
    table.set_ticks(body, {8, 10, 100})
    assert body == expected
    struct.pack_into("<I", body, flags, 100)
    before = bytes(body)
    with pytest.raises(opju.OriginFormatError, match="tick selection"):
        table.set_ticks(body, {1})
    assert before == body


def test_axis_break_requires_a_counted_scale_entry():
    def record(*bits):
        mask = sum(1 << bit for bit in bits).to_bytes(max(bits) // 8 + 1, "little")
        packet = bytes([len(mask)]) + mask
        return b"\x0b\x04" + bytes([len(packet)]) + packet

    scale = record(143, 159, 160, 161, 165) + b"\0\0\xde\x02\xfe\xff\x03"
    row = record(19, 20, 21, 23) + b"\0" + b"".join(opju.encode_number(x) for x in (5, 10, 50))
    entry = opju.encode_varint(len(row)) + row
    assert originaxisstyle._scale_breaks(scale + b"\1" + entry)
    assert not originaxisstyle._scale_breaks(scale + b"\0" + entry)
    with pytest.raises(opju.OriginFormatError):
        originaxisstyle._scale_breaks(scale + b"\1" + entry[:-1])

    # Automatic endpoints do not require a manual location or tick policy.
    row = record(19, 20, 121, 122, 126, 165, 167, 176, 192)
    row += opju.encode_number(10) + opju.encode_number(50) + bytes(7)
    auto = opju.encode_varint(len(row)) + row
    simple = record(123, 143, 159, 165) + b"\x80\x01\x00"
    assert originaxisstyle._scale_breaks(simple + b"\1" + auto) == ({"low": 10, "high": 50},)
    assert not originaxisstyle._scale_breaks(simple + b"\0" + auto)
    with pytest.raises(opju.OriginFormatError):
        originaxisstyle._scale_breaks(simple + b"\2" + auto + entry[:-1])
    formula = record(121, 122, 123, 135, 136, 143, 159, 160, 161, 165)
    prefix = formula + b"\0\4x/24\1x\1\1\0\xde\x02\xfe\xff\x03"
    assert originaxisstyle._scale_breaks(prefix + b"\2" + auto + entry)
    # A formula that runs past the record hides whether there is a break.
    with pytest.raises(opju.OriginFormatError):
        originaxisstyle._scale_breaks(formula + b"\0\xfe\x7f" + auto)
    with pytest.raises(opju.OriginFormatError):
        originaxisstyle._scale_breaks(simple + b"\1\1\0" + auto)


def test_grouped_cell_and_frame_pens_follow_the_layer_factor():
    """层的缩放系数同时乘在色块描边与外框上；旧存档按原样重放。"""
    raw = (FIXTURES / "originlab/HeatmapGroup_Preview.opju").read_bytes()
    fields = {}
    fresh = originchart.import_page(raw, ENGINE, page="Graph2", fields=fields, layout={})
    old = originchart.import_page(raw, ENGINE, page="Graph2", native_cell_strokes=False)
    for (_, state, _, _), factor in ((fresh, 1.2), (old, 1)):
        model = state["model"]
        series, axis = model["series"][0], model["axes"][0]
        assert series["style"]["linewidth"] == pytest.approx(3 * factor)
        assert axis["frame_stroke"]["linewidth"] == pytest.approx(3 * factor)
        assert ("edge_segments" in series["image_spec"]["cell_groups"]) == (factor != 1)
    # 写回时按同一系数换回原生线宽
    assert fields["series:plot1", "linewidth"][1][1:] == (1.2, "points")
    for archived in (fresh, old):
        state = archived[1]
        options = originreplay.archive_options(state, state["model"])
        assert options["native_cell_strokes"] == (archived is fresh)


def test_grouped_cell_sides_end_flat_and_leave_the_outer_corner_open():
    import numpy as np
    from matplotlib.backends.backend_agg import FigureCanvasAgg
    from matplotlib.figure import Figure

    from tavotto.engine import chartcells

    def corner_and_side(flag):
        figure = Figure(figsize=(1, 1), dpi=100)
        canvas = FigureCanvasAgg(figure)
        ax = figure.add_axes([0.2, 0.2, 0.6, 0.6])
        ax.set_axis_off()
        groups = {
            "x": ["A"],
            "y": [1],
            "gap_fraction": 0,
            **({"edge_segments": True} if flag else {}),
        }
        pen = {"edgecolor": "black", "linewidth": 8, "clip_on": False}
        chartcells.draw(ax, [[1]], [0, 1, 1, 0], groups, "Greys_r", None, pen)
        canvas.draw()
        pixels = np.asarray(canvas.buffer_rgba())
        # 左上角外侧四分之一方块、左边中点外侧
        return pixels[17, 17, 0], pixels[50, 17, 0]

    assert corner_and_side(True) == (255, 0)
    assert corner_and_side(False)[1] == 0


def _grouped_cells_figure(monkeypatch, flag=True, **pen):
    import numpy as np
    from matplotlib.figure import Figure

    from tavotto.engine import chartcells, pool

    monkeypatch.syspath_prepend(str(Path(pool.__file__).resolve().parent))
    import manifest
    import overrides

    figure = Figure(figsize=(2, 2), dpi=100)
    ax = figure.add_axes([0.2, 0.2, 0.6, 0.6])
    ax.set_axis_off()
    groups = {"x": ["A", "A"], "y": [1, 2], "gap_fraction": 0}
    if flag:
        groups["edge_segments"] = True
    style = {"edgecolor": "black", "linewidth": 4, "clip_on": False, **pen}
    # 白色格面：黑色花纹与描边才看得出来
    cells = chartcells.draw(ax, np.ones((2, 2)), [0, 1, 1, 0], groups, "Greys", None, style)
    ax.set_xlim(0, 1)
    ax.set_ylim(1, 0)
    state = overrides.FigState(figure)
    manifest.instrument(state)
    (gid,) = [gid for gid, art in state.index.items() if art is cells]

    def pixels():
        buffer = io.BytesIO()
        figure.savefig(buffer, format="rgba", dpi=100)
        return np.frombuffer(buffer.getvalue(), np.uint8).reshape(200, 200, 4).astype(int)

    return figure, state, overrides, gid, cells, pixels


@pytest.mark.parametrize(
    "prop, value",
    [
        ("edgecolor", "#ff0000"),
        ("linewidth", 1.0),
        ("linestyle", "--"),
        ("alpha", 0.4),
        ("visible", False),
        ("hatch", "//"),
    ],
)
def test_grouped_cell_pen_edits_show_and_undo(monkeypatch, prop, value):
    import numpy as np

    _, state, overrides, gid, _, pixels = _grouped_cells_figure(monkeypatch)
    before = pixels()
    overrides.apply(state, [{"gid": gid, "prop": prop, "value": value}])
    assert np.any(pixels() != before)
    overrides.apply(state, [])
    assert np.array_equal(pixels(), before)


def test_grouped_cell_widths_stay_per_cell(monkeypatch):
    *_, pixels = _grouped_cells_figure(monkeypatch, linewidth=[2, 8, 2, 2])
    image = pixels()
    # 第二格在右下（y 从 1 到 0）：它的宽笔盖到框外 5 px，左下格的窄笔盖不到
    assert image[130, 164, 0] == 0
    assert image[130, 35, 0] == 255


def test_translucent_grouped_cell_pen_does_not_darken_where_sides_overlap(monkeypatch):
    *_, pixels = _grouped_cells_figure(monkeypatch, edgecolor=(0, 0, 0, 0.5))
    image = pixels()
    # 相邻两格的公共边、外框一边、拐角内两边相交处是同一种灰
    shared, side, corner = image[70, 100, 0], image[70, 40, 0], image[41, 41, 0]
    assert shared == side == corner


def test_grouped_cell_fills_and_sides_share_one_svg_group(monkeypatch):
    from xml.etree import ElementTree

    figure, *_, cells, _ = _grouped_cells_figure(monkeypatch)
    cells.set_gid("cells-under-test")
    buffer = io.BytesIO()
    figure.savefig(buffer, format="svg")
    root = ElementTree.fromstring(buffer.getvalue())
    ids = [node.get("id") for node in root.iter() if node.get("id")]
    assert ids.count("cells-under-test") == 1
    (group,) = [n for n in root.iter() if n.get("id") == "cells-under-test"]
    paths = [n for n in group.iter() if n.tag.endswith(("path", "use"))]
    stroked = [n for n in paths if "stroke:" in (n.get("style") or "")]
    assert stroked and any("fill: none" in n.get("style") for n in stroked)


@pytest.mark.parametrize("value", [0.5, 1.0, 2.0, 2.4, 5.0])
def test_grouped_cell_and_frame_widths_survive_a_save_and_reopen(value):
    """层缩放 1.2 下改分隔线与外框线宽，存回原生再打开，界面上仍是那个值。"""
    from tavotto.engine import originwrite

    raw = (FIXTURES / "originlab/HeatmapGroup_Preview.opju").read_bytes()
    fields = {}
    _, _, base, _ = originchart.import_page(raw, ENGINE, page="Graph2", fields=fields, layout={})
    pens = [
        ("series:plot1", "linewidth"),
        ("axes_0.patches_0", "linewidth"),
        ("axes_0", "spine_top_linewidth"),
        ("axes_0", "spine_bottom_linewidth"),
    ]
    patches = [p for p in base if (p["gid"], p["prop"]) not in pens] + [
        {"gid": gid, "prop": prop, "value": value} for gid, prop in pens
    ]
    saved = originwrite.prepare(raw, fields, {}, base, patches)
    _, state, reopened, _ = originchart.import_page(saved, ENGINE, page="Graph2", layout={})
    # 格子与外框的线宽随模型带回，横向两条边线随补丁带回
    spines = {p["prop"]: p["value"] for p in reopened if p["gid"] == "axes_0"}
    widths = [
        state["model"]["series"][0]["style"]["linewidth"],
        state["model"]["axes"][0]["frame_stroke"]["linewidth"],
        spines["spine_top_linewidth"],
        spines["spine_bottom_linewidth"],
    ]
    # 原生记录的步长是 1/500 pt，乘层缩放后与输入最多差 0.0012 pt
    assert widths == pytest.approx([value] * 4, abs=0.0013)


def test_grouped_solid_scatter_is_sized_by_shape_without_an_extra_outline():
    source = (FIXTURES / "origin104/default-groups.opju").read_bytes()
    _, chart, _, _ = originchart.import_page(source, ENGINE, page="GS")
    series = chart["model"]["series"]
    assert [sr["kind"] for sr in series] == ["scatter"] * 3
    # 组员的形状跟随组长，墨迹尺寸与描边仍逐条记录
    assert "marker" in series[1]["style_sources"]
    for sr in series:
        assert sr["style"]["markeredgewidth"] == 0
        assert next(m for m in sr["marker_geometry"] if m["shape"] == "s")["width"] == 1.02


def test_solid_column_top_symbols_are_sized_by_shape_whatever_supplies_their_ink():
    source = (FIXTURES / "originlab/2Ys_StackColLine.opju").read_bytes()
    _, chart, _, _ = originchart.import_page(source, ENGINE)
    tops = [sr for sr in chart["model"]["series"] if "bar_anchor" in sr and sr["kind"] == "line"]
    assert [sr["style"]["marker"] for sr in tops] == ["s", "o", "^"]
    for sr in tops:
        widths = {m["shape"]: m["width"] for m in sr["bar_anchor"]["markers"]}
        assert [widths[shape] for shape in "so^"] == [1.02, 1.16, 1.36]
        assert "stem_profiles" not in sr["bar_anchor"]


def test_i_shape_spine_uses_its_own_pen_and_is_absent_when_that_width_is_zero():
    """Origin 2027's own export of this page has no vertical stroke on any group."""
    _, chart, _, _ = originchart.import_page(
        (FIXTURES / "originlab/IShape.opju").read_bytes(), ENGINE
    )
    series = {sr["id"]: sr for sr in chart["model"]["series"]}
    assert series["plot1_stem"]["style"]["linewidth"] == 0
    assert series["plot1_caps"]["style"]["linewidth"] == 2
    for i in range(2, 6):
        assert series[f"plot{i}_stem"]["style_sources"]["linewidth"] == "plot1_stem"


def test_heatmap_cell_values_use_the_plot_label_size():
    """Origin's export of this page sets the cell values and tick labels at one size."""
    _, chart, edits, _ = originchart.import_page(
        (FIXTURES / "originlab/triHeatmap.opju").read_bytes(), ENGINE
    )
    image = next(sr for sr in chart["model"]["series"] if sr["kind"] == "image")
    size = image["image_spec"]["cell_groups"]["value_label_size"]
    ticks = next(p for p in edits if (p["gid"], p["prop"]) == ("axes_0.xticks", "fontsize"))
    assert size == pytest.approx(ticks["value"], abs=0.1)
    assert size == pytest.approx(15.36, abs=0.1)


def test_split_height_faces_overlap_so_the_underlay_cannot_show_through(monkeypatch):
    from tavotto.engine import chartprofile, chartvolumes, svgchart

    _, chart, patches, _ = originchart.import_page(
        (FIXTURES / "originlab/3Dgradbars.opju").read_bytes(), ENGINE, page="Graph3"
    )
    draw = chartvolumes.VolumeBar._svg_height_face
    calls = []

    def spy(bar, renderer, gc, ring, shade, palette, alpha, depth=0, cover=None):
        calls.append((depth, ring.copy(), cover))
        return draw(bar, renderer, gc, ring, shade, palette, alpha, depth, cover)

    monkeypatch.setattr(chartvolumes.VolumeBar, "_svg_height_face", spy)
    svgchart.scaffold_fragment(
        chart["model"],
        {"w_pt": 772, "h_pt": 591, "view_box": [0, 0, 772, 591]},
        patches=patches,
        render_profile=chartprofile.NATIVE_PROFILE,
    )
    # 透视下一面要分成几片画：下面那片铺到整面顶部，最上面那片按自己的边界
    lower = [(ring, cover) for depth, ring, cover in calls if depth and cover is not None]
    assert lower
    assert all((cover[:, 2] >= ring[:, 2].max() - 1e-9).all() for ring, cover in lower)
    assert any((cover[:, 2] > ring[:, 2].max() + 1e-9).all() for ring, cover in lower)


def test_three_dimensional_box_edges_use_black_page_ink():
    from tavotto.engine import chartprofile, svgchart

    _, chart, patches, _ = originchart.import_page(
        (FIXTURES / "originlab/3Dgradbars.opju").read_bytes(), ENGINE, page="Graph3"
    )
    fragment = svgchart.scaffold_fragment(
        chart["model"],
        {"w_pt": 772, "h_pt": 591, "view_box": [0, 0, 772, 591]},
        patches=patches,
        render_profile=chartprofile.NATIVE_PROFILE,
    )["fragment"]
    from xml.etree import ElementTree

    groups = [
        g for g in ElementTree.fromstring(fragment).iter() if (g.get("id") or "").endswith("-box")
    ]
    styles = [e.get("style", "") for g in groups for e in g.iter() if e.get("d")]
    assert styles and all("stroke: #000000" in s for s in styles)


def test_profile_page_draws_the_column_means_of_its_hidden_boxes_under_the_data():
    raw = (FIXTURES / "originlab/Schoeller.opju").read_bytes()
    _, chart, _, omissions = originchart.import_page(raw, ENGINE, page="Graph3")
    # 画出来了就不再提示“未画出”
    assert "drawing_overlay" not in omissions
    model = chart["model"]
    means = next(sr for sr in model["series"] if sr["id"] == "profile_means")
    columns = means["sample_means"]["columns"]
    assert len(columns) == 7
    data = model["dataset"]["columns"]
    assert [mean(data[k]) for k in columns][1] == pytest.approx(1.5178, abs=1e-4)
    assert means["style"]["marker"] == "s" and means["style"]["linestyle"] == "none"
    assert originreplay.annotation_options(model)["native_profile_means"]
    # 旧面板按归档画法重读时仍不画，提示照旧
    _, older, _, omissions = originchart.import_page(
        raw, ENGINE, page="Graph3", native_profile_means=False
    )
    assert omissions.count("drawing_overlay") == 1
    assert not originreplay.annotation_options(older["model"])["native_profile_means"]


def test_square_key_legend_padding_stops_an_eighth_em_past_the_label():
    source = (FIXTURES / "originlab/arrow.opju").read_bytes()
    _, chart, edits, _ = originchart.import_page(source, ENGINE)
    (legend,) = chart["binding"]["legend"]
    pad = next(p["value"] for p in edits if (p["gid"], p["prop"]) == ("axes_0.legend", "borderpad"))
    # 左、上共 0.34 em，右、下只有 0.125 em，框才不会盖住框下最近的数据点
    assert pad == 0.125
    assert legend["row_padding"]["clear"] == [0.215, 0.215, 0, 0]


def test_data_drawn_on_top_of_axes_follows_the_layer_switch():
    from matplotlib.backends.backend_agg import FigureCanvasAgg
    from matplotlib.figure import Figure

    from tavotto.engine import originreplay, svgchart

    raw = (FIXTURES / "originlab/xrdpdf.opju").read_bytes()
    _, chart, _, _ = originchart.import_page(raw, ENGINE)
    assert all(ax["data_on_top"] is True for ax in chart["model"]["axes"])
    assert originreplay.annotation_options(chart["model"])["native_data_on_top"]
    # 开关关着的页面不带字段
    raw = (FIXTURES / "originlab/arrow.opju").read_bytes()
    _, other, _, _ = originchart.import_page(raw, ENGINE)
    assert not any("data_on_top" in ax for ax in other["model"]["axes"])

    ax = FigureCanvasAgg(Figure()).figure.add_axes((0, 0, 1, 1))
    ax.set(xlim=(0, 1), ylim=(0, 1))
    (edge,) = ax.plot([0.5], [0.0], "o", linestyle="None")
    scatter = ax.scatter([0.0], [0.5])
    # 画在框外的图例符号本来就不裁剪
    key = ax.scatter([1.2], [0.5], clip_on=False)
    svgchart._draw_data_on_top(ax)
    ax.figure.canvas.draw()
    assert not edge.get_clip_on() and not scatter.get_clip_on() and not key.get_clip_on()
    assert all(spine.get_zorder() < edge.get_zorder() for spine in ax.spines.values())
    # 坐标范围改小后，框外的点仍要裁掉
    ax.set_ylim(0.2, 1)
    ax.figure.canvas.draw()
    assert edge.get_clip_on()


def test_origin_gridlines_paint_under_the_bars_and_older_panels_keep_their_drawing():
    from xml.etree import ElementTree

    from tavotto.engine import chartprofile, svgchart

    raw = (FIXTURES / "originlab/PosNegBar.opju").read_bytes()
    _, chart, _, _ = originchart.import_page(raw, ENGINE, page="Graph1")
    frame = {"w_pt": 600, "h_pt": 328, "view_box": [0, 0, 600, 328]}

    def drawn(**options):
        return svgchart.scaffold_fragment(
            chart["model"], frame, render_profile=chartprofile.NATIVE_PROFILE, **options
        )

    def grid_and_bar(result):
        root = ElementTree.fromstring(result["fragment"])
        styles = [(p.get("style") or "").lower() for p in root.iter() if p.tag.endswith("path")]
        return (
            next(i for i, style in enumerate(styles) if "stroke: #c0c0c0" in style),
            next(i for i, style in enumerate(styles) if "fill: #cb181d" in style),
        )

    current = drawn()
    grid, bar = grid_and_bar(current)
    assert grid < bar
    assert ["grid_below"] in current["archive_looks"]
    grid, bar = grid_and_bar(drawn(former_looks=["grid_below"]))
    assert grid > bar
