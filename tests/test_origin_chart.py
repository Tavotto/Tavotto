"""Compare actual OriginPro projects with the public source data and the visible graph."""

from __future__ import annotations

import csv
import math
import struct
from pathlib import Path
from statistics import linear_regression, mean, stdev

import pytest

from tavotto.engine import (
    chartbars,
    chartmodel,
    chartstacks,
    opju,
    originaxisstyle,
    originchart,
    origincolumns,
    origingroupstyle,
    originpack,
    originpolygon,
    originstrings,
    origintext,
)

FIXTURES = Path(__file__).parent / "fixtures" / "origin"
ENGINE = {"tavotto": "test", "matplotlib": "test", "numpy": "test"}


@pytest.mark.parametrize("path", sorted(FIXTURES.rglob("*.opju")), ids=lambda path: path.name)
def test_imported_pages_bind_existing_scene_nodes_and_replay(path):
    """Check every named page against the emitted SVG, including legend regions."""
    import hashlib
    import xml.etree.ElementTree as ET

    from tavotto import svgscene

    raw = path.read_bytes()
    pages = originchart._project_pages(raw)
    assert pages
    for name, selected in pages.items():
        if (path.name, name) in {
            ("Climate.opju", "Graph4"),
            ("TerDensity.opju", "Graph1"),
            ("pColormapLine.opju", "Graph1"),
            ("PolarHeatmap.opju", "Graph1"),
            ("Speedometer.opju", "Graph1"),
        }:
            # These pages are outside the supported chart types. Their projects stay for
            # the image-window, matrix-cell, project-parser and unsupported-page-preview tests.
            with pytest.raises(opju.OriginFormatError):
                originchart.import_page(raw, ENGINE, page=name, fields={}, layout={})
            continue
        imported = originchart.import_page(raw, ENGINE, page=name, fields={}, layout={})
        source, state, _, _ = imported
        nodes = svgscene.build_node_index(ET.fromstring(source))
        chartmodel.verify_scene(state["binding"], hashlib.sha256(source).hexdigest(), set(nodes))
        chartmodel.validate_model(state["model"])


@pytest.mark.parametrize("name", ["Gantt", "arrow"])
def test_exchanged_axes_keep_both_bound_pens_without_a_layer_frame(name):
    raw = (FIXTURES / "originlab" / f"{name}.opju").read_bytes()
    _, current, _, _ = originchart.import_page(raw, ENGINE)
    archived = originchart.import_page(raw, ENGINE, native_frame=False)
    _, state, _, _ = archived
    expected = current["model"]["axes"][0].copy()
    del expected["frame_stroke"]
    assert state["model"]["axes"] == [expected]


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


def test_native_layer_bounds_preserve_large_positive_and_negative_coordinates():
    layer = bytearray(353)
    struct.pack_into("<4H", layer, 113, 65535, 65535, 16, 128)
    assert opju.layer_bounds(layer[:345]) == (65535, 65535, 16, 128)
    struct.pack_into("<4h", layer, 345, -1, -2, 1, 0)
    assert opju.layer_bounds(layer) == (-1, -65537, 65552, 128)
    with pytest.raises(opju.OriginFormatError, match="Incomplete native layer coordinates"):
        opju.layer_bounds(layer[:350])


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


def test_lz4_object_bounds_overlapping_matches_and_invalid_offsets():
    def frame(payload):
        return bytes([129, 13, len(payload)]) + payload

    encoded = frame(b"\x13a\x01\0\x50vwxyz")
    assert opju.lz4_object(encoded, 0, len(encoded), limit=13) == b"aaaaaaaavwxyz"
    for bad in (frame(b"\x13a\0\0\x50vwxyz"), frame(b"\xf0\xff"), encoded[:-1]):
        with pytest.raises(opju.OriginFormatError):
            opju.lz4_object(bad, 0, len(bad), limit=13)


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


@pytest.mark.parametrize(
    ("name", "page", "columns"),
    [
        ("StackedColMultiP", "Graph1", [{"x": "Book1_A@2", "y": "Book1_B@2"}]),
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
    assert originmarks.read(side(0x60, 1, 80), active) is None
    assert originmarks.read(side(0x90, 1, 50), active) is None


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
