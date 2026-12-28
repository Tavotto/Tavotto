"""续改只更新真实变化的对象和锚点。用独立的毫米数核对，不拿比例坐标当距离。"""

from __future__ import annotations

import copy
from xml.etree import ElementTree as ET

import pytest

from scripts.bench_drawing import PAGE, layout
from tavotto.engine import svgdraw, svgrevise, vectorgeom


def _path(d):
    svg = f"<svg viewBox='0 0 180 120'><path d='{d}' stroke='#333' stroke-width='.5' fill='none'/></svg>"
    return svgdraw.to_objects(svg, PAGE)


def _nodes(o):
    (path,) = vectorgeom.path_to_mm(o)
    return path["nodes"]


@pytest.mark.parametrize(
    "original,target,axis,expected",
    [
        ("M10 15L65 16L155 15", "L66 16", 0, 66),
        ("M10 15L65 16L155 15", "L65.06 16", 0, 65.06),
        ("M10 15L11 65L10 109", "L11 66", 1, 66),
        ("M10 15L11 65L10 109", "L11 65.06", 1, 65.06),
    ],
)
def test_moving_an_inner_anchor_of_a_long_thin_path_is_not_silently_lost(
    original, target, axis, expected
):
    objects = _path(original)
    objects[0].update(name="Boundary", styleRefs={"color": {"ref": "line"}})
    untouched = copy.deepcopy(objects)
    old = svgrevise.write(objects, PAGE)
    source = "L" + original.split("L")[1]
    assert f"d='{original}'" in old
    result = svgrevise.read(old, old.replace(source, target), objects, PAGE)
    assert objects == untouched
    assert result["changed"] == [objects[0]["id"]]
    (after,) = result["rows"]
    assert after["id"] == objects[0]["id"]
    assert after["name"] == "Boundary" and after["styleRefs"] == objects[0]["styleRefs"]
    assert _nodes(after)[1]["p"][axis] == pytest.approx(expected, abs=0.001)
    assert _nodes(after)[0]["p"] == _nodes(objects[0])[0]["p"]
    assert _nodes(after)[-1]["p"] == _nodes(objects[0])[-1]["p"]


def test_a_control_handle_can_move_without_changing_an_anchor_or_the_bounds():
    objects = _path("M10 12C65 14 97 14 164 12")
    old = svgrevise.write(objects, PAGE)
    assert "C37.5 13" in old
    new = old.replace("C37.5 13", "C38 13")
    (after,) = svgrevise.read(old, new, objects, PAGE)["rows"]
    before = _nodes(objects[0])
    nodes = _nodes(after)
    assert nodes[0]["out"][0] == pytest.approx(38, abs=0.001)
    assert [n["p"] for n in nodes] == [n["p"] for n in before]


def test_a_rounding_difference_on_a_wide_path_is_not_a_spurious_edit():
    objects = _path("M10 15L65 16L155 15")
    old = svgrevise.write(objects, PAGE)
    out = svgrevise.read(old, old.replace("L65 16", "L65.01 16"), objects, PAGE)
    assert out["rows"] == objects and not out["changed"]


def test_proportional_resizing_preserves_the_authors_precise_positions():
    objects = _path("M10 15L65 16L155 15")
    original = objects[0]
    original["subpaths"][0]["nodes"][1]["p"][0] += 0.000012
    old = svgrevise.write(objects, PAGE)
    changed = old.replace("M10 15L65 16L155 15", "M10 15L37.5 17L82.5 15")
    assert changed != old
    (after,) = svgrevise.read(old, changed, objects, PAGE)["rows"]
    assert after["w"] == pytest.approx(72.5, abs=0.001)
    assert after["h"] == pytest.approx(2, abs=0.001)
    assert after["subpaths"] == original["subpaths"]


def test_root_parse_count_is_independent_of_the_number_of_unchanged_tags(monkeypatch):
    objects = layout(150)
    old = svgrevise.write(objects, PAGE)
    reads = []
    original = ET.fromstring

    def parse(source, *args, **kwargs):
        reads.append(source[:20])
        return original(source, *args, **kwargs)

    monkeypatch.setattr(ET, "fromstring", parse)
    got = svgrevise.read(old, old, objects, PAGE)
    assert len(reads) == 2
    assert all(a is b for a, b in zip(got["rows"], objects))


