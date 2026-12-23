"""Plot display, native fill owners and source-linked legend rows."""

from pathlib import Path
from xml.etree import ElementTree as ET

import pytest

from support.origin_http import read_origin_copy
from tavotto.engine import opju, originaxisstyle, originchart
from test_chart_native_api import _element, _render, _values, project as _native_project

project = _native_project
IRIS = Path(__file__).parent / "fixtures/origin/iris.opju"


def _open(client, raw, name, page=None):
    query = {"name": name + ".opju"}
    if page is not None:
        query["page"] = page
    response = client.post("/api/assets/import", query_string=query, data=raw)
    expected = (200, 201) if page is not None else (201,)
    assert response.status_code in expected, response.get_json()
    asset = response.get_json()
    panel = asset["imported_chart"]
    return dict(
        id=asset["id"],
        chart=panel["chart"],
        origin_source=panel["origin_source"],
        patches=panel["overrides"],
    )


def _view(client, panel):
    return _render(client, panel["chart"], panel["patches"], file=panel["id"])


def _save(client, panel, view):
    response = client.post(
        "/api/assets/origin-copy", json={**panel, "chart_revision": view["chart_revision"]}
    )
    assert response.status_code == 201, response.get_json()
    result = response.get_json()
    return read_origin_copy(result)


def _toggle(panel, names, value):
    return {
        **panel,
        "patches": [
            *panel["patches"],
            *(
                dict(
                    gid=name if name.startswith("axes_") else "axes_0." + name,
                    prop="visible",
                    value=value,
                )
                for name in names
            ),
        ],
    }


def _flags(raw):
    _, _, (start,), stop = opju.read_graphs(raw)[0][0]
    return [record[38] for record, _, _ in opju.plot_headers(raw, start, stop)]


@pytest.mark.parametrize(
    "targets,hidden",
    [
        (["lines_0", "fill_0", "lines_5"], {0, 3, 5}),
        (["lines_0", "lines_1", "lines_2", "lines_5"], {0, 1, 2, 5}),
    ],
)
def test_iris_hidden_plots_keep_data_legend_ids_and_native_restore(project, targets, hidden):
    client, _ = project
    raw = IRIS.read_bytes()
    panel = _open(client, raw, "iris")
    baseline = _view(client, panel)
    edited = _toggle(panel, targets, False)
    hot = _view(client, edited)
    # Hidden owners keep their empty SVG group to remain addressable.
    ids = {node.get("id") for node in ET.fromstring(hot["svg"]).iter() if len(node)}
    for gid, other in [("axes_0.lines_3", "axes_0.fill_0"), ("axes_0.fill_0", "axes_0.lines_3")]:
        el = _element(hot, gid)
        assert el["alias_covers"]["visible"] == {"visible": [other]}
        assert "visible" in el["alias_pure"]
    for j in range(6):
        gid = f"axes_0.lines_{j}"
        assert _values(_element(hot, gid))["visible"] == (j not in hidden)
    assert _values(_element(hot, "axes_0.fill_0"))["visible"] == (3 not in hidden)
    assert ("axes_0.fill_0" in ids) == (3 not in hidden)
    rows = [f"axes_0.legend.texts_{i}" for i in range(4)]
    for row, plot in zip(rows, (0, 1, 2, 5), strict=True):
        assert (row in ids) == (plot not in hidden)
        assert _values(_element(hot, row))["visible"] == (plot not in hidden)
        assert _element(hot, row)["legend_entry"]["source_gid"] == f"axes_0.lines_{plot}"
    if 1 in hidden:
        assert "axes_0.legend" not in ids
    else:
        assert _element(hot, rows[1])["bbox"][:2] == pytest.approx(
            _element(baseline, rows[0])["bbox"][:2]
        )
    saved = _save(client, edited, hot)
    assert _flags(saved) == [0x20 if i in hidden else 0x60 for i in range(6)]
    # The original sparse records have room for these bits. Nothing else, including
    # the legend text object and all worksheet values, should change on disk.
    assert sum(x != y for x, y in zip(raw, saved, strict=True)) == len(hidden)
    cold = _open(client, saved, "hidden")
    assert cold["chart"]["model"]["dataset"] == panel["chart"]["model"]["dataset"]
    assert _view(client, cold)["svg"] == hot["svg"]
    shown = _toggle(cold, ["lines_3" if g == "fill_0" else g for g in targets], True)
    restored = _view(client, shown)
    assert restored["svg"] == baseline["svg"]
    assert _save(client, shown, restored) == raw == IRIS.read_bytes()


def test_before_visibility_links_the_original_iris_can_still_save(project, monkeypatch):
    client, _ = project
    reader = originchart.import_selected_page

    def earlier_reader(*args, **kwargs):
        result = reader(*args, **kwargs)
        chart = result[1]
        chart["binding"]["legend"][0].pop("follow_visibility")
        series = {s["id"]: s for s in chart["model"]["series"]}
        series["band4"]["style"].pop("visible")
        assert series["plot4"].pop("style_sources") == {"visible": "band4"}
        return result

    with monkeypatch.context() as old:
        old.setattr(originchart, "import_selected_page", earlier_reader)
        panel = _open(client, IRIS.read_bytes(), "archived")
    panel["patches"].append(dict(gid="axes_0.lines_5", prop="linewidth", value=5.6))
    hot = _view(client, panel)
    copy = _save(client, panel, hot)
    assert _view(client, _open(client, copy, "new"))["svg"] == hot["svg"]


