"""A four-sided frame whose opposite ticks point the other way.

frame-ticks.opju was drawn in Origin 2027: bottom and left marks point out,
top and right marks point in, and the opposite edges carry no labels.
"""

from difflib import SequenceMatcher
from pathlib import Path

import pytest

from support.origin_http import import_origin_page, post_origin_copy, read_origin_copy
from tavotto.engine import opju, originaxisstyle, originchart, originreplay, originsave
from test_chart_native_api import _render, project as _native_project

project = _native_project
RAW = (Path(__file__).parent / "fixtures/origin/frame-ticks.opju").read_bytes()
ENGINE = dict(tavotto="t", numpy="n", matplotlib="m")


def _directions(model):
    ax = model["axes"][0]
    near = {key: mark["direction"] for key, mark in ax["tick_marks"].items()}
    return near, ax["secondary_ticks"]


def _expected():
    near = {f"{dim}_{level}": "out" for dim in "xy" for level in ("major", "minor")}
    return near, {dim: dict(major="in", minor="in") for dim in "xy"}


def test_opposite_edges_keep_their_own_tick_direction(project):
    client, _ = project
    asset, page = import_origin_page(client, "frame-ticks.opju", RAW)
    assert _directions(page["chart"]["model"]) == _expected()
    # The split must not cost the bottom labels their clearance from outward marks.
    assert page["chart"]["model"]["axes"][0]["tick_label_pad"]["x"]["anchor"] == "auto"

    edits = [*page["overrides"], dict(gid="axes_0.xticks", prop="length", value=12)]
    hot = _render(client, page["chart"], edits, file=asset)
    result = post_origin_copy(client, asset, page, chart=page["chart"], patches=edits, render=hot)
    assert result.status_code == 201, result.get_json()
    _, cold = import_origin_page(client, "copy.opju", read_origin_copy(result.get_json()))
    assert _directions(cold["chart"]["model"]) == _expected()


def test_edges_that_cannot_be_split_are_refused_instead_of_defaulted(monkeypatch):
    monkeypatch.setattr(originaxisstyle, "numeric_edge", lambda *a, **k: None)
    pages = originchart.ProjectPages(RAW)
    with pytest.raises(opju.OriginFormatError, match="Unsupported Origin tick marks"):
        originchart.import_view(RAW, pages.select("FrameMixed"), ENGINE, fields={}, layout={})


@pytest.mark.parametrize("unsplittable", [False, True])
def test_a_panel_opened_before_the_split_still_saves(project, monkeypatch, unsplittable):
    client, _ = project
    if unsplittable:  # The far edges cannot form a group of their own either.
        monkeypatch.setattr(originaxisstyle, "numeric_edge", lambda *a, **k: None)
    with monkeypatch.context() as mp:
        original = originsave.origin_render
        mp.setattr(
            originsave,
            "origin_render",
            lambda *a, **kw: original(*a, **{**kw, "saved_split_ticks": frozenset()}),
        )
        asset, page = import_origin_page(client, "old.opju", RAW)
    assert "secondary_ticks" not in page["chart"]["model"]["axes"][0]
    # Such a standalone chart replays with the far axes switched off.
    options = originreplay.archive_options(page["chart"], page["chart"]["model"])
    assert options["native_far_axes"] is False and options["saved_split_ticks"] == frozenset()

    edits = [*page["overrides"], dict(gid="axes_0.xlabel", prop="text", value="Older panel")]
    hot = _render(client, page["chart"], edits, file=asset)
    result = post_origin_copy(client, asset, page, chart=page["chart"], patches=edits, render=hot)
    assert result.status_code == 201, result.get_json()


