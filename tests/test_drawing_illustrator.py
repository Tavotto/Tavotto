"""从绘图 SVG 到实际交付 Illustrator 的 SVG。读回物理文件，不只看画布里的名字。

不启动 Adobe 应用。厂商的字体替换、剪贴板与手柄交互还要看真机只读探针。
"""

from __future__ import annotations

import math
import re
from xml.etree import ElementTree as ET

import pytest

from tavotto.engine import agentobjects, layoutexport, svgrevise, vectorplan
from tavotto.rendercore import fonts, plan, svgcheck, svgimport
from tavotto.rendercore.hbshaper import HbFaceProvider
from tavotto.rendercore.svgwriter import SVG, write_svg

PAGE = {"w": 180, "h": 120}
NS = {"s": SVG}
DEFS = (
    "<defs><linearGradient id='Light'><stop offset='0' stop-color='white'/>"
    "<stop offset='1' stop-color='#678dac'/></linearGradient>"
    "<circle id='Oxygen' r='2' fill='#d96530'/>"
    "<g id='粒子'><circle r='3' fill='#245'/><circle r='1' fill='white'/></g></defs>"
)
BACK = "<rect width='180' height='120' fill='white'/>"
SHADE = "<rect width='180' height='120' fill='url(#Light)'/>"
CELL = (
    "<g id='Cell'><g id='边界'><ellipse cx='46' cy='52' rx='33' ry='21' fill='url(#Light)'/></g>"
    "<g id='Nucleus'><circle id='Core' cx='49' cy='52' r='8' fill='#3c5070'/>"
    "<text x='49' y='53' text-anchor='middle' font-size='3' fill='white'>DNA</text></g></g>"
)
TRANSPORT = (
    "<g id='Transport'><path d='M84 52H113' stroke='#345' stroke-width='1' fill='none'/>"
    "<path d='M113 50.3L117 52L113 53.7Z' fill='#345'/></g>"
)
REPEAT = (
    "<g id='Atomic_layer'><use href='#Oxygen' x='19' y='26'/><use href='#Oxygen' x='26' y='26'/>"
    "<use id='Active_site' href='#Oxygen' x='33' y='26'/></g>"
)
CHEM = (
    "<g id='Product'><circle cx='135' cy='52' r='14' fill='#dfa08f'/>"
    "<text x='135' y='53' font-size='4' text-anchor='middle'>H"
    "<tspan baseline-shift='sub' font-size='2.7'>2</tspan>O</text></g>"
)


def svg(*pieces):
    return (
        "<svg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 180 120' font-family='Arial'>"
        + DEFS
        + "".join(pieces)
        + "</svg>"
    )


def land(*pieces):
    made = vectorplan.plan({"page": PAGE, "objects": []}, [{"op": "draw_svg", "svg": svg(*pieces)}])
    assert made["ok"], made["errors"]
    return made["objects"]


@pytest.fixture(scope="module")
def faces():
    registry = fonts.FontRegistry.discover()
    if registry.missing:
        pytest.skip(f"not_run: approved fonts missing: {registry.missing}")
    return HbFaceProvider(registry)


@pytest.fixture
def export(tmp_path, faces):
    def run(*pieces):
        objects = land(*pieces)
        layers = layoutexport.export_objects({"page": PAGE, "objects": objects}, bookmarks=False)
        compiled = plan.compile_page(PAGE["w"], PAGE["h"], layers, sources=None, faces=faces)
        path = tmp_path / "for-illustrator.svg"
        write_svg(compiled.svg_page or compiled.page, path, faces, {})
        svgcheck.parse_svg(path.read_bytes(), unicode_ids=True)
        root = ET.parse(path).getroot()
        identifiers = [el.get("id") for el in root.iter() if el.get("id")]
        assert len(set(identifiers)) == len(identifiers)
        assert all(not root.findall(f".//s:{tag}", NS) for tag in ("image", "foreignObject", "use"))
        return root

    return run


def one(parent, name):
    found = parent.findall(f".//*[@id='{name}']")
    assert len(found) == 1, (name, [el.get("id") for el in parent.iter()])
    return found[0]


def groups(obj):
    return [obj["groupNames"][gid] for gid in agentobjects._group_path_of(obj)]


def test_named_parent_and_child_survive_the_single_object_shortcuts(export):
    root = export(CELL)
    cell = one(root, "Cell")
    boundary = one(cell, "边界")
    nucleus = one(cell, "Nucleus")
    assert one(nucleus, "Core").tag == f"{{{SVG}}}path"
    assert [t.text for t in nucleus.findall(".//s:text", NS)] == ["DNA"]
    assert len(boundary.findall(".//s:path", NS)) == 1
    assert boundary.find(".//s:path", NS).get("fill").startswith("url(#")
    assert len(root.findall(".//s:linearGradient", NS)) == 1