def test_automatic_axis_title_tracks_first_shown_plot_and_respects_manual_text(project):
    client, _ = project
    raw = (IRIS.parent / "originlab/XXXYPlots.opju").read_bytes()
    opened = _open(client, raw, "columns")

    def xlabel(view):
        return _values(_element(view, "axes_0.xlabel"))["text"]

    assert xlabel(_view(client, opened)) == "X1"
    # Independent Origin Viewer exports show X2, X3, then X1 with no curves left.
    for index, label in enumerate(("X2", "X3", "X1")):
        opened = _toggle(opened, [f"lines_{index}"], False)
        view = _view(client, opened)
        assert xlabel(view) == label
        if index == 0:
            saved = _save(client, opened, view)
            cold = _open(client, saved, "second")
            assert _view(client, cold)["svg"] == view["svg"]
            custom = {
                **opened,
                "patches": [
                    *opened["patches"],
                    dict(gid="axes_0.xlabel", prop="text", value="Manual"),
                ],
            }
            assert xlabel(_view(client, custom)) == "Manual"


def test_hidden_plot_and_legend_edits_survive_show_and_preserve_native_legend(project):
    client, _ = project
    panel = _toggle(_open(client, IRIS.read_bytes(), "iris"), ["lines_0"], False)
    panel["patches"].extend(
        [
            dict(gid="axes_0.lines_0", prop="color", value="#2393ad"),
            dict(gid="axes_0.legend.texts_0", prop="text", value="First iris sample"),
            dict(gid="axes_0.legend.texts_1", prop="text", value="Second species"),
            dict(gid="axes_0.legend", prop="fontsize", value=20),
        ]
    )
    view = _view(client, panel)
    assert "First iris sample" not in view["svg"]
    assert "Second species" in view["svg"]
    saved = _save(client, panel, view)
    cold = _open(client, saved, "renamed")
    assert _view(client, cold)["svg"] == view["svg"]
    restored = _view(client, _toggle(cold, ["lines_0"], True))
    assert "First iris sample" in restored["svg"]
    assert _values(_element(restored, "axes_0.legend.texts_0"))["handle_color"] == "#2393ad"
    assert _values(_element(restored, "axes_0.legend"))["fontsize"] == 20


def _paint(view):
    return {
        node.get("id"): node
        for node in ET.fromstring(view["svg"]).iter()
        if len(node) and node.get("id")
    }


def test_side_by_side_columns_reflow_and_save_the_same_total_span(project):
    client, _ = project
    path = IRIS.parent / "originlab/BarStyle.opju"
    raw = path.read_bytes()
    opened = _open(client, raw, "bars")
    baseline = _view(client, opened)
    first, second = "axes_0.barseries_0", "axes_0.barseries_1"

    def values(view, gid):
        return _values(_element(view, gid))

    def edges(view, gid):
        path = _paint(view)[gid + ".bar_0"][0].get("d").split()
        return float(path[1]), float(path[4])

    left = edges(baseline, first)[0]
    right = edges(baseline, second)[1]
    hidden = _toggle(opened, ["barseries_0"], False)
    hot = _view(client, hidden)
    ids = _paint(hot)
    assert first + ".bar_0" not in ids
    assert edges(hot, second) == pytest.approx((left, right))
    width = next(f for f in _element(hot, second)["editable"] if f["prop"] == "bar_width")
    assert width["value"] == pytest.approx(0.4)
    assert width["display_scale"] == 2
    assert width["max"] * width["display_scale"] == pytest.approx(1)
    # Origin Viewer 10.4 Copy Page polygon for the first surviving quarter.
    assert [v * 600 / 72 for v in edges(hot, second)] == pytest.approx([1262, 2139], abs=0.51)
    assert values(hot, "axes_0.ylabel")["text"] == "Female"
    assert "axes_0.legend.texts_0" not in ids and "axes_0.legend.texts_1" in ids
    assert _element(hot, "axes_0.legend.texts_1")["legend_entry"]["source_gid"] == second
    empty = _view(client, _toggle(hidden, ["barseries_1"], False))
    assert "axes_0.legend" not in _paint(empty)
    assert values(empty, "axes_0.ylabel")["text"] == "Male"

    hidden["patches"].append(
        dict(gid=second, prop="bar_width", value=0.63 / width["display_scale"])
    )
    narrow = _view(client, hidden)
    start, end = edges(narrow, second)
    assert start + end == pytest.approx(left + right)
    assert end - start == pytest.approx((right - left) * 0.63 / 0.8)
    copied = _save(client, hidden, narrow)
    cold = _open(client, copied, "narrow")
    assert _view(client, cold)["svg"] == narrow["svg"]
    restored = _view(client, _toggle(cold, ["barseries_0"], True))
    # Unhiding via the tree clears the override when the source was visible.
    direct = {**opened, "patches": [*opened["patches"], hidden["patches"][-1]]}
    assert _view(client, direct)["svg"] == restored["svg"]
    for gid in (first, second):
        assert values(restored, gid)["bar_width"] == pytest.approx(0.315)
    assert edges(restored, first)[1] == pytest.approx(edges(restored, second)[0])
    assert values(restored, "axes_0.ylabel")["text"] == "Male"
    assert path.read_bytes() == raw


