"""Each scatter series remains one editable object even if markers alternate."""

from xml.etree import ElementTree as ET

import pytest

from tavotto.engine import chartmodel, svgchart
from tavotto.svgcompose import compose_native_scene
from tests.test_chart_native import NS, element, native, setup_chart


def _chart(gap=0.0):
    _, model, _, frame = setup_chart()
    for sr, rows in zip(model["series"], ([0, 3], [1, 2])):
        sr["kind"] = "scatter"
        sr["style"].update(marker="o", markersize=6)
        sr["row_order"] = dict(group="s1", rows=rows)
    model["dataset"]["columns"].update(x=[0.2, 0.8], y2=[0.5, 0.5 + gap])
    model["data_digest"] = chartmodel.digest_of(model["dataset"])
    return model, frame


def _markers(svg, gids):
    doc = ET.fromstring(svg)
    return [
        (group.get("id"), float(node.get("x")))
        for group in doc.iter()
        if group.get("id") in gids
        for node in group.iter(NS + "use")
    ]


def _blocks():
    model, frame = _chart()
    for series, rows in zip(model["series"], ([2, 3], [0, 1])):
        series["row_order"]["rows"] = rows
    return model, frame


@pytest.mark.parametrize("slots", ["adjacent", "gap", "split", "planes"])
def test_whole_marker_groups_follow_their_final_paint_order_or_report_a_conflict(slots):
    body = {
        "split": '<g><path id="oldaxis"/><path id="curve1"/></g><g><path id="curve2"/></g>',
        "gap": '<g><path id="oldaxis"/><path id="curve1"/><path id="gap"/><path id="curve2"/></g>',
        "planes": '<g><path id="oldaxis"/><path id="curve1"/><path id="curve2"/><path id="curve3"/></g>',
    }
    source, _, binding, frame = setup_chart(body.get(slots))
    model, _ = _blocks()
    model["scene_digest"] = binding["scene_digest"]
    if slots == "planes":
        model["series"].append(dict(id="s3", node="curve3", axes="ax1", kind="line", x="x", y="y1"))
        binding["entries"].append(dict(object="series:s3", node="curve3"))
        model["axes"][0]["series_order"] = [["s1", "s2"], ["s3"]]
    scaffold = native(model, frame)
    result = compose_native_scene(source, binding, scaffold, model)
    info = result["composition"]
    if slots == "split":
        assert not info["composed"]
        assert info["limitations"] == ["native_zorder_source_slots_conflict"]
        return
    assert info["composed"]
    assert info["native_dom_shared"] is (slots == "adjacent")
    first, second = "axes_0.lines_0", "axes_0.lines_1"
    svg = result["svg"]
    assert _markers(svg, {first, second}) == [(second, 26), (second, 74), (first, 26), (first, 74)]
    for gid in (first, second):
        # Separately placed groups still need their own panel clip.
        group = ET.fromstring(svg).find(f".//*[@id='{gid}']")
        assert any("clip-path" in child.attrib for child in group.iter())
    assert (
        element(result, first)["geometry"]["paint_order"]
        > element(result, second)["geometry"]["paint_order"]
    )


def test_reversed_blocks_respect_user_order_and_do_not_change_disjoint_scene_bytes():
    source, _, binding, frame = setup_chart()
    model, _ = _blocks()
    first, second = "axes_0.lines_0", "axes_0.lines_1"
    raised = native(model, frame, [dict(gid=second, prop="zorder", value=6)])
    assert raised["paint_order_overrides"] == [second]
    result = compose_native_scene(source, binding, raised, model)
    assert result["composition"]["composed"]
    assert [gid for gid, _ in _markers(result["svg"], {first, second})] == [
        first,
        first,
        second,
        second,
    ]
    assert (
        element(result, first)["geometry"]["paint_order"]
        < element(result, second)["geometry"]["paint_order"]
    )
    model["dataset"]["columns"]["y2"] = [0.75, 0.75]
    model["data_digest"] = chartmodel.digest_of(model["dataset"])
    disjoint = compose_native_scene(source, binding, native(model, frame), model)
    for sr in model["series"]:
        del sr["row_order"]
    old = compose_native_scene(source, binding, native(model, frame), model)
    assert disjoint["svg"] == old["svg"]
    assert disjoint["manifest"] == old["manifest"]


