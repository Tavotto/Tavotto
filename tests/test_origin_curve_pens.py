"""Native XY pen ownership, checked via the shared chart editor and a fresh import."""

from itertools import permutations

import pytest

from tavotto.engine import opju, originchart, originwrite
from test_chart_native_api import _element, _values, project as _native_project
from test_origin_chart import ENGINE
from test_origin_plot_visibility import IRIS, _open, _save, _view

project = _native_project


def _prepare(raw, commands):
    fields = {}
    _, _, base, _ = originchart.import_page(raw, ENGINE, fields=fields)
    changes = [dict(gid="series:" + name, prop=k, value=value) for name, k, value in commands]
    saved = originwrite.prepare(raw, fields, {}, base, base + changes)
    _, page, _, _ = originchart.import_page(saved, ENGINE, fields=fields)
    return saved, fields, {s["id"]: s for s in page["model"]["series"]}


def _header(raw, fields, name):
    span = fields["series:" + name, "linewidth"][0]
    return opju.sparse(raw[slice(*span)], 0, 366)


@pytest.mark.parametrize(
    ("commands", "line", "fill"),
    [
        ([("plot4", "alpha", 0.5)], 128, 38),
        ([("plot4", "alpha", 0.4), ("band4", "alpha", 0.6)], 102, 153),
        ([("band4", "alpha", 0.6), ("plot4", "alpha", 0.4)], 102, 153),
        ([("plot4", "alpha", 1), ("band4", "alpha", 0)], 255, 0),
    ],
)
def test_line_and_fill_split_the_shared_opacity_without_moving_the_other_boundary(
    commands, line, fill
):
    saved, fields, series = _prepare(IRIS.read_bytes(), commands)
    header = _header(saved, fields, "plot4")
    assert (header[156], header[157], header[286]) == (255 - line, 14, 255 - fill)
    assert series["band4"]["style"]["alpha"] == fill / 255
    assert series["plot4"]["style"]["alpha"] == line / 255
    assert series["plot5"]["style"]["alpha"] == 1
    assert _prepare(saved, commands)[0] == saved


def test_solid_scatter_materialises_only_the_requested_inks_in_any_edit_order():
    raw = IRIS.read_bytes()
    ink = ("plot1", "color", "#007788")
    face = ("plot1", "markerfacecolor", "#D27627")
    edge = ("plot1", "markeredgecolor", "#B00045")
    for edits, expected in [
        ([ink], (0, "f7ffffff", "00778801")),
        ([face], (1, "d2762701", "3b6ea801")),
        ([edge], (1, "3b6ea801", "b0004501")),
        ([face, ink], (1, "d2762701", "00778801")),
        ([edge, ink], (1, "00778801", "b0004501")),
        ([face, edge, ink], (1, "d2762701", "b0004501")),
    ]:
        copies = set()
        for order in permutations(edits):
            saved, fields, series = _prepare(raw, order)
            header = _header(saved, fields, "plot1")
            assert (header[24], header[302:306].hex(), header[306:310].hex()) == expected
            assert series["plot1"]["style"]["color"] == ("#007788" if ink in edits else "#3B6EA8")
            copies.add(saved)
        assert len(copies) == 1


def _edit(panel, *changes):
    return {
        **panel,
        "patches": [
            *panel["patches"],
            *(dict(gid="axes_0." + name, prop=k, value=value) for name, k, value in changes),
        ],
    }


