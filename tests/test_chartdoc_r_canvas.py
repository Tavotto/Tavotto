"""A document keeps the canvas it was opened with, including pre-ggsave documents."""

import json
from xml.etree import ElementTree as ET

import pytest

from tavotto import chartdoc, chartdoc_r
from tests.test_chartdoc_r import (
    _colors,
    _ok,
    _renderer as _renderer,
    pytestmark as pytestmark,
)
from tests.test_chartdoc_r_scripts import (
    _FILL,
    _SCRIPT,
    _actual_drawing,
    _checked,
    _drawn,
    _render,
    _standalone,
)


@pytest.mark.parametrize("figure, inches", [(None, (5, 4)), (2, (6.25, 4.75))])
def test_replay_uses_the_document_canvas_even_when_ggsave_requests_a_new_size(
    tmp_path, monkeypatch, figure, inches
):
    source, copy = tmp_path / "plot.R", tmp_path / "copy.R"
    opened, edited, reset, again = (
        tmp_path / f"{x}.json" for x in ("open", "edit", "undo", "copy")
    )
    # An old document saw print(p) on the default canvas. A fresh open now
    # uses ggsave's size. Exercise the same transition without changing the file.
    first = 'ggsave("small.svg", p, width = 4, height = 3)\n' if figure else "print(p)\n"
    original = (
        _SCRIPT
        + first
        + ('if (nzchar(Sys.getenv("PLOT_WIDTH"))) ' if not figure else "")
        + 'ggsave("large.svg", p, width = as.numeric(Sys.getenv("PLOT_WIDTH", "6.25")), '
        + 'height = as.numeric(Sys.getenv("PLOT_HEIGHT", "4.75")))\n'
    ).encode()
    source.write_bytes(original)
    monkeypatch.delenv("PLOT_WIDTH", raising=False)
    monkeypatch.delenv("PLOT_HEIGHT", raising=False)
    _ok(chartdoc.open_source(source, opened, figure=figure))
    monkeypatch.setenv("PLOT_WIDTH", "8")
    monkeypatch.setenv("PLOT_HEIGHT", "6")
    with _actual_drawing(source, figure) as original_drawing:
        _checked(chartdoc.edit(opened, [_FILL], edited))
    assert original_drawing["page"] == dict(width_pt=576, height_pt=432)
    _checked(chartdoc.reset(edited, _FILL["object"], reset))
    assert _render(reset) == _render(opened)
    _ok(chartdoc.write_copy(edited, copy))
    with _actual_drawing(copy, figure) as drawing:
        _ok(chartdoc.open_source(copy, again, figure=figure))
    page, marks = drawing["page"], drawing["marks"]
    assert page == dict(width_pt=inches[0] * 72, height_pt=inches[1] * 72)
    assert not chartdoc_r._compare(marks, _render(edited))
    assert not chartdoc_r._compare(marks, _render(again))
    assert _colors(again) == _colors(edited) != _colors(opened)
    assert json.loads(again.read_text("utf-8"))["source"].get("figure") == figure
    if figure:
        assert _drawn(copy, 1) == _drawn(source, 1)
    # Reusing the document canvas must not rewrite the user's export settings.
    _standalone(copy)
    saved = ET.parse(tmp_path / "copy_figures/large.svg").getroot()
    assert list(map(float, saved.get("viewBox").split()[2:])) == [576, 432]
    assert source.read_bytes() == original and original in copy.read_bytes()
    assert not (tmp_path / "large.svg").exists() and not (tmp_path / "small.svg").exists()