def test_a_scatter_group_can_pass_another_at_only_one_of_their_two_shared_positions():
    model, frame = _chart()
    chartmodel.validate_model(model)
    result = native(model, frame)
    left, right = "axes_0.lines_0", "axes_0.lines_1"
    tail = left + ".symbols_1"
    assert _markers(result["fragment"], {left, right, tail}) == [
        (left, 26),
        (right, 26),
        (right, 74),
        (tail, 74),
    ]
    assert result["roles"]["series:s1"]["svg_ids"] == result["svg_members"][left] == [left, tail]
    assert result["roles"]["series:s2"]["svg_ids"] == result["svg_members"][right] == [right]
    assert result["roles"]["series:s1"]["gids"] == [left]
    assert result["gid_roles"][left] == "series:s1"
    assert tail not in result["gid_roles"]
    legacy = svgchart.scaffold_fragment(model, frame)["fragment"]
    assert [
        x for _, x in _markers(legacy, {"tv-series-s1", "tv-series-s2", "tv-series-s1.symbols_1"})
    ] == [
        26,
        26,
        74,
        74,
    ]


def test_only_a_reversed_overlap_changes_the_original_bytes_even_after_a_size_edit():
    model, frame = _chart(0.125)
    initial = native(model, frame)
    first, second = "axes_0.lines_0", "axes_0.lines_1"
    bigger = native(model, frame, [dict(gid=first, prop="markersize", value=22)])
    assert bigger["svg_members"][first] == [first, first + ".symbols_1"]
    assert (
        bigger["fragment"]
        == native(model, frame, [dict(gid=first, prop="markersize", value=22)])["fragment"]
    )
    reset = native(model, frame, [dict(gid=first, prop="markersize", value=6)])
    assert reset["fragment"] == initial["fragment"]
    hidden = [dict(gid=second, prop="visible", value=False)]
    one = native(model, frame, hidden)
    for sr in model["series"]:
        del sr["row_order"]
    assert initial["fragment"] == native(model, frame)["fragment"]
    assert one["fragment"] == native(model, frame, hidden)["fragment"]


def test_row_order_cannot_cross_explicit_layer_boundaries():
    model, _ = _chart()
    model["axes"][0]["series_order"] = [["s1"], ["s2"]]
    with pytest.raises(chartmodel.ChartModelError, match="chart_model_invalid"):
        chartmodel.validate_model(model)


@pytest.mark.parametrize("marker, strokes", [("o", 1), ("+", 2)])
def test_interleaved_hit_geometry_uses_only_the_final_svg_paint_slots(marker, strokes):
    source, _, binding, _ = setup_chart()
    model, frame = _chart()
    for sr in model["series"]:
        sr["style"]["marker"] = marker
    result = compose_native_scene(source, binding, native(model, frame), model)
    first = element(result, "axes_0.lines_0")["geometry"]
    middle = element(result, "axes_0.lines_1")["geometry"]
    assert "paint_order" not in first
    assert "path_paint_order" not in middle
    # Both arms of an opaque cross are drawn by the same <use> in the final SVG.
    rank = middle["paint_order"]
    assert len(first["paths"]) == 2 * strokes
    assert first["path_paint_order"] == [rank - 2] * strokes + [rank + 1] * strokes


def test_disjoint_groups_need_no_per_path_hit_metadata():
    source, _, binding, _ = setup_chart()
    model, frame = _chart(0.25)
    result = compose_native_scene(source, binding, native(model, frame), model)
    for sr in model["series"]:
        del sr["row_order"]
    legacy = compose_native_scene(source, binding, native(model, frame), model)
    assert result["manifest"] == legacy["manifest"]


@pytest.mark.parametrize(
    "axis,edits",
    [
        ({}, [dict(gid="axes_0", prop="visible", value=False)]),
        ({}, [dict(gid="axes_0.lines_1", prop="alpha", value=0)]),
        (dict(xlim=[0.1, 0.5]), []),  # Only the correctly ordered overlap is visible.
    ],
)
def test_hidden_or_clipped_overlaps_do_not_change_the_original_bytes(axis, edits):
    model, frame = _chart()
    model["axes"][0].update(axis)
    result = native(model, frame, edits)
    for sr in model["series"]:
        del sr["row_order"]
    assert result["fragment"] == native(model, frame, edits)["fragment"]


