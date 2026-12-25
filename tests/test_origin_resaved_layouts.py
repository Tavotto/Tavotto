"""Layouts Origin 2027 writes when it re-saves an older project."""

from __future__ import annotations

import struct
from pathlib import Path

import pytest

from tavotto.engine import (
    opju,
    originaxisstyle,
    originbarcolors,
    originchart,
    origingroupstyle,
    originplotlabel,
)
from test_chart_native_api import project as _native_project

FIXTURES = Path(__file__).parent / "fixtures/origin/originlab"
project = _native_project
# Version 4 trailer: an empty selector list.
TRAILER = struct.pack("<3I", 0, 4, 0)


def _import(client, name, page):
    raw = (FIXTURES / f"{name}.opju").read_bytes()
    return client.post(f"/api/assets/import?name=a.opju&page={page}", data=raw)


def _resaved_group_list(style, *, trailer=None, selected=None):
    """Append palette lists 23..30 to a 23-list group, as a re-save does."""
    at = 16
    for _ in range(23):
        _, at = origingroupstyle._block(style, at)
    appended = b"".join(struct.pack("<I", n) + bytes(n) for n in (96, 32, 96, 32, 96, 24, 96, 24))
    rest = bytearray(style[at:])
    if selected is not None:
        struct.pack_into("<I", rest, 4, selected)
    if trailer is not None:
        rest = rest[: -len(trailer[0])] + trailer[1]
    head = bytearray(style[:at])
    struct.pack_into("<I", head, 12, 31)
    return bytes(head) + appended + bytes(rest)


def _group_lists_replaced(monkeypatch, **changes):
    read = origingroupstyle._style_lists

    def resaved(raw, owners, **options):
        found = read(raw, owners, **options)
        return {
            uid: (frame, _resaved_group_list(bytes(style), **changes), start, size)
            for uid, (frame, style, start, size) in found.items()
        }

    monkeypatch.setattr(origingroupstyle, "_style_lists", resaved)


def test_a_resaved_group_list_opens_like_the_original(project, monkeypatch):
    client, _ = project
    first = _import(client, "2Ys_StackedCol", "Graph3")
    assert first.status_code == 201
    engine = first.get_json()["imported_chart"]["chart"]["model"]["engine"]
    raw = (FIXTURES / "2Ys_StackedCol.opju").read_bytes()
    original = originchart.import_page(raw, engine, page="Graph3")
    _group_lists_replaced(monkeypatch)
    resaved = originchart.import_page(raw, engine, page="Graph3")
    assert resaved[1]["model"]["series"] == original[1]["model"]["series"]
    assert resaved[2] == original[2]


def test_a_resaved_group_list_with_an_appended_selector_is_refused(project, monkeypatch):
    client, _ = project
    _group_lists_replaced(monkeypatch, selected=23)
    response = _import(client, "2Ys_StackedCol", "Graph3")
    assert response.get_json()["code"] == "origin_import_unsupported"


def test_unreadable_curve_labels_refuse_the_page(project, monkeypatch):
    client, _ = project
    assert _import(client, "gStackedLines", "Graph1").status_code == 201

    def unread(*_args):
        raise opju.OriginFormatError("Unknown DataPlot label container")

    monkeypatch.setattr(originplotlabel, "end_expression", unread)
    response = _import(client, "gStackedLines", "Graph1")
    assert response.get_json()["code"] == "origin_import_unsupported"


@pytest.mark.parametrize("version", [b"\x0a\x04", b"\x0b\x04", b"\x0d\x04"])
def test_a_short_axis_edge_reads_in_every_record_version(version):
    record = version + bytes.fromhex("038c010100")
    mask = opju.property_mask(record)
    bits = list(opju.property_bits(mask))
    edge = originaxisstyle._compact_edge(version, mask, bits, record[6:], 0, len(record))
    assert edge is not None and edge.version == version


def _dash_list(tag_version, trailer):
    """One point-style directory holding a single dash list of three codes."""
    data = struct.pack("<3I", 0, 1, 2)
    block = bytes.fromhex("98111111") + tag_version + struct.pack("<I", len(data))
    block += data + trailer + bytes(4)
    entry = struct.pack("<3I", 1, 37, len(block)) + block
    inner = opju.POINT_LISTS + struct.pack("<I", 1) + entry + bytes(4)
    return None, struct.pack("<I", len(inner)) + inner


@pytest.mark.parametrize(
    ("tag_version", "trailer", "readable"),
    [
        (bytes.fromhex("00000100"), b"", True),
        (bytes.fromhex("01000100"), struct.pack("<2I", 1, 4), True),
        (bytes.fromhex("01000100"), struct.pack("<2I", 1, 8), False),
        (bytes.fromhex("02000100"), struct.pack("<2I", 1, 4), False),
    ],
)
def test_resaved_dash_bytes_need_their_exact_element_type(
    monkeypatch, tag_version, trailer, readable
):
    monkeypatch.setattr(opju, "settings_child", lambda *_: (0, ()))
    packet = _dash_list(tag_version, trailer)
    if not readable:
        with pytest.raises(opju.OriginFormatError):
            originbarcolors.point_lists(packet, 0x5B)
        return
    _, _, members = originbarcolors.point_lists(packet, 0x5B)
    tag, _, count = members[37]
    assert tag == bytes.fromhex("98111111 00000100") and count == 3
