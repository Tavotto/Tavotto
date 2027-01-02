"""Planar bar rows retain their own targets and cross only where the painted bars meet."""

import copy
from xml.etree import ElementTree as ET

import pytest

from tavotto import chartdoc
from tavotto.engine import chartmodel, svgchart
from tavotto.svgcompose import compose_native_scene
from tests.test_chart_native import element, native, setup_chart

_A, _B = ("axes_0.barseries_0", "axes_0.barseries_1")


def _columns(horizontal=False, blocks=False, gap=0.0):
    source, model, binding, frame = setup_chart()
    model["dataset"]["columns"].update(
        x=[0.25, 0.75], y1=[0.75, 0.8], y2=[0.4, 0.35], base=[0.4 + gap, 0.35 + gap]
    )
    model["data_digest"] = chartmodel.digest_of(model["dataset"])
    first, second = model["series"]
    first["baseline_column"] = "base"
    ranks = ([2, 3], [0, 1]) if blocks else ([1, 2], [0, 3])
    for series, rows in zip((first, second), ranks):
        series.update(kind="bar", row_order=dict(group="s1", rows=rows))
        series["style"].update(bar_width=0.35, edgecolor="#222222", linewidth=1)
        if horizontal:
            series.update(orientation="horizontal", x=series["y"], y=series["x"])
    return source, model, binding, frame


def _ids(svg):
    return [gid for node in ET.fromstring(svg).iter() if ".bar_" in (gid := node.get("id", ""))]


@pytest.mark.parametrize("whole", [False, True])
def test_hidden_bars_keep_their_object_ids_until_their_svg_nodes_return(whole):
    source, model, binding, frame = _columns(horizontal=True)
    first, second = (_B + f".bar_{i}" for i in (0, 1))

    def objects(visible):
        changes = [dict(gid=_B if whole else first, prop="visible", value=visible)]
        scaffold = native(model, frame, changes)
        scene = compose_native_scene(source, binding, scaffold, model)
        items = chartdoc._objects(
            {"chart": {"model": model}},
            scene["svg"],
            {**scaffold, "manifest": scene["manifest"]},
        )
        return {item["id"]: item for item in items if item["id"].startswith(_B)}

    hidden = objects(False)
    assert hidden[first]["svg_id"] is None
    assert hidden[second]["svg_id"] == (None if whole else second)
    assert hidden[_B]["svg_id"] == (None if whole else _B)
    restored = objects(True)
    assert set(hidden) == set(restored) == {_B, first, second}
    assert restored[_B]["svg_id"] == first
    assert restored[_B]["svg_ids"] == [first, second]
    for gid in (first, second):
        assert restored[gid]["svg_id"] == gid
        assert hidden[gid]["category_index"] == restored[gid]["category_index"]
        assert hidden[gid]["value"] == restored[gid]["value"]


@pytest.mark.parametrize("horizontal", [False, True])
@pytest.mark.parametrize("blocks", [False, True])
def test_the_top_outline_follows_the_local_stack_in_svg_and_hit_geometry(horizontal, blocks):
    source, model, binding, frame = _columns(horizontal, blocks)
    scaffold = native(model, frame)
    result = compose_native_scene(source, binding, scaffold, model)
    assert result["composition"]["composed"]
    a, b = ([f"{gid}.bar_{n}" for n in (0, 1)] for gid in (_A, _B))
    expected = b + a if blocks else [b[0], *a, b[1]]
    for svg in (scaffold["fragment"], result["svg"]):
        assert _ids(svg) == expected
        root = ET.fromstring(svg)
        for gid in expected:
            assert any(
                "clip-path" in child.attrib for child in root.find(f".//*[@id='{gid}']").iter()
            )
    for group, ids in [(_A, a), (_B, b)]:
        assert scaffold["svg_members"][group] == ids
        assert all(scaffold["svg_members"][child] == [child] for child in ids)
    # Individual bars are rectangular hit targets. The series has a
    # multi-path geometry, each independent child has its own paint rank.
    orders = [element(result, gid)["paint_order"] for gid in expected]
    assert orders == sorted(set(orders))
    original = svgchart.scaffold_fragment(model, frame)["fragment"]
    standalone = [
        n.get("id")
        for n in ET.fromstring(original).iter()
        if n.get("id", "").startswith("tv-series-")
    ]
    assert standalone == (
        ["tv-series-s2", "tv-series-s2-2", "tv-series-s1", "tv-series-s1-2"]
        if blocks
        else ["tv-series-s2", "tv-series-s1", "tv-series-s1-2", "tv-series-s2-2"]
    )


def test_only_overlapping_ink_changes_paint_order_even_after_edits():
    source, model, binding, frame = _columns(gap=0.05)
    old = copy.deepcopy(model)
    for sr in old["series"]:
        del sr["row_order"]
    disjoint = compose_native_scene(source, binding, native(model, frame), model)
    before = compose_native_scene(source, binding, native(old, frame), old)
    assert disjoint["svg"] == before["svg"]
    assert disjoint["manifest"] == before["manifest"]
    thick = [dict(gid=_B, prop="linewidth", value=10)]
    assert _ids(native(model, frame, thick)["fragment"])[0] == _B + ".bar_0"
    for prop, value in [("visible", False), ("zorder", 6)]:
        edits = [*thick, dict(gid=_B, prop=prop, value=value)]
        assert native(model, frame, edits)["fragment"] == native(old, frame, edits)["fragment"]


def test_overlapping_hollow_bar_bounds_do_not_imply_overlapping_ink():
    _, model, _, frame = _columns()
    for sr, w in zip(model["series"], [0.4, 0.2]):
        sr["style"] = dict(facecolor="none", edgecolor="#222222", linewidth=1, bar_width=w)
    model["series"][0].pop("baseline_column")
    model["series"][1]["baseline_column"] = "inner"
    model["dataset"]["columns"]["inner"] = [0.15, 0.2]
    model["data_digest"] = chartmodel.digest_of(model["dataset"])
    disjoint = native(model, frame)
    for sr in model["series"]:
        del sr["row_order"]
    assert disjoint["fragment"] == native(model, frame)["fragment"]


@pytest.mark.parametrize("horizontal", [False, True])
def test_touching_stacks_without_a_pen_keep_their_bytes(horizontal):
    _, model, _, frame = _columns(horizontal)
    for sr in model["series"]:
        sr["style"].update(edgecolor="none", linewidth=0)
    disjoint = native(model, frame)
    for sr in model["series"]:
        del sr["row_order"]
    assert disjoint["fragment"] == native(model, frame)["fragment"]


def test_whole_reversed_bar_series_still_fit_separate_source_slots():
    source, _, binding, frame = setup_chart(
        '<g><path id="oldaxis"/><path id="curve1"/><path id="gap"/><path id="curve2"/></g>'
    )
    _, model, _, _ = _columns(blocks=True)
    model["scene_digest"] = binding["scene_digest"]
    result = compose_native_scene(source, binding, native(model, frame), model)
    assert result["composition"]["composed"]
    assert not result["composition"]["native_dom_shared"]
    assert _ids(result["svg"]) == [f"{s}.bar_{i}" for s in (_B, _A) for i in (0, 1)]
