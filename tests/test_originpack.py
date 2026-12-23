"""Origin edits share the original byte offsets until an entire batch is accepted."""

import struct

import pytest

from tavotto.engine import (
    opju,
    originpack,
)
from tavotto.engine.opju import OriginFormatError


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
