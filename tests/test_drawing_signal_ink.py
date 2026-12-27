"""按最终画板上的层序、位置和端型检验连接。检查前后应得到同一份可编辑稿。"""

from __future__ import annotations

from copy import deepcopy

import pytest

from tavotto.engine import drawink, svgdraw, vectorgeom

PAGE = {"w": 120, "h": 80}
GREEN = "#365e5b"
WALL = "#344e57"
PALE = "#cce2dc"


def panel(color=WALL, x=6, y=3, w=108, h=71, attrs=""):
    return f"<rect x='{x}' y='{y}' width='{w}' height='{h}' fill='{color}' {attrs}/>"


def directed(ink=GREEN, name="Ion_transport", path="M25 40H93", head=True):
    tip = f"<path d='M93 39.15L95 40L93 40.85Z' fill='{ink}'/>" if head else ""
    return (
        f"<g id='{name}'><path d='{path}' stroke='{ink}' fill='none' stroke-width='.5'/>{tip}</g>"
    )


def land(*body):
    text = f"<svg viewBox='0 0 120 80'>{''.join(body)}</svg>"
    return svgdraw.to_objects(text, PAGE)


def one(*body):
    objects = land(*body)
    (obj,) = [o for o in objects if o.get("headEnd") == "triangle"]
    return obj


def issues(objs, most=12):
    copy = deepcopy(objs)
    result = svgdraw.findings(objs, PAGE, most=most)
    assert copy == objs
    return result


def check(*body):
    return "\n".join(issues(land(*body)))


def test_the_pore_is_the_backdrop_not_the_page_or_the_back_of_the_cell():
    pore = "<path d='M12 30Q65 17 102 27L102 50Q50 56 12 50Z' fill='{}'/>"
    assert one(directed())["type"] == "arrow"
    warnings = issues(land(panel(PALE), pore.format(WALL), directed()))
    assert len(warnings) == 1
    assert "Ion transport" in warnings[0] and "对比" in warnings[0]
    assert "箭头" in warnings[0]
    assert not check(panel(), pore.format(PALE), directed())
    assert not check(panel(), pore.format(WALL), directed(PALE))


def test_only_the_head_blends_into_the_opaque_body():
    # 明暗横跨界面。光看整根线的颜色或中心会漏掉箭头尖。
    warning = check(panel(x=92, w=10), directed())
    assert "箭头" in warning and "对比" in warning
    assert "杆" not in warning


def test_only_the_shaft_is_faint():
    alert = check(panel(x=24, w=68), directed())
    assert "杆" in alert and "对比" in alert


def test_the_head_is_covered_after_paint_not_low_contrast():
    warning = check(directed(), panel(PALE, x=92, w=10))
    assert "遮住" in warning and "对比" not in warning
    assert not check(panel(PALE, x=92, w=10), directed())


@pytest.mark.parametrize("which", ["Start", "End"])
@pytest.mark.parametrize("kind", ["triangle", "stealth", "open", "bar"])
def test_one_end_only_with_distinct_sizes_and_rotation(which, kind):
    obj = one(directed())
    obj.update(headStart=kind, headEnd=kind, headSizeStart="large", rotationDeg=90)
    # 旋转轴是 (60, 40)。箭头沿页面 y 轴，从 5 到 75。
    top = 1 if which == "Start" else 69
    (warning,) = issues(land(panel(x=51, y=top, w=18, h=10)) + [obj])
    assert ("起点" if which == "Start" else "终点") in warning
    assert ("端横线" if kind == "bar" else "箭头") in warning
    assert "对比" in warning


def test_curve_controls_define_the_tangent_and_not_the_line_between_tips():
    obj = one(directed(path="M25 40C35 12 57 40 93 40"))
    assert obj["type"] == "path"
    assert "对比" in issues(land(panel(x=92, w=10)) + [obj])[0]
    assert not issues(land(panel(x=92, y=22, w=10, h=10)) + [obj])


@pytest.mark.parametrize("style", [{"headStart": "triangle", "headEnd": "none"}, {"head": "both"}])
def test_start_heads_and_native_legacy_two_tipped_arrows(style):
    obj = one(directed())
    for field in ("headStart", "headEnd"):
        del obj[field]
    obj.update(style)
    (warning,) = issues(land(panel(x=20, w=11)) + [obj])
    assert "起点" in warning


