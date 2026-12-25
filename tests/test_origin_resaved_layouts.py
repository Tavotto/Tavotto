"""Layouts Origin 2027 writes when it re-saves an older project."""

from __future__ import annotations

import struct
from pathlib import Path

import pytest

from support.origin_http import import_origin_page, post_origin_copy, read_origin_copy
from tavotto.engine import (
    opju,
    originaxisstyle,
    originbarcolors,
    originchart,
    origingroupmatrix,
    origingroupstyle,
    originplotlabel,
    originspatialtitles,
)
from test_chart_native_api import project as _native_project
from test_origin_curves_http import _render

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


@pytest.mark.parametrize(("version", "readable"), [(b"3", True), (b"4", False)])
def test_the_3d_title_theme_is_read_up_to_version_three(project, monkeypatch, version, readable):
    client, _ = project
    read = originspatialtitles._theme

    def versioned(xml):
        return read(xml.replace(b'OThemeVersion="2"', b'OThemeVersion="' + version + b'"'))

    monkeypatch.setattr(originspatialtitles, "_theme", versioned)
    response = _import(client, "3DHistogram", "Graph1")
    assert (response.status_code == 201) is readable, response.get_json()


def test_unreadable_3d_curve_labels_refuse_the_page(project, monkeypatch):
    client, _ = project

    def unread(*_args):
        raise opju.OriginFormatError("Unknown DataPlot label container")

    monkeypatch.setattr(originchart, "_band_end_labels", unread)
    response = _import(client, "3DXRD", "Graph1")
    assert response.get_json()["code"] == "origin_import_unsupported"


@pytest.mark.parametrize(("version", "readable"), [(6, True), (7, False)])
def test_a_resaved_virtual_matrix_selection(project, monkeypatch, version, readable):
    client, _ = project
    seen = []
    ranges = origingroupmatrix._ranges

    def spy(raw, record):
        result = ranges(raw, record)
        seen.append((raw, record, result))
        return result

    monkeypatch.setattr(origingroupmatrix, "_ranges", spy)
    assert _import(client, "HeatmapLabel", "Graph2").status_code == 201
    raw, record, expected = seen[0]
    read_block, read_group = opju.lz4_block, opju.sparse

    def resaved_binding(*args, **options):
        obj = read_block(*args, **options)
        if obj[:4] == struct.pack("<I", 0x11111150):
            obj = obj[:4] + struct.pack("<I", 0x10004) + obj[8:]
        return obj

    def resaved_group(source, pos, size, **options):
        if size != 69 + 3 * 63:
            return read_group(source, pos, size, **options)
        old = read_group(source, pos, 69 + 3 * 47, **options)
        head = old[:56] + bytes([version]) + old[57:69]
        members = [old[69 + i * 47 : 69 + (i + 1) * 47] for i in range(3)]
        return head + b"".join(
            m[:4] + struct.pack("<I", 0x10005) + m[8:] + bytes(16) for m in members
        )

    monkeypatch.setattr(opju, "lz4_block", resaved_binding)
    monkeypatch.setattr(opju, "sparse", resaved_group)
    if readable:
        assert ranges(raw, record) == expected
    else:
        with pytest.raises(opju.OriginFormatError):
            ranges(raw, record)


@pytest.mark.parametrize(("version", "readable"), [(0x7C, True), (0x7D, False)])
def test_a_resaved_box_settings_version(project, monkeypatch, version, readable):
    client, _ = project
    read = opju.sparse
    header = bytes.fromhex("5111111174000100")

    def versioned(*args, **options):
        block = read(*args, **options)
        if block[148:156] == header:
            block = block[:152] + bytes([version]) + block[153:]
        return block

    monkeypatch.setattr(opju, "sparse", versioned)
    response = _import(client, "DistBoxData", "Graph1")
    assert (response.status_code == 201) is readable, response.get_json()


