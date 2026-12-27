"""新图中只有两点直线的排线、刻纹和电荷符号只需要描边。"""

from __future__ import annotations

from copy import deepcopy

import pytest

from tavotto.engine import drawclean, drawlinks, pathquality, svgdraw, vectorplan

PAGE = {"w": 120, "h": 80}
PLUS = "M20 23H24M22 21V25"
HATCH = "M55 25L57 23M56 26L58 24M57 27L59 25"
INK = "#324857"


def pattern(d=PLUS, extra=""):
    return (
        "<svg viewBox='0 0 120 80'><g id='Charge' fill='#b8cccf' fill-opacity='.75'>"
        f"<path d='{d}' stroke='{INK}' stroke-width='.45' stroke-linecap='round' {extra}/>"
        "</g></svg>"
    )


@pytest.mark.parametrize("data", [PLUS, HATCH])
def test_no_phantom_fill_when_stretching_a_symbol_on_a_fresh_sheet(data):
    source = pattern(data)
    (authored,) = svgdraw.to_objects(source, PAGE)
    (drawn,) = svgdraw.drawn_objects(source, PAGE)
    assert authored["fill"] and authored["fillOpacity"] == 0.75
    assert "filled_but_open" in [i["code"] for i in pathquality.check_path(authored)["issues"]]
    assert not drawn.get("fill") and "fillOpacity" not in drawn
    assert drawn["groupPath"] == ["Charge"]
    assert drawn["color"] == INK and drawn["lineCap"] == "round"
    assert drawn["subpaths"] == authored["subpaths"]
    assert not pathquality.check_path(drawn)["issues"]
    (actual,) = vectorplan.plan({"page": PAGE, "objects": []}, [{"op": "draw_svg", "svg": source}])[
        "objects"
    ]
    assert actual["type"] == "path" and not actual.get("fill")
    assert actual["subpaths"] == drawn["subpaths"]


def test_transformed_positive_and_negative_signs_are_still_separate_objects():
    body = (
        "<svg viewBox='0 0 120 80'><defs><g id='Charge'>"
        f"<path d='{PLUS}' stroke='#344e57' stroke-width='.5'/>"
        "</g></defs><g id='Surface'><use href='#Charge' x='12' y='5'/>"
        "<use href='#Charge' transform='translate(65 0) rotate(25 22 23)'/></g></svg>"
    )
    a, b = svgdraw.drawn_objects(body, PAGE)
    assert a["groupPath"] != b["groupPath"] and a["groupPath"][0] == b["groupPath"][0]
    for obj in (a, b):
        assert len(obj["subpaths"]) == 2 and not obj.get("fill")
        assert sum(len(s["nodes"]) for s in obj["subpaths"]) == 4


@pytest.mark.parametrize("what", ["cubic", "closed", "corner", "zero", "curve-start", "curve-end"])
def test_never_overwrite_a_real_or_uncertain_filled_contour(what):
    (obj,) = svgdraw.to_objects(pattern(), PAGE)
    shape = obj["subpaths"][1]
    a, b = shape["nodes"]
    if what == "closed":
        shape["closed"] = True
    elif what == "corner":
        shape["nodes"].append({"p": [0, 0.75]})
    elif what == "zero":
        b["p"] = a["p"]
    else:
        if what != "curve-end":
            a["out"] = [0.500001, 0.35]
        if what != "curve-start":
            b["in"] = [0.499999, 0.65]
    before = deepcopy(obj)
    assert drawclean.fresh_stroke(obj) is obj
    assert obj == before and obj["fill"]


def test_a_curved_two_node_leaf_can_have_area_despite_having_no_close_command():
    leaf = "M20 23C21 17 23 17 24 23M22 21V25"
    objects = svgdraw.drawn_objects(pattern(leaf), PAGE)
    assert any(o.get("fill") for o in objects)


@pytest.mark.parametrize(
    "more",
    [
        {"stroke": False},
        {"strokePt": 0},
        {"strokeOpacity": 0},
        {"opacity": 0},
        {"fillGradient": {"type": "linear"}},
        {"clipMask": True},
    ],
)
def test_stroke_cleanup_is_not_a_general_colour_or_visibility_rewrite(more):
    (obj,) = svgdraw.to_objects(pattern(), PAGE)
    obj.update(more)
    assert drawclean.fresh_stroke(obj) is obj


def test_line_texture_is_not_a_solid_electrode_in_a_direction_check():
    (mark,) = svgdraw.to_objects(pattern(), PAGE)
    assert drawlinks._boxes([mark]) is None
    circle = {"type": "shape", "shape": "ellipse", "x": 50, "y": 25, "w": 6, "h": 6}
    bounds = drawlinks._boxes([mark, circle])
    assert bounds["body"] == [(50, 25, 56, 31)] and len(bounds["all"]) == 2


def test_cleanup_is_non_mutating_repeatable_and_preserves_transforms_and_dashes():
    (obj,) = svgdraw.to_objects(pattern(), PAGE)
    obj.update(dashPattern=[0.45, 0.8], rotationDeg=33, strokeOpacity=0.75)
    first = deepcopy(obj)
    got = drawclean.fresh_stroke(obj)
    assert got is not obj and obj == first
    assert drawclean.fresh_stroke(got) is got
    assert got["subpaths"] is obj["subpaths"]
    assert {k: v for k, v in got.items() if k != "fill"} == {
        k: v for k, v in first.items() if k not in ("fill", "fillOpacity")
    }
