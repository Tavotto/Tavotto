"""A part of a graph that cannot be read is never left out silently.

Looks open with a notice naming the part; what would change the values read off
the graph (ticks, breaks, the axis record) still refuses the page.
"""

from __future__ import annotations

import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from support.origin_http import (
    import_origin_page,
    noted_origin_copy,
    post_origin_copy,
    read_origin_copy,
)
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
from test_chart_native_api import _render, project as _native_project

FIXTURES = Path(__file__).parent / "fixtures/origin/originlab"
ENGINE = {"tavotto": "test", "matplotlib": "test", "numpy": "test"}
project = _native_project


def _import(client, name, page):
    raw = (FIXTURES / f"{name}.opju").read_bytes()
    return client.post(f"/api/assets/import?name=a.opju&page={page}", data=raw)


def _unread(*_args, **_kwargs):
    raise opju.OriginFormatError("unreadable")


def _opened(response, notice):
    assert response.status_code in (200, 201), response.get_json()
    assert notice in response.get_json()["imported_chart"]["omissions"]


def _refused(response):
    assert response.get_json()["code"] == "origin_import_unsupported"


@pytest.mark.parametrize(
    ("name", "page", "reader", "notice"),
    [
        ("Speedometer", "Graph1", "radial_ticks", "axis_format"),
        ("gcirbar", "Graph1", "_circular_axis", "axis_format"),
        ("3DXRDBW", "Graph1", "_section_grid_axis", "axis_format"),
    ],
)
def test_an_unreadable_colour_is_reported(project, monkeypatch, name, page, reader, notice):
    client, _ = project
    assert _import(client, name, page).status_code == 201
    real = opju.color

    def color(record, offset):
        if sys._getframe(1).f_code.co_name == reader:
            _unread()
        return real(record, offset)

    monkeypatch.setattr(opju, "color", color)
    _opened(_import(client, name, page), notice)


def _mean_settings(shown):
    cfg = bytearray(360)
    cfg[2], cfg[352:356], cfg[108] = 1, bytes((4 if shown else 0, 0x12, 3, 0)), 90
    # A colour kind with no single RGB value.
    cfg[272:280] = bytes.fromhex("00000009") * 2
    return bytes(cfg)


def test_an_unreadable_mean_marker_colour_is_reported():
    with opju.track_unread() as unread:
        style = originbox.mean_style(_mean_settings(shown=True))
    assert style["visible"] and style["markeredgecolor"] == "auto"
    assert set(unread) == {"box_layout"}


def test_a_hidden_mean_marker_needs_no_colour():
    with opju.track_unread() as unread:
        assert originbox.mean_style(_mean_settings(shown=False)) is None
    assert not unread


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


def test_an_unreadable_axis_record_refuses_the_page(project, monkeypatch):
    client, _ = project
    assert _import(client, "MeanRef", "Graph2").status_code == 201
    monkeypatch.setattr(originaxisstyle, "_properties", _unread)
    _refused(_import(client, "MeanRef", "Graph2"))


def test_an_unreadable_reference_line_is_reported(project, monkeypatch):
    client, _ = project
    monkeypatch.setattr(originreference, "read", _unread)
    _opened(_import(client, "MeanRef", "Graph2"), "reference_lines_unread")


def test_an_unreadable_axis_position_is_reported(project, monkeypatch):
    client, _ = project

    def short(*_args):
        raise IndexError

    monkeypatch.setattr(originaxisstyle, "_positioned_axis", short)
    _opened(_import(client, "MeanRef", "Graph2"), "axis_format")


def test_unreadable_axis_breaks_are_not_dropped(monkeypatch):
    monkeypatch.setattr(opju, "property_bits", lambda _mask: (123, 165))
    monkeypatch.setattr(opju, "varint", _unread)
    with pytest.raises(opju.OriginFormatError):
        originaxisstyle._scale_breaks(b"\x0d\x04\x00")


def test_unread_tick_labels_refuse_the_page(project, monkeypatch):
    client, _ = project
    assert _import(client, "2Ys_StackedCol", "Graph3").status_code == 201
    monkeypatch.setattr(originaxisstyle, "_tick_display_end", _unread)
    _refused(_import(client, "2Ys_StackedCol", "Graph3"))


def test_an_unread_drawing_order_is_reported(project, monkeypatch):
    client, _ = project
    monkeypatch.setattr(originplotorder, "_end", _unread)
    _opened(_import(client, "../iris", "Graph1"), "plot_order")


def test_an_axis_break_record_of_unknown_shape_is_not_dropped(monkeypatch):
    monkeypatch.setattr(opju, "property_bits", lambda _mask: (100, 165))
    with pytest.raises(opju.OriginFormatError):
        originaxisstyle._scale_breaks(b"\x0d\x04\x00")


@pytest.mark.parametrize(
    ("name", "page", "reader", "notice"),
    [
        ("PosNegBar", "Graph1", "_texts", "text_appearance"),
        ("../flights", "Graph1", "_axis_format", "text_appearance"),
        ("3DXRDBW", "Graph1", "_tick_properties", "axis_format"),
    ],
)
def test_an_unread_mapped_ink_is_reported(project, monkeypatch, name, page, reader, notice):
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
    _opened(_import(client, name, page), notice)


@pytest.mark.parametrize("ink", [opju.AUTO_COLOR, b"\x00\x00\x00\x09"])
def test_only_an_automatic_colour_scale_ink_stays_unread_quietly(ink):
    body = bytearray(originscaleaxis.LABEL_FONT + 40)
    body[60 : originscaleaxis.LABEL_FONT] = originscaleaxis._LABEL_HEADER
    body[originscaleaxis.LABEL_INK : originscaleaxis.LABEL_INK + 4] = ink
    with opju.track_unread() as unread:
        assert "color" not in originscaleaxis.label_style(bytes(body))
    assert unread == ([] if ink == opju.AUTO_COLOR else ["text_appearance"])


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


def test_a_rewrite_that_would_drop_unread_styling_is_listed(project, monkeypatch):
    """Saving a copy leaves only that caption out and lists it; the rest is written."""
    client, _ = project

    def save(asset, page, *edits):
        edited = {(e["gid"], e["prop"]) for e in edits}
        patches = [p for p in page["overrides"] if (p["gid"], p["prop"]) not in edited]
        patches += edits
        hot = _render(client, page["chart"], patches, file=asset)
        return post_origin_copy(
            client, asset, page, chart=page["chart"], patches=patches, render=hot
        )

    raw = (FIXTURES.parent / "iris.opju").read_bytes()
    asset, page = import_origin_page(client, "iris.opju", raw)
    label = dict(gid="fig.texts_0", prop="text")
    styled = save(
        asset,
        page,
        label | {"value": "one\ntwo"},
        dict(gid="fig.texts_0", prop="weight", value="bold"),
    )
    assert styled.status_code == 201, styled.get_json()
    asset, page = import_origin_page(client, "styled.opju", read_origin_copy(styled.get_json()))

    def parse(text):
        return _unread() if "one" in text else origintext.parse(text)

    reader = SimpleNamespace(**vars(origintext))
    reader.parse = parse
    reader.rewrapped = reader.inline_caption = lambda *_: None
    monkeypatch.setattr(originwrite, "origintext", reader)
    reply = save(
        asset,
        page,
        label | {"value": "three\nfour"},
        dict(gid="axes_0.ylabel", prop="text", value="Kept"),
    )
    receipt = noted_origin_copy(reply, ("fig.texts_0", "text", "unsupported"))
    assert [(e["gid"], e["prop"]) for e in receipt["not_saved"]] == [("fig.texts_0", "text")]