@pytest.mark.parametrize("opacity", [0, 0.08, 0.56, 0.999])
def test_translucent_shield_has_no_definite_backdrop_or_occlusion(opacity):
    layer = panel(attrs=f"fill-opacity='{opacity}'")
    assert not check(layer, directed())
    assert not check(directed(), layer)


def test_ignore_plain_hatching_highlights_dots_and_invisible_objects():
    assert not check(panel(), directed(head=False))
    for changes in (
        {"opacity": 0},
        {"hidden": True},
        {"strokeOpacity": 0},
        {"headEnd": "dot"},
        {"headEnd": "diamond"},
    ):
        assert not issues(land(panel()) + [{**one(directed()), **changes}])


def test_arrows_in_the_hole_must_not_be_measured_on_the_surround():
    rings = "<path fill='#344e57' fill-rule='evenodd' d='M1 1H119V79H1Z M20 30H108V50H20Z'/>"
    assert not check(rings, directed())


def test_ellipse_corner_is_not_an_opaque_square_or_a_hidden_head():
    disc = "<ellipse cx='84' cy='30' rx='12' ry='11' fill='#344e57'/>"
    assert not check(disc, directed())
    assert not check(directed(), disc)


def test_known_uniform_gradient_range_can_be_checked_but_not_a_mixed_gradient():
    def gradient(last):
        return (
            "<defs><linearGradient id='shade'><stop offset='0' stop-color='#334451'/>"
            f"<stop offset='1' stop-color='{last}'/></linearGradient></defs>" + panel("url(#shade)")
        )

    assert "对比" in check(gradient("#3e5558"), directed())
    assert not check(gradient("#f1fcff"), directed())


def test_white_ink_on_paper_but_not_in_a_dark_inset():
    assert "对比" in check(directed("#ffffff"))
    assert not check(panel(), directed("#ffffff"))
    assert not issues([{"type": "figure"}, *land(directed("#ffffff"))])


def test_faintness_is_measured_after_restauration_of_a_stroke_not_from_its_rgb_alone():
    obj = one(directed("#182835"))
    assert not issues([obj])
    obj["strokeOpacity"] = 0.11
    assert "对比" in issues([obj])[0]
    assert not issues(land(panel()) + [{**obj, "color": "#ffffff", "strokeOpacity": 0.9}])


def test_count_stays_bounded_and_the_position_can_locate_an_unnamed_step():
    obj = one(directed(PALE))
    for key in ("name", "groupId", "groupNames", "groupPath"):
        obj.pop(key, None)
    arrows = [{**obj, "id": f"a{i}", "y": i * 4 + 2} for i in range(18)]
    assert not issues(arrows, 0)
    assert len(issues(arrows, 3)) == 3
    assert "mm" in issues(arrows, 1)[0]


def test_one_partly_obscured_shaft_or_one_hairline_crossing_do_not_decide_the_whole_step():
    assert not check(panel(x=47, w=20), directed())
    assert not check(directed(), panel(x=47, w=20))
    assert not check(directed(), "<path d='M93.4 15V55' stroke='#000' stroke-width='.32'/>")


def test_dash_expansion_is_never_required_for_testing_heads(monkeypatch):
    def unexpected(*args, **kwargs):
        pytest.fail("Do not expand dash trains while reviewing a drawing")

    monkeypatch.setattr(vectorgeom, "dash_subpaths", unexpected)
    obj = {**one(directed()), "dashPattern": [0.4, 0.3]}
    warning = issues(land(panel()) + [obj])[0]
    assert "箭头" in warning and "对比" in warning
    assert not issues(land(panel(x=24, w=68)) + [obj])


def test_text_review_and_geometry_review_share_the_same_cap():
    figs = land(panel(), directed(), "<text x='6' y='77' font-size='1.5'>H</text>")
    assert len(issues(figs, 1)) == 1
    both = issues(figs, 2)
    assert len(both) == 2 and "H" in both[0] and "箭头" in both[1]


def test_no_targets_means_no_extra_stroke_work(monkeypatch):
    def unexpected(*args, **kwargs):
        pytest.fail("Decorative non-directional strokes are not arrow probes")

    monkeypatch.setattr(vectorgeom, "stroke_parts", unexpected)
    assert drawink.LOW_CONTRAST > 1
    assert not check(panel(), directed(head=False))