def test_reused_primitives_are_named_editable_instances(export):
    root = export(REPEAT)
    band = one(root, "Atomic_layer")
    shapes = band.findall(".//s:path", NS)
    assert len(shapes) == 3
    assert len({p.get("transform") for p in shapes}) == 3
    assert [p.get("id", "").startswith("Oxygen") for p in shapes] == [True, True, False]
    assert one(band, "Active_site") is shapes[-1]


def test_a_transformed_instance_with_components_is_one_selectable_group(export):
    root = export(
        "<g id='Row'><use href='#粒子' x='22' y='30'/><use href='#粒子' x='31' y='30'/></g>"
    )
    row = one(root, "Row")
    a, b = [g for g in row if g.tag == f"{{{SVG}}}g" and g.get("id", "").startswith("粒子")]
    assert a.get("id") != b.get("id")
    assert len(a.findall(".//s:path", NS)) == len(b.findall(".//s:path", NS)) == 2


def test_a_named_arrow_stays_a_single_group_with_its_tip(export):
    (o,) = land(TRANSPORT)
    assert o["type"] == "arrow" and o["headEnd"] == "triangle"
    assert groups(o) == ["Transport"]
    export_group = one(export(TRANSPORT), "Transport")
    paths = export_group.findall(".//s:path", NS)
    assert len(paths) == 2
    assert sum(p.get("fill") == "none" for p in paths) == 1
    assert sum(p.get("stroke") == "none" for p in paths) == 1


def test_scientific_text_is_still_text_and_not_glyph_outlines(export):
    root = export(CELL, TRANSPORT, CHEM)
    product = one(root, "Product")
    assert "".join("".join(t.itertext()) for t in product.findall(".//s:text", NS)) == "H2O"
    assert len(product.findall(".//s:path", NS)) == 1
    assert len(root.findall(".//s:clipPath", NS)) == 0
    assert len(one(root, "Transport").findall(".//s:path", NS)) == 2


def test_single_named_groups_still_have_ids_during_the_next_edit():
    body = (
        "<g id='A'><circle cx='10' cy='10' r='5'/></g><g id='B'><circle cx='50' cy='10' r='5'/></g>"
    )
    objs = land(body)
    assert [groups(o) for o in objs] == [["A"], ["B"]]
    draft = svgrevise.write(objs, PAGE)
    assert [g.get("id") for g in ET.fromstring(draft).iter("g")] == ["A", "B"]


def test_only_the_authored_groups_survive_not_anonymous_or_excess_wrappers():
    named = "<g id='Shell'><g id='Wall'><g id='Unit'><g id='Core'><g id='Site'><circle cx='30' cy='30' r='3'/></g></g></g></g></g>"
    (o,) = land("<g><g>" + named + "</g></g>")
    assert groups(o) == ["Shell", "Wall", "Unit", "Site"]
    (unnamed,) = land("<g><g><circle cx='20' cy='20' r='2'/></g></g>")
    assert "groupId" not in unnamed


def test_regular_paste_does_not_gain_the_drawing_workflows_wrapper_groups():
    imported = svgimport.import_svg(svg(CELL))
    assert "group_names" not in imported and "item_names" not in imported
    outer, inner, label = imported["objects"]
    assert "groupId" not in outer
    assert inner["groupId"] == label["groupId"]
    assert all("groupPath" not in obj for obj in imported["objects"])


def test_visible_gradient_is_not_mistaken_for_paper_even_if_the_first_stop_is_white(export):
    root = export(SHADE, REPEAT)
    gradient = root.find(".//s:linearGradient", NS)
    assert gradient is not None
    assert len(gradient.findall("s:stop", NS)) == 2
    assert (
        sum(p.get("fill") == f"url(#{gradient.get('id')})" for p in root.findall(".//s:path", NS))
        == 1
    )


@pytest.mark.parametrize("attr", ["x='3'", "y='4'", "rx='3'", "fill-opacity='.8'", "id='Foil'"])
def test_nearly_white_and_named_overlays_are_not_discarded(attr):
    rect = BACK.replace("<rect ", f"<rect {attr} ")
    got = land(rect, REPEAT)
    assert len(got) == 4 and got[0]["type"] == "shape"


