"""What Origin draws after a save follows what the preview drew.

Each case was seen in Origin 2027 on a saved copy: the tick increment, the
outline of an area's legend swatch, and the labels past the last category.
"""

import xml.etree.ElementTree as ET
from pathlib import Path

import pytest

from support.origin_http import import_origin_page, post_origin_copy, read_origin_copy
from tavotto.engine import chartprofile, chartspatial, opju, originchart, svgchart
from tavotto.engine.opju import sparse
from test_origin_chart import ENGINE
from test_origin_soft_save import _patch, _render, project

__all__ = ["project"]

FIXTURES = Path(__file__).parent / "fixtures/origin/originlab"
# The graph layer of waterfallcolorfill; byte 88 says how Y picks its ticks.
LAYER = slice(50325, 50525)


def test_an_edited_range_keeps_the_previewed_increment_in_origin(project):
    client, _ = project
    source = (FIXTURES / "waterfallcolorfill.opju").read_bytes()
    assert sparse(source[LAYER], 0, 89)[88] & 3 == 1  # by tick count
    asset, page = import_origin_page(client, "waterfall.opju", source)
    chart = page["chart"]
    edits = [*page["overrides"], _patch("axes_0", "ylim", [-25.24, 1234.931])]
    hot = _render(client, chart, edits, file=asset)
    saved = post_origin_copy(client, asset, page, chart=chart, patches=edits, render=hot)
    assert saved.status_code == 201, saved.get_json()
    copy = read_origin_copy(saved.get_json())
    assert sparse(copy[LAYER], 0, 89)[88] & 3 == 0  # by increment


def _draw(name, page, *edits, former_looks=()):
    _, chart, patches, _ = originchart.import_page(
        (FIXTURES / f"{name}.opju").read_bytes(), ENGINE, page=page
    )
    keys = {(e["gid"], e["prop"]) for e in edits}
    return svgchart.scaffold_fragment(
        chart["model"],
        {"w_pt": 772, "h_pt": 591, "view_box": [0, 0, 772, 591]},
        patches=[*(p for p in patches if (p["gid"], p["prop"]) not in keys), *edits],
        legend=chart["binding"].get("legend") or (),
        render_profile=chartprofile.NATIVE_PROFILE,
        former_looks=former_looks,
    )["fragment"]


def test_an_area_swatch_takes_the_pen_of_its_curve():
    fragment = _draw("DistributionArea", None, _patch("axes_0.lines_0", "color", "#c0392b"))
    # Three curves and their three swatches.
    assert (
        fragment.count("stroke: #c0392b" if isinstance(fragment, str) else b"stroke: #c0392b") == 6
    )


def test_a_category_axis_stays_blank_past_its_last_category(monkeypatch):
    original = chartspatial._spatial_tick_text
    seen = {}

    def spy(ax, camera, dim, value):
        text = original(ax, camera, dim, value)
        seen[dim, value] = text
        return text

    monkeypatch.setattr(chartspatial, "_spatial_tick_text", spy)
    _draw(
        "3Dgradbars",
        "Graph3",
        _patch("axes_0", "xlim", [0.5, 10.4]),
        _patch("axes_0", "ylim", [0.5, 9.3]),
    )
    assert seen[0, 10.0] == "" and seen[1, 9.0] == ""
    assert seen[0, 1.0] and seen[1, 1.0]


def test_a_saved_panel_can_be_drawn_as_it_was_before():
    edit = _patch("axes_0.lines_0", "color", "#c0392b")
    fragment = _draw("DistributionArea", None, edit, former_looks=["area_key_pen"])
    # The three curves only.
    assert fragment.count(b"stroke: #c0392b") == 3


def test_a_half_transparent_page_is_not_reported_for_the_stored_level(project):
    client, _ = project
    source = (FIXTURES / "RadialBub.opju").read_bytes()
    asset, page = import_origin_page(client, "bubbles.opju", source)
    chart = page["chart"]
    edit = _patch("axes_0.scatter_0", "alpha", 0.5)
    kept = [p for p in page["overrides"] if (p["gid"], p["prop"]) != (edit["gid"], edit["prop"])]
    edits = [*kept, edit]
    hot = _render(client, chart, edits, file=asset)
    saved = post_origin_copy(client, asset, page, chart=chart, patches=edits, render=hot)
    assert saved.status_code == 201, saved.get_json()
    assert "not_saved" not in saved.get_json(), saved.get_json()["not_saved"]


def test_a_polar_radius_keeps_its_own_tick_choice(project):
    """The byte that picks a cartesian axis's ticks means something else on a polar one."""
    client, _ = project
    source = (FIXTURES / "pColormapLine.opju").read_bytes()
    asset, page = import_origin_page(client, "polar.opju", source)
    chart = page["chart"]
    edits = [*page["overrides"], _patch("axes_0", "ylim", [0, 80])]

    def radii(result):
        axes = ET.fromstring(result["svg"]).find(".//*[@id='axes_0']")
        return [t.text for t in axes.iter("{http://www.w3.org/2000/svg}text")]

    hot = _render(client, chart, edits, file=asset)
    saved = post_origin_copy(client, asset, page, chart=chart, patches=edits, render=hot)
    assert saved.status_code == 201, saved.get_json()
    file, cold = import_origin_page(client, "copy.opju", read_origin_copy(saved.get_json()))
    assert cold["chart"]["model"]["axes"][0]["ylim"] == [0, 80]
    assert radii(_render(client, cold["chart"], cold["overrides"], file=file)) == radii(hot)