@pytest.mark.parametrize(
    ("name", "trailer", "known"),
    [
        (b"10\0", origingroupstyle._selector_tail(0), True),
        (b"<auto>\0", origingroupstyle._selector_tail(8), True),
        (b"<auto>\0", struct.pack("<3I", 0, 4, 1), False),
        (b"<auto>", TRAILER, False),
    ],
)
def test_a_resaved_group_trailer(name, trailer, known):
    blocks = b"".join(struct.pack("<I", len(b)) + b for b in (bytes(4), bytes(4), name))
    assert origingroupstyle._resaved_trailer(bytes(4) + blocks + trailer, 0) is known


@pytest.mark.parametrize("saved", [0x5B, 0x7C])
def test_only_the_resaved_settings_version_is_recorded(monkeypatch, saved):
    monkeypatch.setattr(
        opju,
        "settings_child",
        lambda body, stop, versions: (
            (0, ()) if saved in ((versions,) if isinstance(versions, int) else versions) else None
        ),
    )
    with opju.track_resaved_layouts() as seen:
        assert opju.plot_settings_child(b"", 0, 0x5B) == (0, ())
    assert bool(seen) == (saved == 0x7C)


def test_a_page_read_from_a_resaved_layout_offers_no_write_back(project, monkeypatch):
    client, _ = project
    first = _import(client, "2Ys_StackedCol", "Graph3").get_json()["imported_chart"]
    assert "origin_source" in first
    _group_lists_replaced(monkeypatch)
    response = _import(client, "2Ys_StackedCol", "Graph3")
    assert response.status_code in (200, 201)
    assert "origin_source" not in response.get_json()["imported_chart"]


def test_a_resaved_axis_stroke_keeps_write_back(project, monkeypatch):
    # Origin 2027 re-saves this edge record under version 13; a saved copy of
    # that layout was checked by exporting it from Origin.
    client, _ = project
    strokes, read_properties = [], originaxisstyle._properties
    read_stroke = originaxisstyle._edge_stroke

    def resaved(body, linestyles):
        body = bytearray(bytes(body).replace(b"\x0a\x04", b"\x0d\x04"))
        return read_properties(body, linestyles)

    def stroke(*args):
        edge = read_stroke(*args)
        strokes.append(edge)
        return edge

    monkeypatch.setattr(originaxisstyle, "_properties", resaved)
    monkeypatch.setattr(originaxisstyle, "_edge_stroke", stroke)
    response = _import(client, "PosNegBar", "Graph1")
    assert response.status_code == 201, response.get_json()
    assert any(strokes)
    assert "origin_source" in response.get_json()["imported_chart"]


@pytest.mark.parametrize("resaved", [False, True])
def test_a_hidden_axis_stroke_survives_save_and_reimport(project, monkeypatch, resaved):
    # A stroke record holds an empty line style for a hidden line, in the
    # original layout and in the one Origin 2027 writes.
    client, _ = project
    if resaved:
        read_properties = originaxisstyle._properties
        monkeypatch.setattr(
            originaxisstyle,
            "_properties",
            lambda body, linestyles: read_properties(
                bytes(body).replace(b"\x0a\x04", b"\x0d\x04"), linestyles
            ),
        )
    raw = (FIXTURES / "PosNegBar.opju").read_bytes()
    file, page = import_origin_page(client, "a.opju&page=Graph1", raw)

    def shown(page):
        values = {p["prop"]: p["value"] for p in page["overrides"] if p["gid"] == "axes_0"}
        return [values.get(f"spine_{side}", True) for side in ("left", "bottom")]

    assert shown(page) == [True, False]
    for wanted in ([False, False], [True, True]):
        patches = [
            *page["overrides"],
            *(
                dict(gid="axes_0", prop=f"spine_{side}", value=value)
                for side, value in zip(("left", "bottom"), wanted, strict=True)
            ),
        ]
        hot = _render(client, page["chart"], patches, file=file)
        response = post_origin_copy(
            client, file, page, chart=page["chart"], patches=patches, render=hot
        )
        assert response.status_code == 201, response.get_json()
        file, page = import_origin_page(
            client, "saved.opju&page=Graph1", read_origin_copy(response.get_json())
        )
        assert shown(page) == wanted
