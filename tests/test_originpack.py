"""Origin edits share the original byte offsets until an entire batch is accepted."""

import struct
from dataclasses import replace
from pathlib import Path

import pytest

from tavotto.engine import (
    opju,
    origincolumns,
    originpack,
    originstrings,
    originworksheet,
    originwrite,
)
from tavotto.engine.opju import OriginFormatError


def test_fixed_record_keeps_the_longest_feasible_run_and_literal_order():
    # 67 zeros fit as two runs (64 + 3). With one extra byte we can use
    # the maximum run of 66 followed by one literal zero instead.
    assert originpack.pack_exact(bytes(67), 2) == b"\xbd\x80"
    assert originpack.pack_exact(bytes(67), 3) == b"\xbf\x01\0"
    assert originpack.pack_exact(b"gggg", 4) == b"\xc0g\x01g"
    row = bytes(range(128))
    assert originpack.pack_exact(row, 130) == b"\x7f" + row[:127] + b"\x01\x7f"
    assert originpack.pack_exact(row, 129) is None
    assert originpack.pack_exact(bytes(3), 2) is None
    assert originpack.pack_exact(bytes(1025), 16) is None


def test_truncated_run_does_not_leave_an_earlier_literal_half_updated():
    original = b"\x02AB\x02Z"
    packet = bytearray(original)
    with pytest.raises(OriginFormatError, match="Truncated"):
        originpack.replace_sparse(packet, 1, b"cd")
    assert packet == original


def test_failed_header_check_keeps_the_previously_queued_edit_for_retry():
    raw = b"\x80\x03\x02AB"
    frame = (0, len(raw))
    packets = {(2, len(raw)): b"\x02CD"}
    with pytest.raises(OriginFormatError, match="differs"):
        originpack.replace_header_fields(raw, packets, frame, [(0, b"C", b"X"), (1, b"Z", b"Y")])
    assert packets == {(2, len(raw)): b"\x02CD"}
    originpack.replace_header_fields(raw, packets, frame, [(0, b"C", b"X"), (1, b"D", b"Y")])
    assert packets == {frame: b"\x80\x03\x02XY"}


@pytest.mark.parametrize(
    "edits", [{(0, 2): b"cd", (1, 3): b"ef"}, {(2, 5): b"def"}, {(-1, 1): b"ab"}]
)
def test_same_length_edits_must_still_be_disjoint_and_inside_the_source(edits):
    with pytest.raises(OriginFormatError):
        originpack.assemble(b"abc", edits)


def test_complete_packet_keeps_the_last_run_and_returns_a_private_edit_buffer():
    packet = bytearray(b"\x02AB\x80\xc1x")
    body = opju.sparse_packet(memoryview(packet), 9)
    assert body == b"AB\0\0\0xxxx"
    body[:2] = b"CD"
    assert packet == b"\x02AB\x80\xc1x"
    assert opju.sparse(packet, 0, 6) == b"AB\0\0\0x"
    assert opju.sparse_packet(packet, 8) is None


@pytest.mark.parametrize("packet", [b"", b"\x01a\0", b"\x01a\0\x01b"])
def test_complete_packet_refuses_an_empty_or_terminated_prefix(packet):
    assert opju.sparse_packet(packet, 64) is None
    with pytest.raises(OriginFormatError, match="bad frame"):
        opju.sparse_packet(packet, 64, invalid="bad frame")


@pytest.mark.parametrize("tail", [b"\x02a", b"\xc0"])
def test_complete_packet_distinguishes_oversized_and_truncated_runs(tail):
    packet = b"\x81" + tail
    with pytest.raises(OriginFormatError, match="Truncated"):
        opju.sparse_packet(packet, 4)
    with pytest.raises(OriginFormatError, match="too large"):
        opju.sparse_packet(packet, 3, oversized="too large")


@pytest.mark.parametrize("initial", [bytes, bytearray])
def test_retry_after_rejected_label_size_reuses_only_the_worksheet_edit(initial):
    raw = b"\x07ABCDEFG"
    span = (0, len(raw))
    pending = {span: initial(b"\x07abcdefg")}
    fields = {
        ("label", "visible"): (span, 1, "label_visible"),
        ("label", "size"): (span, 3, "label_size"),
    }
    show = dict(gid="label", prop="visible", value=True)
    size = dict(gid="label", prop="size", value=-1)

    def save(*edits):
        return originwrite.prepare(raw, fields, {}, [], edits, worksheet_changes=pending)

    with pytest.raises(OriginFormatError, match="label_size"):
        save(show, size)
    assert pending[span] == b"\x07abcdefg"
    size["value"] = 20
    assert save(size) == b"\x07abc\x14\x00fg"
    assert save(show, size) == b"\x07arc\x14\x00fg"
    assert pending[span] == b"\x07abcdefg"


