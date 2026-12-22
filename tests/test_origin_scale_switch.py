"""A change of coordinate scale travels with the shared chart's ticks and data."""

from xml.etree import ElementTree as ET

import pytest

from tavotto import app
from tavotto.engine import opju, originchart
from test_chart_native_api import _element, _values, project as _native_project
from test_origin_chart import ENGINE
from test_origin_plot_visibility import IRIS, _open, _save, _view

project = _native_project
LAB = IRIS.parent / "originlab"


def _edit(panel, *ticks, **axis):
    return {
        **panel,
        "patches": [
            *panel["patches"],
            *(dict(gid="axes_0.xticks", prop=k, value=v) for k, v in ticks),
            *(dict(gid="axes_0", prop=k, value=v) for k, v in axis.items()),
        ],
    }


def _copy(client, panel):
    hot = _view(client, panel)
    saved = _save(client, panel, hot)
    replay = _open(client, saved, "copy")
    cold = _view(client, replay)
    assert hot["svg"] == cold["svg"]
    assert panel["chart"]["model"]["dataset"] == replay["chart"]["model"]["dataset"]
    return replay, hot, saved


def _labels(view, dim):
    return [
        "".join(g.itertext()).strip()
        for g in ET.fromstring(view["svg"]).iter()
        if g.get("id", "").startswith(f"axes_0.{dim}ticklabels_")
    ]


def _layer(raw):
    fields = {}
    originchart.import_page(raw, ENGINE, fields=fields)
    span = fields["axes:axis", "xscale"][0]
    return opju.sparse(raw, span[0], 100)


def test_both_scales_and_revert_restore_iris_ticks_and_native_flags(project):
    client, _ = project
    raw = IRIS.read_bytes()
    base = _open(client, raw, "iris")
    before = _view(client, base)
    panel, hot, saved = _copy(client, _edit(base, xscale="log", yscale="log"))
    assert before["svg"] != hot["svg"]
    # Viewer displays additive marks within one decade, then powers of ten.
    assert _labels(hot, "x") == ["4.5", "5", "5.5", "6", "6.5", "7", "7.5", "8"]
    assert _labels(hot, "y") == ["1"]
    assert _values(_element(hot, "axes_0.xticks"))["major_mode"] == "auto"
    changed = [
        (i, v) for i, (u, v) in enumerate(zip(_layer(raw), _layer(saved), strict=True)) if u != v
    ]
    assert changed == [(56, 1), (99, 1)]
    _, restored, reverted = _copy(client, _edit(panel, xscale="linear", yscale="linear"))
    assert _layer(reverted) == _layer(raw)
    assert restored["svg"] == before["svg"]
    assert IRIS.read_bytes() == raw


@pytest.mark.parametrize(
    ("ticks", "axis", "labels"),
    [
        ([], dict(xlim=[1, 100], invert_x=True), ["1", "10", "100"]),
        ([("major_step", 1), ("minor_step", 0.5)], {}, ["5", "6", "7", "8"]),
        (
            [("format", "%.2f"), ("minor_visible", False)],
            dict(grid_x=True),
            ["4.50", "5.00", "5.50", "6.00", "6.50", "7.00", "7.50", "8.00"],
        ),
    ],
)
def test_change_scale_in_same_edit_as_format_subdivisions_range_or_direction(
    project, ticks, axis, labels
):
    client, _ = project
    original = _open(client, IRIS.read_bytes(), "iris")
    panel, hot, _ = _copy(client, _edit(original, *ticks, xscale="log", **axis))
    assert _labels(hot, "x") == labels
    assert panel["chart"]["model"]["axes"][0]["xscale"] == "log"
    for field, value in axis.items():
        expected = list(reversed(value)) if field == "xlim" and axis.get("invert_x") else value
        assert _values(_element(hot, "axes_0"))[field] == expected


@pytest.mark.parametrize(
    ("path", "limits"),
    [(IRIS.with_name("fmri.opju"), None), (LAB / "XXXYPlanels.opju", [1, 100])],
)
def test_nonpositive_linear_endpoint_settles_before_tick_styles(project, path, limits):
    client, _ = project
    original = _open(client, path.read_bytes(), "zero")
    axes = original["chart"]["model"]["axes"]
    assert axes[0]["xlim"][0] <= 0
    panel, hot, _ = _copy(
        client, _edit(original, xscale="log", **({"xlim": limits} if limits else {}))
    )
    updated = panel["chart"]["model"]["axes"]
    assert updated[0]["xlim"][0] > 0
    assert updated[0]["xscale"] == "log"
    assert _values(_element(hot, "axes_0"))["xlim"] == updated[0]["xlim"]
    if limits:
        assert updated[0]["xlim"] == limits and len(axes) > 1
    assert updated[1:] == axes[1:]


@pytest.mark.parametrize("path", [IRIS, LAB / "XXXYPlanels.opju"])
def test_before_scale_support_an_archived_panel_can_still_save_other_edits(
    project, monkeypatch, path
):
    client, _ = project
    with monkeypatch.context() as mp:
        read = app._origin_render
        mp.setattr(
            app,
            "_origin_render",
            lambda *a, **kw: read(*a, **{**kw, "native_numeric_scales": False}),
        )
        old = _open(client, path.read_bytes(), "archived")
    assert all("log_ticks" not in axis for axis in old["chart"]["model"]["axes"])
    saved, _, _ = _copy(client, _edit(old, grid_x=True))
    assert saved["chart"]["model"]["axes"][0]["log_ticks"]["x"]["switchable"]


@pytest.mark.parametrize(
    ("span", "increment", "expected"),
    [
        (10, 0.5, 0.5),
        (10.0001, 0.5, 2),
        (20.9, 0.5, 2),
        (21, 0.5, 5),
        (44.9, 0.5, 5),
        (45, 0.5, 10),
        (89.9, 0.5, 10),
        (90, 0.5, 20),
        (0.89, 0.01, 0.1),
        (2.1, 0.01, 0.5),
        (4.5, 0.01, 1),
    ],
)
def test_displayed_linear_increment_matches_the_exported_viewer_marks(span, increment, expected):
    from tavotto.engine import chartlogticks

    assert chartlogticks.numeric_interval(span, increment, 20) == expected


def test_widen_and_narrow_keep_the_stored_grid_spacing_across_saves(project):
    client, _ = project
    raw = IRIS.read_bytes()
    base = _open(client, raw, "iris")
    panel, hot, saved = _copy(client, _edit(base, xlim=[0, 20]))
    assert _labels(hot, "x") == [str(i) for i in range(0, 21, 2)]
    shown = _values(_element(hot, "axes_0.xticks"))
    assert (shown["major_step"], shown["minor_step"]) == (2, 1)
    assert _layer(raw)[31:39] == _layer(saved)[31:39]
    _, restored, _ = _copy(client, _edit(panel, xlim=[4.2, 8.05]))
    assert restored["svg"] == _view(client, base)["svg"]


def test_linear_view_of_authored_log_axis_uses_the_visible_range(project):
    client, _ = project
    base = _open(client, (LAB / "LogLog.opju").read_bytes(), "decades")
    panel, hot, _ = _copy(client, _edit(base, xscale="linear"))
    assert _labels(hot, "x") == ["20", "40", "60", "80", "100"]
    assert _values(_element(hot, "axes_0.xticks"))["major_step"] == 20
    _, restored, _ = _copy(client, _edit(panel, xscale="log"))
    assert restored["svg"] == _view(client, base)["svg"]
