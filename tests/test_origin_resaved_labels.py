"""Origin 2027 rewrites the end-label settings of a DataPlot when it re-saves a project."""

import struct
from pathlib import Path

import pytest

from tavotto.engine import opju, originchart, originplotlabel

SAMPLE = Path(__file__).parent / "fixtures/origin/originlab/3DXRD.opju"
ENGINE = {"tavotto": "test", "matplotlib": "test", "numpy": "test"}


def _packet(monkeypatch):
    seen = []
    real = originplotlabel.parse_end_expression

    def spy(packet):
        seen.append(packet)
        return real(packet)

    monkeypatch.setattr(originplotlabel, "parse_end_expression", spy)
    originchart.import_page(SAMPLE.read_bytes(), ENGINE, page="Graph1")
    monkeypatch.setattr(originplotlabel, "parse_end_expression", real)
    return seen[0]


def _resaved(packet, ratio=0.025):
    """The same record in the layout 10.4 writes: version 0x7C and two more ratios."""
    span, body = packet
    child, lengths = opju.settings_child(body, len(body), (0x70,))
    style = child + 12 + struct.unpack_from("<I", body, child + 8)[0]
    out = bytearray(body)
    struct.pack_into("<H", out, child + 4, 0x7C)
    struct.pack_into("<2I", out, style, 44, 616)
    out[style + 608 : style + 608] = struct.pack("<2d", ratio, ratio)
    for at in lengths:
        struct.pack_into("<I", out, at, struct.unpack_from("<I", out, at)[0] + 16)
    return span, out


def test_resaved_end_labels_read_the_same_and_offer_no_write_back(monkeypatch):
    packet = _packet(monkeypatch)
    before = originplotlabel.parse_end_expression(packet)
    with opju.track_resaved_layouts() as seen:
        after = originplotlabel.parse_end_expression(_resaved(packet))
    assert seen
    assert (after.text, after.x_at_right, after.line_height_em) == (
        before.text,
        before.x_at_right,
        before.line_height_em,
    )


def test_an_unknown_tail_of_the_resaved_record_is_refused(monkeypatch):
    packet = _resaved(_packet(monkeypatch), ratio=0.5)
    with pytest.raises(opju.OriginFormatError):
        originplotlabel.parse_end_expression(packet)