@pytest.mark.parametrize("name", ["Bold", "Size"])
def test_a_note_given_scripts_reopens_where_its_first_line_was(project, name):
    client, _ = project
    source = (FIXTURES.parent / "markup/multiline-markup.opju").read_bytes()
    asset, page = import_origin_page(client, f"notes.opju&page={name}", source)
    chart = page["chart"]
    edit = _patch("fig.texts_0", "text", "alpha\nbeta ᵒ⁻¹₂")
    kept = [p for p in page["overrides"] if (p["gid"], p["prop"]) != (edit["gid"], edit["prop"])]
    hot = _render(client, chart, [*kept, edit], file=asset)
    saved = post_origin_copy(client, asset, page, chart=chart, patches=[*kept, edit], render=hot)
    assert saved.status_code == 201, saved.get_json()
    file, cold = import_origin_page(
        client, f"copy.opju&page={name}", read_origin_copy(saved.get_json())
    )

    def first_line(result):
        element = next(e for e in result["manifest"]["elements"] if e["gid"] == "fig.texts_0")
        left, top, _, _ = element["bbox"]
        return left, top

    reopened = _render(client, cold["chart"], cold["overrides"], file=file)
    assert first_line(reopened) == pytest.approx(first_line(hot), abs=1e-3)


def test_a_radius_label_hidden_in_origin_is_listed_instead_of_written(project):
    """Origin 2027 went on drawing a ring label whose object was hidden."""
    client, _ = project
    source = (FIXTURES / "csunburst.opju").read_bytes()
    asset, page = import_origin_page(client, "sunburst.opju", source)
    chart = page["chart"]
    edits = [*page["overrides"], _patch("axes_0.ring_1_label_0", "visible", False)]
    hot = _render(client, chart, edits, file=asset)
    saved = post_origin_copy(client, asset, page, chart=chart, patches=edits, render=hot)
    assert saved.status_code == 201, saved.get_json()
    listed = {(e["gid"], e["prop"]) for e in saved.get_json().get("not_saved", [])}
    assert ("axes_0.ring_1_label_0", "visible") in listed


def test_a_title_reaching_the_page_edge_is_listed_after_it_is_shown(project, monkeypatch):
    """Origin's own face clipped a title the preview fitted exactly."""
    client, _ = project
    checked = opju.CHECKED_RESAVED_LAYOUTS | {"network settings"}
    monkeypatch.setattr(opju, "CHECKED_RESAVED_LAYOUTS", checked)
    source = (FIXTURES.parent / "resaved/CorrelationNetwork.opju").read_bytes()
    asset, page = import_origin_page(client, "network.opju", source)
    chart = page["chart"]
    edits = [*page["overrides"], _patch("axes_0.xlabel", "visible", True)]
    hot = _render(client, chart, edits, file=asset)
    saved = post_origin_copy(client, asset, page, chart=chart, patches=edits, render=hot)
    assert saved.status_code == 201, saved.get_json()
    listed = {(e["gid"], e["prop"]) for e in saved.get_json().get("not_saved", [])}
    assert ("axes_0.xlabel", "visible") in listed


def test_a_recoloured_map_outline_is_drawn_over_the_frame():
    """Only one public graph (Climate Graph4) shows this; its Origin export is the evidence."""
    edit = _patch("axes_0.lines_0", "color", "#ff00ff")
    drawn = ET.fromstring(_draw("Climate", "Graph4", edit))
    order = [e.get("id") for e in drawn.iter() if e.get("id")]
    assert order.index("axes_0.spine_top") < order.index("axes_0.lines_0")


def test_a_waterfall_floor_colour_paints_the_back_wall_and_is_written(project):
    """Origin 2027 painted the back wall where the preview had painted the front."""
    client, _ = project
    source = (FIXTURES.parent / "resaved/waterfallcolorfill.opju").read_bytes()
    asset, page = import_origin_page(client, "waterfall.opju", source)
    chart = page["chart"]
    edits = [*page["overrides"], _patch("axes_0", "facecolor", "#00ffff")]
    hot = _render(client, chart, edits, file=asset)
    saved = post_origin_copy(client, asset, page, chart=chart, patches=edits, render=hot)
    assert saved.status_code == 201, saved.get_json()
    listed = {(e["gid"], e["prop"]) for e in saved.get_json().get("not_saved", [])}
    assert ("axes_0", "facecolor") not in listed
    drawn = ET.fromstring(hot["svg"])
    wall = next(e for e in drawn.iter() if e.get("id") == "axes_0.artists_1")
    assert "fill: #00ffff" in ET.tostring(wall, encoding="unicode")