def test_hidden_clipping_stencil_is_not_a_uniform_backing_or_a_visible_target():
    # 把一块暗底裁进左上角，右侧箭头背后不是整页暗色。
    mask = {
        **land(panel(x=1, y=1, w=8, h=8))[0],
        "groupId": "ink",
        "clipMask": True,
        "hidden": True,
    }
    body = {**land(panel())[0], "groupPath": ["ink", "sub"], "groupId": "sub"}
    assert not issues([mask, body, one(directed())])
    assert not issues(
        [body, mask, {**one(directed()), "groupPath": ["ink", "sub"], "groupId": "sub"}]
    )
    assert issues([mask, body, *land(panel(), directed())])


def test_mixed_media_between_the_old_dark_sheet_and_the_line_is_not_ignored():
    dark = land(panel())
    media = {"type": "figure"}
    arrow = one(directed())
    assert not issues([*dark, media, arrow])
    assert not issues([*dark, arrow, media])
    assert issues([media, *dark, arrow])


def test_matte_backing_does_not_override_translucent_material_or_existing_type():
    dark = land(panel())
    upper = land(panel(PALE, attrs="fill-opacity='0.85'"))
    assert not issues([*dark, *upper, one(directed())])
    assert not issues([*dark, {**upper[0], "fillOpacity": 0, "stroke": False}, one(directed(PALE))])


def test_a_faint_bar_is_not_covered_by_the_same_diagnosis_as_a_visible_control():
    obj = {**one(directed()), "headEnd": "bar", "headStart": "triangle"}
    assert "终点端横线" in issues(land(panel(x=93, w=7)) + [obj])[0]
    assert "起点箭头" in issues(land(panel(x=18, w=11)) + [obj])[0]


def test_a_cluster_uses_the_same_review_after_translation_and_mirroring():
    for transform in ["translate(4 0)", "translate(120 0) scale(-1 1)", "rotate(180 60 40)"]:
        draft = f"<g transform='{transform}'>{panel(x=92, w=10)}{directed()}</g>"
        alert = check(draft)
        assert "箭头" in alert and "对比" in alert, transform


def test_a_translucent_ink_is_not_measured_on_one_arbitrary_gradient_stop():
    colors = (
        "<defs><linearGradient id='f'><stop stop-color='#334352'/>"
        "<stop offset='1' stop-color='#eef9fa'/></linearGradient></defs>"
    )
    assert not issues(land(colors, panel("url(#f)")) + [{**one(directed()), "opacity": 0.5}])


def test_a_hidden_fill_does_not_replace_the_surface_underneath():
    dark = land(panel())
    arrow = one(directed())
    for changes in ({"hidden": True}, {"opacity": 0}, {"fillOpacity": 0}):
        assert "对比" in issues([*dark, {**land(panel(PALE))[0], **changes}, arrow])[0]


def test_a_distant_image_cannot_mask_an_arrow_lost_on_the_white_page():
    graphic = {"type": "figure", "x": 2, "y": 1, "w": 12, "h": 15}
    paper = one(directed("#eeeeee"))
    assert "对比" in issues([graphic, paper])[0]
    assert not issues([{**graphic, "x": 86, "y": 37, "w": 15}, paper])


def test_corner_of_a_neighboring_head_is_not_assumed_to_be_paper():
    white = one(directed("#ffffff"))
    # 另一根杆在右边，只有它的宽箭头左翼落进取样框。底色不再是纯白。
    neighbor = {
        **one(directed()),
        "rotationDeg": 90,
        "x": 61.4,
        "y": 6.5,
        "strokePt": 4.5,
        "headSizeEnd": "large",
    }
    assert not any("终点" in warning for warning in issues([neighbor, white]))
    assert "终点" in issues([{**neighbor, "x": 72}, white])[0]


def test_mixed_tip_geometry_consumes_its_own_fills_on_every_subpath():
    curve = one(directed(path="M25 40C35 12 57 40 93 40"))
    curve.update(headStart="dot", headEnd="bar")
    lower = deepcopy(curve["subpaths"][0])
    for node in lower["nodes"]:
        for k in ("p", "in", "out"):
            if k in node:
                node[k] = (node[k][0], node[k][1] + 10 / curve["h"])
    curve["subpaths"].append(lower)
    before = issues(land(panel(x=90, y=46, w=9, h=8)) + [curve])
    assert len(before) == 1 and "50.0" in before[0] and "终点端横线" in before[0]