def test_opacity_and_marker_inks_reopen_and_can_be_edited_again(project):
    client, _ = project
    raw = IRIS.read_bytes()
    panel = _open(client, raw, "iris")
    modified = _edit(
        panel,
        ("lines_0", "markeredgecolor", "#B00045"),
        ("lines_0", "markerfacecolor", "#D27627"),
        ("lines_0", "alpha", 0.5),
        ("lines_0", "color", "#007788"),
        ("lines_5", "alpha", 0.4),
        ("lines_3", "linewidth", 3),
        ("lines_3", "alpha", 0.8),
        ("fill_0", "alpha", 0.6),
    )
    hot = _view(client, modified)
    assert not hot.get("warnings")
    # The inspector shows two decimals. The renderer and file store the
    # exact representable alpha, also used by the linked legend sample.
    assert _values(_element(hot))["alpha"] == 0.5
    assert "opacity: 0.501961" in hot["svg"]
    saved = _save(client, modified, hot)
    cold = _open(client, saved, "changed")
    assert cold["chart"]["model"]["series"][0]["style"]["alpha"] == 128 / 255
    assert _view(client, cold)["svg"] == hot["svg"]
    assert cold["chart"]["model"]["dataset"] == panel["chart"]["model"]["dataset"]
    second = _edit(cold, ("lines_0", "markeredgecolor", "#125599"), ("lines_5", "alpha", 1))
    shown = _view(client, second)
    again = _open(client, _save(client, second, shown), "twice")
    assert _view(client, again)["svg"] == shown["svg"] != hot["svg"]
    assert IRIS.read_bytes() == raw


def test_archived_opaque_scatter_can_still_save_other_edits(project, monkeypatch):
    client, _ = project
    read = originchart.import_view

    def archived(*args, **kwargs):
        return read(*args, **{**kwargs, "native_plot_opacity": False})

    with monkeypatch.context() as mp:
        mp.setattr(originchart, "import_view", archived)
        old = _open(client, IRIS.read_bytes(), "old")
    assert "alpha_steps" not in old["chart"]["model"]["series"][0]["style"]
    changed = _edit(old, ("lines_0", "markersize", 14))
    hot = _view(client, changed)
    fresh = _open(client, _save(client, changed, hot), "fresh")
    assert _view(client, fresh)["svg"] == hot["svg"]
    assert fresh["chart"]["model"]["series"][0]["style"]["alpha_steps"] == 255


@pytest.mark.parametrize("name", ["XXXYPlots", "ScaSmoLines", "gStackedLines"])
def test_sequential_group_uses_one_pen_for_lines_symbols_and_legend(project, name):
    client, _ = project
    raw = (IRIS.parent / "originlab" / (name + ".opju")).read_bytes()
    panel = _open(client, raw, name)
    changed = _edit(
        panel, ("lines_1", "alpha", 0.6), ("lines_0", "alpha", 0.2), ("lines_1", "alpha", 0.4)
    )
    hot = _view(client, changed)
    assert not hot.get("warnings")
    for i in range(3):
        assert _values(_element(hot, f"axes_0.lines_{i}"))["alpha"] == 0.4
    saved = _save(client, changed, hot)
    cold = _open(client, saved, "group")
    assert _view(client, cold)["svg"] == hot["svg"]
    assert cold["chart"]["model"]["dataset"] == panel["chart"]["model"]["dataset"]


def test_axes_background_uses_the_inner_native_brush_and_survives_a_second_edit(project):
    client, _ = project
    raw = IRIS.read_bytes()

    def header(data):
        _, _, (start,), _ = opju.read_graphs(data)[0][0]
        return opju.sparse(data, start, 363)

    before = header(raw)
    assert (before[167], before[261:265].hex()) == (1, "fcffffff")
    panel = _open(client, raw, "paper")
    for colour in ("#FCEAD3", "#6633BB", "none"):
        panel["patches"].append(dict(gid="axes_0", prop="facecolor", value=colour))
        view = _view(client, panel)
        assert not view.get("warnings")
        saved = _save(client, panel, view)
        layer = header(saved)
        assert layer[167] == (1 if colour == "none" else 2)
        assert opju.optional_color(layer, 261) == colour
        assert layer[265:269] == before[265:269] and layer[361] == 255
        assert {
            i for i, pair in enumerate(zip(before, layer, strict=True)) if pair[0] != pair[1]
        } <= {167, 261, 262, 263, 264}
        panel = _open(client, saved, "after" + str(layer[261]))
        assert _view(client, panel)["svg"] == view["svg"]
    assert "background" not in panel["chart"]["model"]["axes"][0]
