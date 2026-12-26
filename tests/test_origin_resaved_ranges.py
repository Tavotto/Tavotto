"""Two settings Origin 2027 re-saves in a newer record version: map bar size, bubble legend."""

import struct
import sys
from pathlib import Path

import pytest

from tavotto.engine import opju, originbarcolors, originchart

FIXTURES = Path(__file__).parent / "fixtures/origin/originlab"
ENGINE = {"tavotto": "test", "matplotlib": "test", "numpy": "test"}


def _open(name, page):
    with opju.track_resaved_layouts() as seen:
        result = originchart.import_page(
            (FIXTURES / f"{name}.opju").read_bytes(), ENGINE, page=page
        )
    return result[1]["model"], seen


def _resaved_map_size(monkeypatch, version):
    real = originbarcolors.point_lists

    def lists(packet, wanted):
        frame, body, palette = real(packet, wanted)
        if sys._getframe(1).f_code.co_filename.endswith("originbarmap.py"):
            body = bytearray(body)
            root = struct.unpack_from("<I", body)[0]
            size = struct.unpack_from("<I", body, root + 36)[0]
            struct.pack_into("<H", body, root + 56 + size + 4, version)
        return frame, body, palette

    monkeypatch.setattr(originbarcolors, "point_lists", lists)


def test_resaved_map_bar_size_reads_the_same(monkeypatch):
    before, _ = _open("PStackedBarMap", "Graph1")
    _resaved_map_size(monkeypatch, 0x7C)
    after, seen = _open("PStackedBarMap", "Graph1")
    assert seen
    assert after["series"] == before["series"]


def test_another_version_of_the_map_bar_size_is_refused(monkeypatch):
    _resaved_map_size(monkeypatch, 0x7D)
    with pytest.raises(opju.OriginFormatError):
        _open("PStackedBarMap", "Graph1")


def _resaved_bubble_range(monkeypatch, mode):
    real = opju.lz4_object

    def read(*args, **kwargs):
        obj = real(*args, **kwargs)
        if sys._getframe(1).f_code.co_filename.endswith("originbubbles.py"):
            obj = bytes(obj).replace(b"\x0a\x04", b"\x0d\x04")
            obj = obj.replace(b"\x0d\x04\x05\x03\x00\x00", b"\x0d\x04\x05" + mode + b"\x00\x00")
        return obj

    monkeypatch.setattr(opju, "lz4_object", read)


def test_resaved_bubble_legend_range_reads_the_same(monkeypatch):
    before, _ = _open("MatrixBubble", "Graph2")
    _resaved_bubble_range(monkeypatch, b"\x03")
    after, seen = _open("MatrixBubble", "Graph2")
    assert seen
    assert after == before


def test_an_unknown_resaved_bubble_range_mode_is_refused(monkeypatch):
    _resaved_bubble_range(monkeypatch, b"\x07")
    with pytest.raises(opju.OriginFormatError):
        _open("MatrixBubble", "Graph2")
