"""A part of a graph that cannot be read refuses the page instead of being left out."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

from tavotto.engine import opju, originaxisstyle, originbox, originreference
from test_chart_native_api import project as _native_project

FIXTURES = Path(__file__).parent / "fixtures/origin/originlab"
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


def test_an_unreadable_mean_marker_colour_is_not_dropped():
    cfg = bytearray(360)
    cfg[2], cfg[352:356], cfg[108] = 1, bytes.fromhex("04120300"), 90
    # A colour kind with no single RGB value.
    cfg[272:280] = bytes.fromhex("00000009") * 2
    with pytest.raises(opju.OriginFormatError):
        originbox.mean_style(bytes(cfg))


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