def test_long_overlapping_match_resumes_at_the_right_byte_after_a_chunk():
    # LZ4 repeats a three-byte pattern, then appends the final literal sequence.
    count = 200_003
    repeats, extra = divmod(count - 19, 255)
    block = b"\x3fabc\x03\0" + b"\xff" * repeats + bytes([extra]) + b"\x50final"
    expected = b"abc" + (b"abc" * (count // 3 + 1))[:count] + b"final"
    size = len(expected)
    assert opju.lz4_block(block, 0, len(block), size, limit=size) == expected
    # The count can straddle a literal and its first match. It can only
    # reject a different object, never exempt a candidate from validation.
    assert opju.lz4_block(block, 0, len(block), size, limit=size, prefix=b"abca") == expected
    assert opju.lz4_block(block, 0, len(block), size, limit=size, prefix=b"abcd") is None
    assert opju.lz4_block(block, 0, len(block), size, limit=size, prefix=b"b") is None
    with pytest.raises(OriginFormatError, match="Invalid compressed object match"):
        opju.lz4_block(block, 0, len(block), size - 6, limit=size, prefix=b"abc")
    with pytest.raises(OriginFormatError, match="Invalid compressed object match"):
        opju.lz4_block(block, 0, len(block), size - 6, limit=size)


@pytest.mark.parametrize("size", [1, 14, 15, 127, 128, 269, 270, 65_535])
def test_lz4_object_and_property_keep_their_distinct_envelopes(size):
    body = bytearray(i % 256 for i in range(size))
    frame = opju.encode_lz4_object(body)
    assert opju.lz4_object(frame, 0, len(frame), limit=size) == body
    prop = opju.encode_lz4_property(body)
    packed, start = opju.varint(prop, 0)
    assert packed == len(prop) - start - 1
    assert prop[start : start + 5] == b"\0" + size.to_bytes(4, "little")
    assert opju.lz4_block(prop, start + 5, len(prop), size, limit=size) == body


def test_checksum_uses_little_endian_words_and_zero_pads_only_the_tail():
    # A,B wrap after 0xffffffff + 2. The second accumulator is then zero.
    body = bytes.fromhex("ffffffff 02000000 11223344")
    for n, tail in enumerate((0, 0x11, 0x2211, 0x332211, 0x44332211)):
        assert opju.worksheet_checksum(memoryview(body)[: 8 + n]) == (
            1 + tail,
            1 + tail if n else 0,
        )


def test_odd_predictor_run_consumes_and_bounds_its_padding_residual():
    body = b"\x17" + struct.pack("<d", -3.25) + b"\x7fnext"
    assert opju._fpc(body, 0, 1) == ([-3.25], 10)
    with pytest.raises(OriginFormatError, match="residual"):
        opju._fpc(body[:9], 0, 1)


def test_column_properties_end_at_the_next_complete_worksheet_header():
    def packet(data):
        return b"\x80" + opju.encode_varint(len(data)) + data + b"\n"

    # A sheet or column prefix can span several literal and repeat tokens.
    sheet = packet(b"\x01\0\x02\0^\xa1")
    first = packet(b"\x01\x10\x80\xa0")
    second = packet(b"\x02\x10\x01\xa2")
    properties = packet(b"\xa4") + packet(b"\x01\x10\xa2")  # unrelated, then only 38 bytes
    raw = b"\n" + sheet + first + properties + second
    headers = list(opju.worksheet_headers(raw, 1, len(raw), columns=True))
    assert [(h[0], h[1]) for h, *_ in headers] == [(0, 0), (16, 0), (16, 1)]
    assert [raw[end + 1 : stop] for _, _, end, stop in headers] == [b"", properties, b""]
    ((_, _, end, stop),) = opju.worksheet_headers(raw, 1, len(raw), columns=False)
    assert raw[end + 1 : stop] == first + properties + second


@pytest.mark.parametrize("prefix", [0, 128])
def test_delta_prediction_wraps_after_a_falling_value(prefix):
    # Each zero pair keeps both predictor hashes at zero. The next pair
    # emits 1.0, 0.0. Reusing that negative bit delta wraps to -4.0.
    data = bytes(prefix) + b"\x07" + struct.pack("<d", 1.0) + b"\x18\0"
    count = 2 * prefix + 3
    assert opju._fpc(data, 0, count) == ([0.0] * (2 * prefix) + [1.0, 0.0, -4.0], len(data))


def test_short_plot_headers_are_specific_to_the_older_record_layout():
    def header(version, size):
        packet = b"\x01\x01\x80\x03\x02\0\x20" + originpack.literal_runs(bytes(size - 7))
        raw = b"CPYUA " + version + b" 62\n\x80" + opju.encode_varint(len(packet)) + packet
        ((record, _, _),) = opju.plot_headers(raw, 0, len(raw))
        return record

    assert len(header(b"4,3268", 515)) == 515
    assert len(header(b"4.3330", 515)) == 515
    assert len(header(b"4.3491", 519)) == 519
    for version, size in ((b"4.3491", 515), (b"4.3330", 514), (b"4.3330", 516)):
        with pytest.raises(OriginFormatError):
            header(version, size)


def _early_column(name, marker, properties, cells=b"\0\0d", count=1):
    header = bytearray(147)
    header[22:24] = b"!Q"
    header[25] = header[33] = count
    header[61] = 10
    header[88:94] = name
    packed = originpack.literal_runs(header)
    return (
        b"\x80"
        + opju.encode_varint(len(packed))
        + packed
        + bytes([0, marker])
        + opju.encode_varint(count)
        + cells
        + b"\xce\xfa"
        + properties
        + bytes(3)
    )


def _early_project(*columns):
    # The 115-byte header ends before the file size stored in newer versions.
    lead = b"CPYUA 4,3268 193\n\x01A\n"
    prefix = lead + b"PrvwOPJU" + bytes(8) + b"s\0\0\0\n" + bytes(115) + b"\n" + bytes(4) + b"\n"
    raw = bytearray(prefix + b"".join(columns) + bytes(5))
    struct.pack_into("<Q", raw, len(lead) + 8, len(raw))
    raw += bytes(16) + b"\x01Z\n"
    return raw, slice(len(lead) + 16, len(prefix))


@pytest.mark.parametrize("prop", [b"\x02\x01\0\n", b"\x01\0\n"])
@pytest.mark.parametrize("marker", [4, 5])
def test_early_worksheet_edit_preserves_property_frame_and_short_project_header(prop, marker):
    raw, header = _early_project(
        _early_column(b"Book_A", marker, prop), _early_column(b"Book_B", marker, b"\0")
    )

    def read(buf):
        _, end, previews = opju.preview_directory(buf)
        assert end == len(buf) - 19 and previews == []
        records = opju._worksheet_records(buf, end)
        assert list(records) == ["Book_A", "Book_B"]
        assert opju._column(buf, records["Book_B"], 1) == [0]
        return records["Book_A"]

    rec = read(raw)
    assert opju._column(raw, rec, 1) == [0]
    span, value = originworksheet._rewrite_column(raw, rec, {0: 3.25})
    edited = originpack.assemble(raw, {span: value})
    assert len(edited) > len(raw) and edited[header] == raw[header]
    assert edited[read(edited).end - len(prop) - 3 :] == raw[rec.end - len(prop) - 3 :]
    assert opju._column(edited, read(edited), 1) == [3.25]
    # Unframed property lengths must not consume a sibling's bytes.
    raw[rec.end - len(prop) - 3] += 1
    with pytest.raises(OriginFormatError):
        opju._column(raw, rec, 1)
    for invalid in (
        edited[:-1],
        edited.replace(b"4,3268", b"4.3491"),
        edited.replace(b"s\0\0\0\n", b"{\0\0\0\n"),
    ):
        with pytest.raises(OriginFormatError):
            opju.preview_directory(invalid)


def _mixed_xy(cells, *, stop=0, framed=False, words=b"unit\0", plot_type=200):
    obj = (
        bytes.fromhex("77111111 02000100 04000000")
        + struct.pack("<III", 0, len(words), 1)
        + words
        + bytes(4)
    )
    packet = b"\x01\x23_MSER_STRINGS_PSET\x05\x01" + opju.encode_lz4_property(obj) + b"\0"
    prop = opju.encode_varint(len(packet)) + packet + b"\n"
    raw, _ = _early_project(
        _early_column(b"Book_A", 4, prop, cells, 3),
        _early_column(b"Book_B", 5, b"\0", b"\0\0d" * 3, 3),
    )
    plot = bytearray(519)
    plot[76], plot[35], plot[4] = plot_type, 1, 2
    struct.pack_into("<I", plot, 11, stop)
    recs = opju._worksheet_records(raw, len(raw) - 19)
    if framed:
        # A newer column declares exactly the cell payload before its properties.
        rec = recs["Book_A"]
        end = rec.end - len(prop) - 3
        checksum = opju.worksheet_checksum(raw[rec.start : end])
        recs["Book_A"] = replace(rec, end=end, checksum=checksum)
    curves, _ = origincolumns.read_curves(raw, [(plot, 0, 0)], {1: "Book_A", 2: "Book_B"}, recs)
    return raw, recs["Book_A"], curves[0][3:]


@pytest.mark.parametrize("plot_type", [200, 231])  # X in a line, centre Y in a Y error bar
@pytest.mark.parametrize("framed", [False, True])
def test_mixed_worksheet_keeps_instrument_header_and_physical_row(framed, plot_type):
    raw, rec, (first, last) = _mixed_xy(
        b"\x01\0\x01" + b"\0\0d" * 2, framed=framed, plot_type=plot_type
    )
    assert (first, last) == (1, 0)
    layout = {"worksheet_views": {"X": (rec, range(first, 3))}, "nullable_columns": {rec}}
    edits = originworksheet.plan(
        raw, {"columns": {"X": [0, 0]}}, {"columns": {"X": [3.25, 0]}}, layout
    )
    if framed:
        [(span, packet)] = edits.packets.items()
        assert span == (rec.start - 17, rec.end)
        payload = packet[17:]
        assert packet[:16] == struct.pack("<QII", len(payload), *opju.worksheet_checksum(payload))
        assert payload == b"\x04\x03\x01\0\x01\0\0" + opju.encode_number(3.25) + b"\0\0d\xce\xfa"
        return
    edited = originpack.assemble(raw, edits.packets)
    records = opju._worksheet_records(edited, len(edited) - 19)
    after = records["Book_A"]
    pool = originstrings.read(edited, after, limit=3)
    assert opju._column(edited, after, 3, strings=pool.strings) == ["unit", 3.25, 0]
    assert edited[after.end :] == raw[rec.end :]
    # The string pool starts inside the record, before the next column.
    _, refs, changes = originstrings.intern(edited, after, {0: "unit-renamed"}, pool=pool)
    expanded = originpack.assemble(edited, changes)
    updated = opju._worksheet_records(expanded, len(expanded) - 19)["Book_A"]
    assert originstrings.read(expanded, updated, limit=3).strings[refs[0]] == "unit-renamed"
    assert expanded[updated.end :] == raw[rec.end :]


@pytest.mark.parametrize("cells", [b"\0\0d\x01\0\x01\0\0d", b"\x01\0\x02" + b"\0\0d" * 2])
@pytest.mark.parametrize("plot_type", [200, 231])
@pytest.mark.parametrize("framed", [False, True])
def test_mixed_worksheet_rejects_interior_text_or_dangling_reference(cells, framed, plot_type):
    with pytest.raises(OriginFormatError):
        _mixed_xy(cells, framed=framed, plot_type=plot_type)


@pytest.mark.parametrize("stop", [0, 2, 3])
def test_instrument_footer_does_not_extend_a_plotted_range(stop):
    _, _, span = _mixed_xy(b"\0\0d" * 2 + b"\x01\0\x01", stop=stop)
    assert span == (0, 2)


def test_mixed_worksheet_keeps_the_point_between_header_and_footer():
    _, _, span = _mixed_xy(b"\x01\0\x01\0\0d\x01\0\x01", framed=True)
    assert span == (1, 2)


@pytest.mark.parametrize("words", [b"=A2+1\0", b" -4.1e-3\0"])
def test_possible_data_within_the_plotted_range_is_not_a_footer(words):
    cells = b"\0\0d" * 2 + b"\x01\0\x01"
    with pytest.raises(OriginFormatError):
        _mixed_xy(cells, words=words)
    assert _mixed_xy(cells, words=words, stop=2)[2] == (0, 2)


def test_a_header_byte_pair_that_looks_like_a_frame_does_not_reject_the_record():
    path = Path(__file__).parent / "fixtures/origin/originlab/ScaSmoLines.opju"
    raw = bytearray(path.read_bytes())
    records = opju._worksheet_records(raw, len(raw))
    start, trailer = next(iter(records.values())).storage_header
    # 保存后的文件里，文件头的长度字段低字节可以恰好是帧记号 0x80。
    fake = start - 15
    raw[fake - 1 : fake + 2] = bytes((0, 0x80, trailer - fake - 2))
    assert list(opju._worksheet_records(raw, len(raw))) == list(records)
    # 真记录头本身坏了仍然拒绝。
    raw[start + 2 : trailer] = bytes(trailer - start - 2)
    with pytest.raises(OriginFormatError):
        opju._worksheet_records(raw, len(raw))
