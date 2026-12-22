"""Compare actual OriginPro projects with the public source data and the visible graph."""

from __future__ import annotations

import struct
from pathlib import Path

import pytest

from tavotto.engine import (
    chartmodel,
    opju,
)

FIXTURES = Path(__file__).parent / "fixtures" / "origin"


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


def test_native_layer_bounds_preserve_large_positive_and_negative_coordinates():
    layer = bytearray(353)
    struct.pack_into("<4H", layer, 113, 65535, 65535, 16, 128)
    assert opju.layer_bounds(layer[:345]) == (65535, 65535, 16, 128)
    struct.pack_into("<4h", layer, 345, -1, -2, 1, 0)
    assert opju.layer_bounds(layer) == (-1, -65537, 65552, 128)
    with pytest.raises(opju.OriginFormatError, match="Incomplete native layer coordinates"):
        opju.layer_bounds(layer[:350])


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


def test_lz4_object_bounds_overlapping_matches_and_invalid_offsets():
    def frame(payload):
        return bytes([129, 13, len(payload)]) + payload

    encoded = frame(b"\x13a\x01\0\x50vwxyz")
    assert opju.lz4_object(encoded, 0, len(encoded), limit=13) == b"aaaaaaaavwxyz"
    for bad in (frame(b"\x13a\0\0\x50vwxyz"), frame(b"\xf0\xff"), encoded[:-1]):
        with pytest.raises(opju.OriginFormatError):
            opju.lz4_object(bad, 0, len(bad), limit=13)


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
