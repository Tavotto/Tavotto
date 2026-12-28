"""Ranked XY series stay bound to their original sheets, strokes and legend captions."""

from copy import deepcopy
from xml.etree import ElementTree as ET

import pytest

from support.origin_http import post_origin_binding, worksheet_tsv
from tavotto.engine import (
    opju,
    originchart,
    originplotorder,
    originreports,
    originsave,
    originwrite,
)
from test_chart_native_api import _element, _values, project as _native_project
from test_origin_chart import ENGINE
from test_origin_plot_visibility import IRIS, _open, _save, _view

project = _native_project


def _edit(client, panel, *commands):
    changed = {
        **panel,
        "patches": [
            *panel["patches"],
            *(dict(gid="axes_0." + gid, prop=key, value=value) for gid, key, value in commands),
        ],
    }
    hot = _view(client, changed)
    raw = _save(client, changed, hot)
    cold = _open(client, raw, "updated")
    assert cold["chart"]["model"]["dataset"] == panel["chart"]["model"]["dataset"]
    assert _view(client, cold)["svg"] == hot["svg"]
    return cold, hot, raw


def _physical(raw):
    ((pg, header, anchors, stop), ids, _, _) = originchart._project_pages(raw)["Graph1"]
    return [opju.plot_columns(r, ids)[2] for r, *_ in opju.plot_headers(raw, anchors[0], stop)]


def _ranks(view):
    return {
        name: _values(_element(view, "axes_0." + name))["zorder"]
        for name in [*(f"lines_{i}" for i in range(6)), "fill_0"]
    }


def test_ranked_curves_keep_the_fit_table_below_the_legend(project, monkeypatch):
    client, _ = project
    table = originreports.ReportTable(
        "Stats",
        (0.12, 0.2),
        (860, 220),
        (0, 1),
        True,
        {"Stats_A": ["R2"], "Stats_B": [0.97]},
        [1, 1],
        None,
        [],
    )
    monkeypatch.setattr(originreports, "read_tables", lambda *a, **kw: ([table], False))
    panel = _open(client, IRIS.read_bytes(), "fit")
    _, view, _ = _edit(client, panel, ("lines_5", "zorder", 1))
    ids = [el.get("id") for el in ET.fromstring(view["svg"]).iter()]
    assert ids.index("axes_0.lines_5") < ids.index("axes_0.tables_0") < ids.index("axes_0.legend")


def test_fit_goes_behind_the_points_and_returns_with_original_ids(project):
    client, _ = project
    raw = IRIS.read_bytes()
    base = _open(client, raw, "iris")
    before = _view(client, base)
    original = _physical(raw)
    moved, hot, saved = _edit(client, base, ("lines_5", "zorder", 1))
    assert _physical(saved) == [original[5], *original[:5]]
    assert _ranks(hot) == dict(
        lines_0=2, lines_1=3, lines_2=4, lines_3=5, lines_4=5, lines_5=1, fill_0=5
    )
    assert moved["chart"]["binding"] == base["chart"]["binding"]
    assert moved["chart"]["model"]["series"] == base["chart"]["model"]["series"]
    assert b"\\l(1) Linear fit" in saved and b"\\l(2) Setosa" in saved
    svg = ET.fromstring(hot["svg"])
    ids = [e.get("id") for e in svg.iter()]
    assert ids.index("axes_0.lines_5") < ids.index("axes_0.lines_0") < ids.index("axes_0.fill_0")
    _, restored, reverted = _edit(client, moved, ("lines_5", "zorder", 5))
    assert restored["svg"] == before["svg"]
    assert _physical(reverted) == original
    assert IRIS.read_bytes() == raw


def test_move_either_boundary_keep_keys_and_change_worksheet_after_reopening(project):
    client, _ = project
    raw = IRIS.read_bytes()
    original = _physical(raw)
    iris = _open(client, raw, "iris")
    cold, view, saved = _edit(
        client,
        iris,
        ("lines_4", "zorder", 1),
        ("lines_5", "color", "#b33f65"),
        ("lines_0", "markersize", 13),
        ("legend.texts_3", "text", "Fit α"),
        ("legend", "ncol", 2),
        ("legend", "title", "Species"),
        ("legend", "loc_frac", [0.4, 0.75]),
    )
    assert _physical(saved) == original[3:5] + original[:3] + original[5:]
    assert set(_ranks(view)[k] for k in ("lines_3", "lines_4", "fill_0")) == {1}
    assert _values(_element(view, "axes_0.legend.texts_3"))["text"] == "Fit α"
    columns = deepcopy(cold["chart"]["model"]["dataset"]["columns"])
    columns["Book2_H"][6] = 2.125
    columns["Book2_B"][2] = 1.25
    table = worksheet_tsv(columns, pad=True)
    bound = post_origin_binding(client, cold["id"], cold["chart"], dataset_text=table)
    assert bound.status_code == 200, bound.get_json()
    updated, restored, raw2 = _edit(
        client,
        {**cold, "chart": bound.get_json()},
        ("fill_0", "zorder", 4),
        ("lines_0", "visible", False),
    )
    assert updated["chart"]["model"]["dataset"]["columns"] == columns
    assert _physical(raw2) == original
    assert _values(_element(restored, "axes_0.lines_5"))["color"] == "#b33f65"
    assert _values(_element(restored, "axes_0.legend.texts_3"))["text"] == "Fit α"


