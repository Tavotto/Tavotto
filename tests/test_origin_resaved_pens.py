"""Origin 2027 rewrites the pen joining paired measurements when it re-saves a project."""

import struct
from pathlib import Path

import pytest

from tavotto.engine import opju, originchart, originprofiles

SAMPLE = Path(__file__).parent / "fixtures/origin/originlab/BeAf2Ys.opju"
ENGINE = {"tavotto": "test", "matplotlib": "test", "numpy": "test"}


def _record(monkeypatch):
    seen = []
    real = originprofiles._connector_width

    def spy(body, version, **kwargs):
        seen.append((bytes(body), version))
        return real(body, version, **kwargs)

    monkeypatch.setattr(originprofiles, "_connector_width", spy)
    originchart.import_page(SAMPLE.read_bytes(), ENGINE, page="Graph1")
    monkeypatch.setattr(originprofiles, "_connector_width", real)
    return seen[0]


def _resaved(body, version):
    """The same record in the layout 10.4 writes: version 0x7C and a longer pen block."""
    child, lengths = opju.settings_child(body, len(body), (version,))
    at = body.find(bytes.fromhex("75111111 0c000100"))
    out = bytearray(body)
    struct.pack_into("<H", out, child + 4, 0x7C)
    out[at + 4 : at + 6] = b"\x0e\x00"
    struct.pack_into("<I", out, at + 8, 108)
    out[at + 96 : at + 108] = originprofiles._RESAVED_PEN_TAIL
    for field in (*lengths, at - 4):
        struct.pack_into("<I", out, field, struct.unpack_from("<I", out, field)[0] + 12)
    return out


def test_resaved_connector_pen_reads_and_offers_no_write_back(monkeypatch):
    body, version = _record(monkeypatch)
    before = originprofiles._connector_width(body, version)
    with opju.track_resaved_layouts() as seen:
        after = originprofiles._connector_width(_resaved(body, version), version)
    assert seen
    assert after == before


def test_an_unknown_tail_of_the_resaved_pen_is_refused(monkeypatch):
    body, version = _record(monkeypatch)
    out = _resaved(body, version)
    out[out.find(bytes.fromhex("75111111 0e000100")) + 112] ^= 1
    with pytest.raises(opju.OriginFormatError):
        originprofiles._connector_width(out, version)
