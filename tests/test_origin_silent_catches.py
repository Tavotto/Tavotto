"""A part of a graph that cannot be read refuses the page instead of being left out."""

from __future__ import annotations

import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from tavotto.engine import (
    opju,
    originaxisstyle,
    originbox,
    originchart,
    originplotorder,
    originreference,
    originscaleaxis,
    originspatialtitles,
    origintext,
    originwrite,
)
from test_chart_native_api import project as _native_project

FIXTURES = Path(__file__).parent / "fixtures/origin/originlab"
ENGINE = {"tavotto": "test", "matplotlib": "test", "numpy": "test"}
project = _native_project


def _import(client, name, page):
    raw = (FIXTURES / f"{name}.opju").read_bytes()
    return client.post(f"/api/assets/import?name=a.opju&page={page}", data=raw)


def _unread(*_args, **_kwargs):
    raise opju.OriginFormatError("unreadable")


def _refused(response):
    assert response.get_json()["code"] == "origin_import_unsupported"


@pytest.mark.parametrize(
    ("name", "page", "reader"),
    [
        ("Speedometer", "Graph1", "radial_ticks"),
        ("gcirbar", "Graph1", "_circular_axis"),
        ("3DXRDBW", "Graph1", "_section_grid_axis"),
    ],
)
def test_an_unreadable_colour_refuses_the_page(project, monkeypatch, name, page, reader):
    client, _ = project
    assert _import(client, name, page).status_code == 201
    real = opju.color

    def color(record, offset):
        if sys._getframe(1).f_code.co_name == reader:
            _unread()
        return real(record, offset)

    monkeypatch.setattr(opju, "color", color)
    response = _import(client, name, page)
    # A page with several layers offers the layers that can still be read.
    assert response.get_json()["code"] in ("origin_import_unsupported", "origin_layer_required")


def _mean_settings(shown):
    cfg = bytearray(360)
    cfg[2], cfg[352:356], cfg[108] = 1, bytes((4 if shown else 0, 0x12, 3, 0)), 90
    # A colour kind with no single RGB value.
    cfg[272:280] = bytes.fromhex("00000009") * 2
    return bytes(cfg)


def test_an_unreadable_mean_marker_colour_is_not_dropped():
    with pytest.raises(opju.OriginFormatError):
        originbox.mean_style(_mean_settings(shown=True))


def test_a_hidden_mean_marker_needs_no_colour():
    assert originbox.mean_style(_mean_settings(shown=False)) is None


@pytest.mark.parametrize(
    ("name", "page", "reader", "hidden"),
    [
        ("Speedometer", "Graph1", "radial_ticks", 38),
        ("gcirbar", "Graph1", "_circular_axis", 38),
    ],
)
def test_a_hidden_line_with_an_unreadable_colour_still_opens(
    project, monkeypatch, name, page, reader, hidden
):
    client, _ = project
    real_color, real_sparse, failed = opju.color, opju.sparse, []

    def sparse(*args, **kwargs):
        record = real_sparse(*args, **kwargs)
        if sys._getframe(1).f_code.co_name == reader and len(record) >= 366:
            record = bytearray(record)
            record[hidden] = 0
            record = bytes(record)
        return record

    def color(record, offset):
        caller = sys._getframe(1)
        # Only the pen of the line itself, not the labels read beside it.
        line = caller.f_locals.get("marks" if reader == "radial_ticks" else "near")
        if caller.f_code.co_name == reader and record is line:
            failed.append(offset)
            _unread()
        return real_color(record, offset)

    monkeypatch.setattr(opju, "sparse", sparse)
    monkeypatch.setattr(opju, "color", color)
    response = _import(client, name, page)
    assert response.status_code == 201, response.get_json()
    assert failed


def test_an_unreadable_depth_grid_colour_is_kept_as_a_refusal_mark(monkeypatch):
    # Whether the page is refused depends on the depth ruling being drawn.
    monkeypatch.setattr(opju, "color", _unread)
    slot = SimpleNamespace(header=b"", flags=b"", scalars=())
    values = lambda _axis: ((1 << 38).to_bytes(5, "little"), b"")  # noqa: E731
    section = originspatialtitles._section_grid_axis("z", b"z", b"\x01", slot, values)
    assert section == {"depth_unreadable": True}


@pytest.mark.parametrize(
    ("module", "reader"),
    [
        (originaxisstyle, "_properties"),
        (originreference, "read"),
    ],
)
def test_an_unreadable_axis_part_refuses_the_page(project, monkeypatch, module, reader):
    client, _ = project
    assert _import(client, "MeanRef", "Graph2").status_code == 201
    monkeypatch.setattr(module, reader, _unread)
    _refused(_import(client, "MeanRef", "Graph2"))


def test_an_unreadable_axis_position_refuses_the_page(project, monkeypatch):
    client, _ = project

    def short(*_args):
        raise IndexError

    monkeypatch.setattr(originaxisstyle, "_positioned_axis", short)
    _refused(_import(client, "MeanRef", "Graph2"))