def test_identity_ignores_only_editor_metadata_and_keeps_all_text_content():
    label = {
        "type": "text",
        "text": "Heat",
        "fontFamily": "sans-serif",
        "sizePt": 8,
        "x": 12,
        "y": 14,
        "w": 15,
        "h": 4,
        "align": "left",
        "color": "#444444",
        "id": "s_name",
    }
    draft = svgrevise.write([label], PAGE)
    extra = draft.replace("data-o='1'", "data-link='6' data-pick='1' data-o='1'")
    result = svgrevise.read(draft, extra, [label], PAGE)
    assert result["rows"][0] is label
    assert result["links"] == ["6"]
    changed = extra.replace(">Heat</text>", ">Heat<tspan font-weight='bold'>ed</tspan> film</text>")
    result = svgrevise.read(draft, changed, [label], PAGE)
    assert result["changed"] == ["s_name"]
    assert "ed" in result["rows"][0]["text"] and " film" in result["rows"][0]["text"]


def test_nested_group_paint_and_position_are_part_of_the_change_key():
    objects = layout(6)
    draft = svgrevise.write(objects, PAGE)
    changed = draft.replace("<g ", "<g transform='translate(3 2)' ", 1)
    got = svgrevise.read(draft, changed, objects, PAGE)
    assert got["changed"] == [o["id"] for o in objects]
    for original, after in zip(objects, got["rows"]):
        assert after["x"] - original["x"] == pytest.approx(3)
        assert after["y"] - original["y"] == pytest.approx(2)


def test_non_whitespace_xml_tail_is_not_parsed_as_a_second_document():
    objects = layout(1)
    draft = svgrevise.write(objects, PAGE)
    new = draft.replace("/>", "/>  ignored between graphics ", 1)
    assert svgrevise.read(draft, new, objects, PAGE)["rows"][0] is objects[0]


def test_hidden_and_locked_neighbours_keep_their_side_of_a_reordered_pair():
    before = layout(7)
    for o in before:
        for k in ("groupPath", "groupNames", "groupId"):
            o.pop(k)
    for i in (0, 3, 6):
        before[i]["hidden"] = True
    before[4]["locked"] = True
    old = svgrevise.write(before, PAGE, links={o["id"]: str(i) for i, o in enumerate(before)})
    root = ET.fromstring(old)
    editable = {e.get("data-o"): e for e in root if e.get("data-o")}
    root[:] = [editable["6"], editable["2"]]
    result = svgrevise.read(old, ET.tostring(root, encoding="unicode"), before, PAGE)
    # 2 号对象原来的右邻居被删；后续隐藏和锁定的对象仍跟着 2，末尾隐藏对象跟着 6。
    expected = [0, 5, 6, 1, 3, 4]
    assert result["rows"] == [before[i] for i in expected]
    assert result["links"] == [None, "5", None, "1", None, None]
    assert result["removed"] == [before[2]["id"]]
    assert result["kept_out"] == [before[4]["id"]]


def test_no_hidden_row_attaches_to_a_freshly_replaced_object_without_an_id():
    objects = layout(3)
    objects[1]["hidden"] = True
    old = svgrevise.write(objects, PAGE)
    root = ET.fromstring(old)
    item = next(e for e in root.iter() if e.get("data-o") == "1")
    item.tag = "path"
    item.attrib = {"data-o": "1", "d": "M10 12L14 12L10 17Z", "fill": "#789abc"}
    got = svgrevise.read(old, ET.tostring(root, encoding="unicode"), objects, PAGE)
    assert got["rows"][0] is objects[1]
    assert got["rows"][1]["type"] == "path" and "id" not in got["rows"][1]
    assert got["rows"][2] is objects[2]


def test_a_metadata_only_edit_does_not_run_the_importer(monkeypatch):
    objects = layout(12)
    old = svgrevise.write(objects, PAGE)

    def never(*args, **kwargs):
        pytest.fail("unchanged markup went back through the importer")

    monkeypatch.setattr(svgdraw, "to_objects", never)
    new = old.replace(" data-o=", " data-visit='yes' data-o=")
    got = svgrevise.read(old, new, objects, PAGE)
    assert got["rows"] == objects and got["changed"] == []
