"""Saved axis settings that one common tick group cannot hold are never replaced by defaults.

Each case edits bytes of frame-ticks.opju, whose bottom and top edges carry marks
only on the frame side.
"""

from pathlib import Path
from types import SimpleNamespace

import pytest

from tavotto.engine import opju, originaxisstyle, originchart, originmarks, originwrite

RAW = (Path(__file__).parent / "fixtures/origin/frame-ticks.opju").read_bytes()
ENGINE = dict(tavotto="t", numpy="n", matplotlib="m")


def _open(raw):
    pages = originchart.ProjectPages(raw)
    _, chart, _, _ = originchart.import_view(
        raw, pages.select("FrameMixed"), ENGINE, fields={}, layout={}
    )
    return chart


def _edit(raw, index, offset, data):
    """Rewrite bytes of one of the layer's native axis records."""
    (_, _, anchors, stop), *_ = originchart.select_page(raw, "FrameMixed")
    _, start, end = opju.axis_format_frames(raw, anchors[0], stop)[index]
    record = bytearray(raw[start:end])
    originwrite._replace_sparse(record, offset, data, allow_resize=True)
    return originwrite._assemble(raw, {(start, end): record})


def test_edges_with_the_same_marks_but_different_pens_stay_two_groups():
    raw = RAW
    for index in (5, 11):  # top and right take the near edges' direction
        flags = originmarks.read_frame(RAW, _frame(index))[37]
        raw = _edit(raw, index, 37, bytes([originmarks.with_direction(flags, "out")]))
    for index in (5, 11):
        raw = _edit(raw, index, 21, (4000).to_bytes(2, "little"))
    ax = _open(raw)["model"]["axes"][0]
    near = {mark["width"] for mark in ax["tick_marks"].values()}
    assert not any(mark["far"] for mark in ax["tick_marks"].values())
    assert set(ax["secondary_ticks"]) == {"x", "y"}
    assert len(near) == 1


def _frame(index):
    (_, _, anchors, stop), *_ = originchart.select_page(RAW, "FrameMixed")
    return opju.axis_format_frames(RAW, anchors[0], stop)[index]


def test_a_visible_edge_whose_colour_cannot_be_read_is_refused(monkeypatch):
    real = opju.color

    def color(record, offset):
        if offset == 0 and len(record) == 4:  # the four ink bytes of an axis edge
            raise opju.OriginFormatError("Unsupported automatic or mapped Origin colour")
        return real(record, offset)

    monkeypatch.setattr(opju, "color", color)
    with pytest.raises(opju.OriginFormatError, match="Unsupported Origin axis color"):
        _open(RAW)


def test_named_ticks_on_a_drawn_far_edge_are_refused(monkeypatch):
    real = originaxisstyle.read

    def read(*args, **kwargs):
        found = real(*args, **kwargs)
        tick = SimpleNamespace(value=2.0, label="two")
        found.edges["x", "far"] = SimpleNamespace(named_ticks=(tick,))
        monkeypatch.setattr(found.__class__, "group_styles", lambda *a, **k: ({}, None, set()))
        monkeypatch.setattr(found.__class__, "writable_pen", lambda *a, **k: False)
        return found

    monkeypatch.setattr(originaxisstyle, "read", read)
    with pytest.raises(opju.OriginFormatError, match="Unsupported far-side named ticks"):
        _open(RAW)