def test_unreadable_axis_breaks_are_not_dropped(monkeypatch):
    monkeypatch.setattr(opju, "property_bits", lambda _mask: (123, 165))
    monkeypatch.setattr(opju, "varint", _unread)
    with pytest.raises(opju.OriginFormatError):
        originaxisstyle._scale_breaks(b"\x0d\x04\x00")


@pytest.mark.parametrize(
    ("name", "page", "module", "reader"),
    [
        ("2Ys_StackedCol", "Graph3", originaxisstyle, "_tick_display_end"),
        ("../iris", "Graph1", originplotorder, "_end"),
    ],
)
def test_unread_ticks_or_drawing_order_refuse_the_page(
    project, monkeypatch, name, page, module, reader
):
    client, _ = project
    assert _import(client, name, page).status_code == 201
    monkeypatch.setattr(module, reader, _unread)
    _refused(_import(client, name, page))


def test_an_axis_break_record_of_unknown_shape_is_not_dropped(monkeypatch):
    monkeypatch.setattr(opju, "property_bits", lambda _mask: (100, 165))
    with pytest.raises(opju.OriginFormatError):
        originaxisstyle._scale_breaks(b"\x0d\x04\x00")


@pytest.mark.parametrize(
    ("name", "page", "reader"),
    [
        ("PosNegBar", "Graph1", "_texts"),
        ("../flights", "Graph1", "_axis_format"),
        ("3DXRDBW", "Graph1", "_tick_properties"),
    ],
)
def test_an_unread_mapped_ink_refuses_the_page(project, monkeypatch, name, page, reader):
    client, _ = project
    assert _import(client, name, page).status_code == 201
    real = opju.color

    def color(record, offset):
        # Automatic ink keeps its meaning; every other ink turns unreadable.
        if sys._getframe(1).f_code.co_name == reader and record[offset : offset + 4] != (
            opju.AUTO_COLOR
        ):
            _unread()
        return real(record, offset)

    monkeypatch.setattr(opju, "color", color)
    response = _import(client, name, page)
    assert response.get_json()["code"] in ("origin_import_unsupported", "origin_layer_required")


@pytest.mark.parametrize("ink", [opju.AUTO_COLOR, b"\x00\x00\x00\x09"])
def test_only_an_automatic_colour_scale_ink_may_stay_unread(ink):
    body = bytearray(originscaleaxis.LABEL_FONT + 40)
    body[60 : originscaleaxis.LABEL_FONT] = originscaleaxis._LABEL_HEADER
    body[originscaleaxis.LABEL_INK : originscaleaxis.LABEL_INK + 4] = ink
    if ink == opju.AUTO_COLOR:
        assert "color" not in originscaleaxis.label_style(bytes(body))
    else:
        with pytest.raises(opju.OriginFormatError):
            originscaleaxis.label_style(bytes(body))


def test_an_unreadable_worksheet_graph_stays_listed(monkeypatch):
    raw = (FIXTURES / "BoxNWidth.opju").read_bytes()
    real = opju.lz4_block

    def block(*args, **kwargs):
        if sys._getframe(1).f_code.co_name == "sheet_graphs":
            _unread()
        return real(*args, **kwargs)

    monkeypatch.setattr(opju, "lz4_block", block)
    pages = list(originchart.ProjectPages(raw).pages)
    assert pages == ["[Book2]GBoxGraph1"]
    with pytest.raises(opju.OriginFormatError):
        originchart.import_page(raw, ENGINE, page=pages[0])


def test_an_unread_worksheet_caption_is_reported(project, monkeypatch):
    client, _ = project
    real = opju.worksheet_labels

    def labels(*args, **kwargs):
        if sys._getframe(2).f_code.co_name == "use":
            _unread()
        return real(*args, **kwargs)

    monkeypatch.setattr(opju, "worksheet_labels", labels)
    omissions = _import(client, "MeanRef", "Graph2").get_json()["imported_chart"]["omissions"]
    assert "unresolved_caption" in omissions


def test_saving_never_drops_styling_it_cannot_read(monkeypatch):
    source = (FIXTURES / "csunburst.opju").read_bytes()
    (_, _, (layer,), stop), *_ = originchart.select_page(source, "Graph1")
    locations = {}
    notes = originchart._texts(source, layer, stop, locations, {})
    record = source[slice(*locations["PIE_1"][0])]
    native = rb"\b(one)" + b"\r\n" + rb"\i(two)"
    record = originwrite._rewrite_text(record, {(0, len(notes["PIE_1"][0].encode())): native})
    monkeypatch.setattr(origintext, "rewrapped", lambda *_: None)
    monkeypatch.setattr(origintext, "inline_caption", lambda *_: None)
    monkeypatch.setattr(origintext, "parse", _unread)
    with pytest.raises(opju.OriginFormatError, match="unreadable"):
        originwrite._rewrite_text(record, {(0, len(native)): b"three\r\nfour"})