def test_only_an_opaque_full_page_unnamed_white_bottom_rect_is_redundant():
    bottom = land(BACK, REPEAT)
    top = land(REPEAT, BACK)
    named = land(f"<g id='Substrate'>{BACK}</g>", REPEAT)
    small = land(BACK.replace("180", "178"), REPEAT)
    assert len(bottom) == 3
    assert len(top) == len(named) == len(small) == 4
    assert groups(named[0]) == ["Substrate"]
    assert top[-1]["fill"] == "#ffffff"


def test_an_illustrator_path_actually_has_few_anchors_after_export(export):
    def wave(t):
        return f"{10 + 145 * t:.5f} {48 + 14 * math.sin(2 * math.tau * t):.5f}"

    d = "M" + "L".join(wave(i / 200) for i in range(201))
    root = export(f"<path id='Envelope' stroke='#468' fill='none' d='{d}'/>")
    path = one(root, "Envelope")
    verbs = re.findall("[MLCQZ]", path.get("d"))
    assert verbs[0] == "M" and "C" in verbs
    assert 5 <= len(verbs) <= 16
    assert "Z" not in verbs


def test_a_primitive_inside_an_anonymous_wrapper_keeps_the_outer_group():
    got = land(f"<g id='Film'><g>{BACK}<circle r='4' cx='38' cy='55'/></g></g>", REPEAT)
    assert len(got) == 5
    assert groups(got[0]) == ["Film"]


def test_unique_group_numbers_skip_existing_natural_names():
    groups_in = ("Layer", "Layer_2", "Layer_", "Layer__", "Layer_3")
    got = land(
        *(
            f"<g id='{name}'><circle r='4' cx='{10 * i + 8}' cy='40'/></g>"
            for i, name in enumerate(groups_in)
        )
    )
    assert [groups(o) for o in got] == [
        ["Layer"],
        ["Layer 2"],
        ["Layer 3"],
        ["Layer 4"],
        ["Layer 3 2"],
    ]


def test_instance_and_parts_have_separate_names_in_the_layer_tree(export):
    source = (
        "<g id='Row'><use id='Active' href='#粒子' x='22' y='28'/>"
        "<use id='Rest' href='#粒子' x='31' y='28'/></g>"
    )
    root = export(source)
    for name in ("Active", "Rest"):
        branch = one(one(root, "Row"), name)
        assert len(branch.findall(".//s:path", NS)) == 2
        assert any(c.get("id", "").startswith("粒子") for c in branch)


def test_symbol_without_a_viewbox_keeps_the_name_of_each_instance(export):
    source = (
        "<defs><symbol id='Catalyst'><circle r='3' fill='#235'/>"
        "<circle r='1' fill='#eee'/></symbol></defs>"
        "<use id='Island' href='#Catalyst' x='32' y='53'/>"
        "<use href='#Catalyst' x='16' y='53'/>"
    )
    root = export(source)
    for name in ("Island", "Catalyst"):
        assert len(one(root, name).findall(".//s:path", NS)) == 2


def test_an_unnamed_link_group_remains_a_single_selection_with_its_note(export):
    body = (
        "<g data-link='7'><path d='M32 20H63' stroke='#185' stroke-width='.6'/>"
        "<text x='42' y='17' font-size='3'>diffusion</text></g>"
    )
    root = export(body)
    (transport,) = [
        g
        for g in root.iter(f"{{{SVG}}}g")
        if g.find(".//s:path", NS) is not None and g.find(".//s:text", NS) is not None
    ][-1:]
    assert transport.get("id") is None
    path, note = land(body)
    assert path["groupId"] == note["groupId"]
    # 没起名的组不代起英文名，图层树照旧写「组 · N 个对象」。
    assert "groupNames" not in path and "groupNames" not in note


def test_unnamed_groups_added_in_separate_revisions_stay_apart_and_unnamed():
    pair = "<g><circle cx='{x}' cy='100' r='3'/><circle cx='{y}' cy='100' r='3'/></g>"
    canvas = land(pair.format(x=20, y=30), "<g id='Group 1'><rect width='4' height='4'/></g>")
    marker = "<g data-g='1'>"
    edits = [
        {"old": marker, "new": pair.format(x=50, y=60) + marker},
        {"old": "</svg>", "new": pair.format(x=80, y=90) + "</svg>"},
    ]
    made = vectorplan.plan(
        {"page": PAGE, "objects": canvas}, [{"op": "edit_drawing", "passes": [edits]}]
    )
    assert made["ok"], made["errors"]
    unnamed = [o for o in made["objects"] if o.get("shape") == "ellipse"]
    assert len(unnamed) == 4  # 方案只回动过的对象
    fresh = {o["groupId"] for o in unnamed}
    assert len(fresh) == 2 and not fresh & {o["groupId"] for o in canvas}
    assert all("groupNames" not in o for o in unnamed)