@pytest.mark.parametrize("today", [True, False])
def test_the_saved_copy_is_read_again_as_strictly_as_the_project_allows(
    project, monkeypatch, today
):
    """A wrong write must not pass the reopening check through the older reading."""
    client, _ = project
    with monkeypatch.context() as mp:
        if not today:
            original = originsave.origin_render
            mp.setattr(
                originsave,
                "origin_render",
                lambda *a, **kw: original(*a, **{**kw, "saved_split_ticks": frozenset()}),
            )
        asset, page = import_origin_page(client, "frame-ticks.opju", RAW)

    readings = []
    real = originchart.import_view

    def import_view(raw, *args, **options):
        if raw != RAW:
            readings.append(options.get("saved_split_ticks"))
        return real(raw, *args, **options)

    monkeypatch.setattr(originchart, "import_view", import_view)
    edits = [*page["overrides"], dict(gid="axes_0.xlabel", prop="text", value="Reread")]
    hot = _render(client, page["chart"], edits, file=asset)
    result = post_origin_copy(client, asset, page, chart=page["chart"], patches=edits, render=hot)
    assert result.status_code == 201, result.get_json()
    if today:
        assert readings and set(readings) == {None}
    else:
        assert None in readings


def test_the_older_reading_leaves_everything_unedited_as_it_was(project, monkeypatch):
    """Only a panel whose project is refused today is saved through the older reading."""
    client, _ = project
    monkeypatch.setattr(originaxisstyle, "numeric_edge", lambda *a, **k: None)
    with monkeypatch.context() as mp:
        original = originsave.origin_render
        mp.setattr(
            originsave,
            "origin_render",
            lambda *a, **kw: original(*a, **{**kw, "saved_split_ticks": frozenset()}),
        )
        asset, page = import_origin_page(client, "old.opju", RAW)

    def copy(edits):
        hot = _render(client, page["chart"], edits, file=asset)
        result = post_origin_copy(
            client, asset, page, chart=page["chart"], patches=edits, render=hot
        )
        assert result.status_code == 201, result.get_json()
        return read_origin_copy(result.get_json())

    assert copy(page["overrides"]) == RAW
    edited = copy([*page["overrides"], dict(gid="axes_0.xlabel", prop="text", value="Older panel")])
    changed = [
        (RAW[a:b], edited[c:d])
        for tag, a, b, c, d in SequenceMatcher(None, RAW, edited, autojunk=False).get_opcodes()
        if tag != "equal"
    ]
    assert (b"%(?X)", b"Older panel") in changed
    # Besides the title, only one byte of each length or position field above it.
    assert all(len(a) == len(b) == 1 for a, b in changed if b != b"Older panel")
    assert len(changed) == 5


def test_an_older_standalone_panel_replays_past_the_newer_refusals(project, monkeypatch):
    """A fresh import refuses tick styles it cannot keep apart; the older panel still saves."""
    client, _ = project
    with monkeypatch.context() as mp:
        original = originsave.origin_render
        mp.setattr(
            originsave,
            "origin_render",
            lambda *a, **kw: original(*a, **{**kw, "saved_split_ticks": frozenset()}),
        )
        asset, page = import_origin_page(client, "old.opju", RAW)
    options = originreplay.archive_options(page["chart"], page["chart"]["model"])
    assert options["native_far_axes"] is False

    styles = originaxisstyle.Cartesian.group_styles
    monkeypatch.setattr(originaxisstyle, "numeric_edge", lambda *a, **k: None)
    monkeypatch.setattr(originchart, "_edges_disagree", lambda *a: True)
    monkeypatch.setattr(
        originaxisstyle.Cartesian,
        "group_styles",
        lambda *a, **kw: (*styles(*a, **kw)[:2], {"mark_width"}),
    )
    pages = originchart.ProjectPages(RAW)
    with pytest.raises(opju.OriginFormatError, match="Unsupported Origin tick"):
        originchart.import_view(RAW, pages.select("FrameMixed"), dict(tavotto="t"))

    edits = [*page["overrides"], dict(gid="axes_0.xlabel", prop="text", value="Older panel")]
    hot = _render(client, page["chart"], edits, file=asset)
    result = post_origin_copy(client, asset, page, chart=page["chart"], patches=edits, render=hot)
    assert result.status_code == 201, result.get_json()