@pytest.mark.parametrize(("file", "first"), [("fmri", 4), ("penguins_density", 6)])
def test_list_positions_are_distinct_even_when_the_generic_inspector_would_round_them(
    project, file, first
):
    client, _ = project
    base = _open(client, IRIS.with_name(file + ".opju").read_bytes(), file)
    changed, view, _ = _edit(client, base, ("lines_5", "zorder", 1))
    assert _values(_element(view, "axes_0.lines_5"))["zorder"] == 1
    assert _values(_element(view, "axes_0.lines_0"))["zorder"] == 2
    assert changed["chart"]["model"]["axes"][0]["series_order"][0] == ["plot6"]
    _, restored, _ = _edit(client, changed, ("lines_5", "zorder", first))
    assert restored["svg"] == _view(client, base)["svg"]


@pytest.mark.parametrize("file", ["iris", "fmri", "penguins_density"])
def test_pre_rank_panels_keep_their_original_pixels_when_saving_other_fields(
    project, monkeypatch, file
):
    client, _ = project
    raw = IRIS.with_name(file + ".opju").read_bytes()
    with monkeypatch.context() as mp:
        read = originsave.origin_render
        mp.setattr(
            originsave,
            "origin_render",
            lambda *a, **k: read(*a, **{**k, "native_plot_order": False}),
        )
        old = _open(client, raw, "archived")
    assert "series_order" not in old["chart"]["model"]["axes"][0]
    cold, _, _ = _edit(client, old, ("lines_0", "color", "#7733cc"))
    assert "series_order" in cold["chart"]["model"]["axes"][0]


def test_missing_plot_identity_and_crossing_record_edits_cannot_be_moved():
    raw = IRIS.read_bytes()
    layout = {}
    originchart.import_page(raw, ENGINE, fields={}, layout=layout)
    plan = layout["plot_order"]
    first, second = plan.spans[:2]
    with pytest.raises(opju.OriginFormatError, match="boundary"):
        plan.reorder(
            raw,
            {(first[1] - 2, second[0] + 1): b"x"},
            plan.numbers[::-1],
            originwrite._rewrite_text,
        )
    ((_, _, anchors, stop), ids, _, _) = originchart._project_pages(raw)["Graph1"]
    headers = list(opju.plot_headers(raw, anchors[0], stop))
    plots = [opju.plot_columns(h, ids) for h, *_ in headers]
    locations = [(left, right) for _, left, right in headers]
    assert originplotorder.read(raw, plots, locations, stop, {}, {}).numbers == plan.numbers
    plots[2] = plots[1]
    assert originplotorder.read(raw, plots, locations, stop, {}, {}) is None


def test_stored_positions_are_independent_of_edit_order_and_band_aliases(project):
    client, _ = project
    raw = IRIS.read_bytes()
    panel = _open(client, raw, "iris")
    orders = _view(client, panel)["manifest"]["series_orders"]
    assert orders == [
        [
            ["axes_0.lines_0"],
            ["axes_0.lines_1"],
            ["axes_0.lines_2"],
            ["axes_0.fill_0", "axes_0.lines_3", "axes_0.lines_4"],
            ["axes_0.lines_5"],
        ]
    ]
    values = [("lines_0", "zorder", 3), ("lines_1", "zorder", 4)]
    _, hot, saved = _edit(client, panel, *values)
    ranks = _ranks(hot)
    assert [ranks[key] for key in ("lines_2", "fill_0", "lines_0", "lines_1", "lines_5")] == [
        1,
        2,
        3,
        4,
        5,
    ]
    original = _physical(raw)
    assert _physical(saved) == [original[i] for i in [2, 3, 4, 0, 1, 5]]
    linked = _element(hot, "axes_0.fill_0")
    assert linked["alias_covers"]["zorder"]["zorder"] == ["axes_0.lines_3", "axes_0.lines_4"]
    assert "zorder" in linked["alias_pure"]
    assert _element(hot, "axes_0.lines_4")["alias_covers"]["zorder"]["zorder"] == ["axes_0.fill_0"]
    reverse = {
        **panel,
        "patches": [
            *panel["patches"],
            *(
                dict(gid="axes_0." + name, prop=prop, value=value)
                for name, prop, value in reversed(values)
            ),
        ],
    }
    view = _view(client, reverse)
    assert view["svg"] == hot["svg"]
    assert _save(client, reverse, view) == saved