def test_the_revision_draft_shows_a_text_background_without_turning_it_into_an_object():
    (label,) = land("<text x='30' y='30' font-size='4' fill='#ffffff'>ATP</text>")
    label["bg"] = "#112233"
    draft = svgrevise.write([label], PAGE)
    assert "#112233" in draft
    same = svgrevise.read(draft, draft, [label], PAGE)
    assert same["rows"] == [label] and not same["added"] and not same["removed"]
    got = svgrevise.read(draft, draft.replace("ATP", "ADP"), [label], PAGE)
    assert [o["text"] for o in got["rows"]] == ["ADP"]
    assert got["rows"][0]["bg"] == "#112233"


def test_author_grouping_is_independent_of_the_relation_review_markup():
    body = (
        "<g data-link='1'><path d='M22 32H90' stroke='#345'/>"
        "<path d='M90 30V34' stroke='#345'/></g>"
    )
    marked = land(body)
    assert marked == land(body.replace(" data-link='1'", ""))
    assert len(marked) == 2
    assert marked[0]["groupId"] == marked[1]["groupId"]


def test_a_near_black_fill_can_be_inserted_recoloured_and_moved_during_a_revision():
    old = svg("")
    new = svg("<g id='Crystals'><rect x='2' y='13' width='12' height='8' fill='#010203'/></g>")
    rows = svgrevise.read(old, new, [], PAGE)
    assert rows["added"] == 1
    assert rows["rows"][0]["groupPath"] == ["Crystals"]
    original = land("<g id='Base'><circle cx='24' cy='42' r='9' fill='#010203'/></g>")
    # 已落在画布上的手选颜色，独立于新图的配色策略。续画要保留它，不能把它当作缺省色。
    original[0]["fill"] = "#010203"
    draft = svgrevise.write(original, PAGE)
    assert "#010203" in draft
    now = svgrevise.read(draft, draft.replace("#010203", "#050505"), original, PAGE)
    assert now["changed"] == [original[0]["id"]] and now["added"] == 0
    assert now["rows"][0]["fill"] == "#050505"
    assert now["rows"][0]["id"] == original[0]["id"]
    moved = draft.replace("<g ", "<g transform='translate(3 0)' ", 1)
    (o,) = svgrevise.read(draft, moved, original, PAGE)["rows"]
    assert o["x"] == pytest.approx(original[0]["x"] + 3, abs=1e-3)
    assert groups(o) == ["Base"] and o["fill"] == "#010203"


def test_a_full_white_overlay_added_in_a_fragment_does_not_become_the_paper():
    objects = land(REPEAT)
    draft = svgrevise.write(objects, PAGE)
    amended = draft.replace("</svg>", BACK + "</svg>")
    got = svgrevise.read(draft, amended, objects, PAGE)
    assert got["added"] == 1 and got["rows"][-1]["fill"] == "#ffffff"
    assert got["rows"][:-1] == objects


def test_only_real_components_reach_the_drawing_importer_in_a_nested_revision(monkeypatch):
    seen = []
    real = svgimport.import_svg

    def observe(text, **kwargs):
        seen.append(ET.fromstring(text))
        return real(text, **kwargs)

    monkeypatch.setattr(svgimport, "import_svg", observe)
    added = svgrevise.read(
        svg(""), svg("<g id='Top'><g id='Bottom'><circle r='5' cx='20' cy='38'/></g></g>"), [], PAGE
    )
    assert added["rows"][0]["groupPath"] == ["Top", "Bottom"]
    assert not any(doc.findall(".//s:rect", NS) for doc in seen)
    assert sum(len(doc.findall("./s:g/s:g/s:circle", NS)) for doc in seen) == 1


def test_review_fragment_preserves_the_same_white_base_as_the_full_artwork():
    from tavotto.engine import svgdraw

    sheet = "<g id='Substrate'>" + BACK + "</g>"
    full = svgdraw.to_objects(svg(sheet, CELL), PAGE)
    assert full[0]["fill"] == "#ffffff"
    source, _ = svgdraw.tidy(svg(sheet), PAGE)
    (part,) = svgdraw._land_part(PAGE)(source)
    assert (part["fill"], part["w"], part["h"]) == ("#ffffff", 180, 120)


def test_rotated_white_sheet_is_a_real_element_even_when_its_local_box_fills_the_page():
    (first, *_) = land(BACK.replace("<rect ", "<rect transform='rotate(30 90 60)' "), CELL)
    assert first.get("fill") == "#ffffff"