@pytest.mark.parametrize(
    "source,page,targets,gone,retained",
    [
        # The other levels retain the native Y baselines, even for a hidden lower level.
        (
            "originlab/gStackedCol",
            "Graph2",
            ["barseries_0"],
            "barseries_0.bar_0",
            "barseries_1.bar_0",
        ),
        (
            "originlab/StackedColMultiP",
            "Graph2",
            ["barseries_1", "axes_1.barseries_0"],
            "barseries_1.bar_0",
            "barseries_2.bar_0",
        ),
        # An associated error plot is independent of its column in either direction.
        ("tips", "Graph7", ["barseries_0"], "barseries_0.bar_0", "errorbar_1.members_1"),
        ("tips", "Graph7", ["errorbar_1"], "errorbar_1.members_1", "barseries_0.bar_0"),
        (
            "originlab/ColumnLine",
            "Graph1",
            ["errorbar_2"],
            "errorbar_2.members_3",
            "errorbar_3.members_3",
        ),
        ("originlab/RngLabelsHisto", "Graph1", ["barseries_0"], "barseries_0.bar_1", None),
    ],
)
def test_column_display_preserves_geometry_cells_and_native_owners(
    project, source, page, targets, gone, retained
):
    client, _ = project
    path = IRIS.parent / (source + ".opju")
    raw = path.read_bytes()
    opened = _open(client, raw, path.stem, page)
    base = _view(client, opened)
    before = _paint(base)
    edited = _toggle(opened, targets, False)
    hot = _view(client, edited)
    after = _paint(hot)
    assert "axes_0." + gone in before and "axes_0." + gone not in after
    for name in targets:
        gid = name if name.startswith("axes_") else "axes_0." + name
        assert _values(_element(base, gid))["visible"] is True
        assert _values(_element(hot, gid))["visible"] is False
        assert not any(k.startswith(gid + ".") for k in after)
    if retained:
        gid = "axes_0." + retained
        assert before[gid][0].attrib["d"] == after[gid][0].attrib["d"]
    else:
        # Empty bins stay unpainted, including the first member of a visible series.
        assert "axes_0.barseries_0.bar_0" not in before
    saved = _save(client, edited, hot)
    if path.stem == "gStackedCol":
        # 1.5 pt at 83% scale displays as 1.25 pt. That rounding must not
        # convert the four inherited pen weights to fixed numeric widths.
        for data in (raw, saved):
            (_, _, layers, stop), *_ = originchart.select_page(data, page)
            pen = originaxisstyle.read(data, layers[0], stop)
            for dim in ("x", "y"):
                for level in ("major", "minor"):
                    assert pen.edges[dim, "near"].value(level) == originaxisstyle.AUTO
    cold = _open(client, saved, "copy", page)
    assert cold["chart"]["model"]["dataset"] == opened["chart"]["model"]["dataset"]
    assert _view(client, cold)["svg"] == hot["svg"]
    shown = _toggle(cold, targets, True)
    assert _view(client, shown)["svg"] == base["svg"]
    assert path.read_bytes() == raw


def test_connected_column_project_predating_stem_profiles_can_save(project, monkeypatch):
    client, _ = project
    raw = (IRIS.parent / "originlab/ColumnLine.opju").read_bytes()
    reader = originchart.import_selected_page

    def earlier_reader(*args, **kwargs):
        result = reader(*args, **kwargs)
        for sr in result[1]["model"]["series"]:
            sr.get("bar_anchor", {}).pop("stem_profiles", None)
        return result

    with monkeypatch.context() as old:
        old.setattr(originchart, "import_selected_page", earlier_reader)
        panel = _open(client, raw, "archived")
    assert all(
        "stem_profiles" not in s.get("bar_anchor", {}) for s in panel["chart"]["model"]["series"]
    )
    changed = _toggle(panel, ["errorbar_2"], False)
    view = _view(client, changed)
    blocked = client.post(
        "/api/assets/origin-copy", json={**changed, "chart_revision": view["chart_revision"]}
    )
    assert blocked.status_code == 409 and blocked.json["code"] == "origin_copy_symbol_layout", (
        blocked.json
    )
    updates = blocked.json["params"]["symbols"]
    assert set(updates) == {"top1", "top2"}
    for sr in changed["chart"]["model"]["series"]:
        sr.update(updates.get(sr["id"], {}))
    reviewed = _view(client, changed)
    assert reviewed["svg"] != view["svg"]
    saved = _save(client, changed, reviewed)
    assert _flags(saved)[2] == _flags(raw)[2] & ~0x40
    assert _view(client, _open(client, saved, "reviewed"))["svg"] == reviewed["svg"]