def test_transparent_crossing_does_not_make_the_white_background_certain():
    # 极淡的线对文字可作底纹，但仍然不能据此断定同一处箭头的底色。
    path = "<path d='M93.7 36V44' stroke='#222' stroke-opacity='.3' stroke-width='2'/>"
    result = check(path, directed("#dedede"))
    assert "终点" not in result


def test_existing_connection_with_implicit_endpoints_uses_native_canvas_defaults():
    line = one(directed())
    line.pop("start")
    line.update(x=38, y=10, w=55, h=30, end={"rx": 1.0, "ry": 1.0})
    # 起点缺省为 (0,0)。终点为 (1,1) 的连接经过取样框，有线相交，不能确定纯白底。
    assert "终点" not in "\n".join(issues([line, one(directed("#ffffff"))]))
    assert "终点" in "\n".join(issues([{**line, "y": 2}, one(directed("#ffffff"))]))


#: 4 mm 的描边
THICK = 4 / 25.4 * 72
BLACK = "#000000"


def white_tip(x):
    """尖朝右、占 x…x+0.8 mm 的白箭头头，线杆短到不取样。"""
    return land(
        f"<path d='M{x - 1} 40H{x}' stroke='#ffffff' stroke-width='.3' fill='none'/>",
        f"<path d='M{x} 39.6L{x + 0.8} 40L{x} 40.4Z' fill='#ffffff'/>",
    )


def framed(kind, align, **extra):
    """左界 94 mm 的白底黑边框：原生形状，或同样大小的闭合路径。"""
    box = {"id": "frame", "x": 94, "y": 30, "w": 20, "h": 20}
    look = {"color": BLACK, "fill": "#ffffff", "strokePt": THICK, **extra}
    if align:
        look["strokeAlign"] = align
    if kind == "rect":
        return {**box, "type": "shape", "shape": "rect", **look}
    nodes = [{"p": [0, 0]}, {"p": [1, 0]}, {"p": [1, 1]}, {"p": [0, 1]}]
    return {**box, "type": "path", "subpaths": [{"closed": True, "nodes": nodes}], **look}


# 黑边在页面上占的横向范围：形状缺省画在框里，路径缺省骑在边上。
@pytest.mark.parametrize(
    "kind,align,band",
    [
        ("rect", "outside", (90, 94)),
        ("rect", "center", (92, 96)),
        ("rect", "inside", (94, 98)),
        ("rect", None, (94, 98)),
        ("path", "outside", (90, 94)),
        ("path", None, (92, 96)),
        ("path", "inside", (94, 98)),
    ],
)
def test_a_thick_border_is_the_backdrop_wherever_it_is_actually_painted(kind, align, band):
    frame = framed(kind, align)
    for x in (band[0] + 0.2, band[1] - 1.0):
        assert not issues([frame, *white_tip(x)]), (x, "白箭头落在黑边上，看得清")
    # 阴性对照：黑边左侧的白纸上照报。
    assert "对比度" in "".join(issues([frame, *white_tip(band[0] - 2)]))


@pytest.mark.parametrize("clipped", [False, True])
def test_an_outside_border_that_is_not_certain_is_not_read_as_paper(clipped):
    """剪切组里的框说不准：它的外描边够到的地方也不能当白纸。"""
    frame = framed("rect", "outside", groupId="g")
    mask = {"id": "m", "type": "shape", "shape": "rect", "x": 0, "y": 0, "w": 120, "h": 80}
    mask |= {"groupId": "g", "clipMask": True}
    head = white_tip(90.2)
    assert not issues([frame, *([mask] if clipped else []), *head])


@pytest.mark.parametrize("turn", [0, 90, 180])
def test_the_outside_border_follows_rotation(turn):
    frame = framed("rect", "outside", rotationDeg=turn)
    assert not issues([frame, *white_tip(90.2)])


def test_a_stroke_scaled_by_the_source_is_the_backdrop_at_its_landed_width():
    scaled = "<rect transform='scale(2)' x='47' y='15' width='10' height='10' fill='#ffffff' stroke='#000000' stroke-width='2'/>"
    assert not issues([*land(scaled), *white_tip(92.2)])