def test_only_touching_arms_of_a_translucent_cross_can_reverse_paint():
    # At a five-point diagonal offset, two six-point crosses share an empty
    # corner of their full bounds. Enlarging them to twelve makes the arms meet.
    model, frame = _chart(5 / 80)
    model["dataset"]["columns"]["x2"] = [0.2, 0.8 + 5 / 80]
    model["data_digest"] = chartmodel.digest_of(model["dataset"])
    model["series"][1]["x"] = "x2"
    for sr in model["series"]:
        sr["style"].update(marker="+", markeredgewidth=1, alpha=0.6)
    chartmodel.validate_model(model)
    separate = native(model, frame)
    larger = [dict(gid=f"axes_0.lines_{i}", prop="markersize", value=12) for i in range(2)]
    assert b".symbols_1" in native(model, frame, larger)["fragment"]
    for sr in model["series"]:
        del sr["row_order"]
    assert separate["fragment"] == native(model, frame)["fragment"]


@pytest.mark.parametrize("prop,value", [("markersize", 0), ("marker", "none")])
def test_an_empty_artist_between_two_interleaved_groups_still_has_a_target(prop, value):
    model, frame = _chart()
    middle = dict(model["series"][0], id="s3", node="curve3")
    middle["row_order"] = dict(group="s1", rows=[4, 5])
    model["series"].insert(1, middle)
    chartmodel.validate_model(model)
    a, b, c = (f"axes_0.lines_{i}" for i in range(3))
    result = native(model, frame, [dict(gid=b, prop=prop, value=value)])
    (empty,) = ET.fromstring(result["fragment"]).findall(f".//*[@id='{b}']")
    assert len(empty) == 0
    assert result["svg_members"][b] == [b]
    assert _markers(result["fragment"], {a, b, c, a + ".symbols_1"}) == [
        (a, 26),
        (c, 26),
        (c, 74),
        (a + ".symbols_1", 74),
    ]


def test_a_line_preview_edit_leaves_one_unbroken_connector_and_all_the_markers():
    model, frame = _chart()
    a, b = "axes_0.lines_0", "axes_0.lines_1"
    result = native(model, frame, [dict(gid=a, prop="linestyle", value="--")])
    (connector,) = ET.fromstring(result["fragment"]).findall(f".//*[@id='{a}']/{NS}path")
    assert "stroke-dasharray" in connector.get("style") and connector.get("d").count("L") == 1
    assert [x for gid, x in _markers(result["fragment"], {a, b, a + ".symbols_1"})] == [
        26,
        26,
        74,
        74,
    ]


@pytest.mark.parametrize(
    "change",
    ["gap", "duplicate", "crossed", "fraction", "bool", "size", "extra", "line", "head", "stride"],
)
def test_a_stack_is_a_permutation_of_its_rows(change):
    model, _ = _chart()
    chartmodel.validate_model(model)
    first, second = model["series"]
    if change == "extra":
        second["row_order"]["unknown"] = "extra"
    elif change == "line":
        first["kind"] = "line"
    elif change == "head":
        second["row_order"]["group"] = "s2"
    elif change == "stride":
        second["style"]["marker_stride"] = 2
    else:
        first["row_order"]["rows"] = {
            "gap": [0, 4],
            "duplicate": [0, 2],
            "crossed": [3, 0],
            "fraction": [0, 2.9],
            "bool": [False, 3],
            "size": [0],
        }[change]
    with pytest.raises(chartmodel.ChartModelError, match="chart_model_invalid"):
        chartmodel.validate_model(model)


def test_offset_groups_keep_their_ranks_when_one_group_and_one_observation_are_missing():
    model, frame = _chart()
    middle = dict(model["series"][0], id="s3", node="curve3", y="y3")
    middle["row_order"] = dict(group="s1", rows=[4, 5])
    model["series"].insert(1, middle)
    for sr in model["series"]:
        sr.update(missing_rows="break", point_offsets=[[0.1, 0], [0, 0]])
    model["dataset"]["columns"].update(y1=["", 0.5], y3=["", ""])
    model["data_digest"] = chartmodel.digest_of(model["dataset"])
    chartmodel.validate_model(model)
    a, b, c = (f"axes_0.lines_{i}" for i in range(3))
    result = native(model, frame)
    assert result["svg_members"][b] == [b]
    assert _markers(result["fragment"], {a, b, c}) == [(c, 34), (c, 74), (a, 74)]
    assert [s["row_order"]["rows"] for s in model["series"]] == [[0, 3], [4, 5], [1, 2]]
