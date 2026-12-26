"""人手绘制的期刊插图是全产品的机理图缺省画法，风格提示不改作者数据。"""

from __future__ import annotations

import copy

import pytest

from tavotto.engine import changeplan as cp, drawhost, svgdraw, svgrevise, vectorplan

PAGE = {"w": 180, "h": 128}
CANVAS = {"page": PAGE, "objects": []}
RADIAL = (
    "<radialGradient id='pearls' cx='.28' cy='.27' r='.76'>"
    "<stop stop-color='#fffffe'/><stop offset='.4' stop-color='#42bbaa'/>"
    "<stop offset='1' stop-color='#043e47'/></radialGradient>"
)
BANDS = (
    "<linearGradient id='foil'>"
    "<stop stop-color='#63728a'/><stop offset='.19' stop-color='#f9fdfa'/>"
    "<stop offset='.48' stop-color='#737e88'/><stop offset='.77' stop-color='#f9fffc'/>"
    "<stop offset='1' stop-color='#6d7286'/></linearGradient>"
)
DOT = "<circle r='4' fill='url(#pearls)'/>"
GLINT = "<ellipse cx='-1.1' cy='-1.7' rx='1' ry='.55' fill='#fff'/>"
WARMDOT = "<circle r='4' fill='#b5654f' stroke='#744133' stroke-width='.3'/>"
BAR = "<rect x='-5' y='-2' width='10' height='4' fill='url(#foil)'/>"


def art(shape=DOT, gradient=RADIAL, n=8):
    return (
        f"<svg viewBox='0 0 180 128'><defs>{gradient}<g id='Unit'>{shape}</g></defs>"
        "<g id='Layer'>"
        + "".join(f"<use href='#Unit' x='{16 + i * 13}' y='34'/>" for i in range(n))
        + "</g><text x='22' y='59' font-size='3'>Control</text></svg>"
    )


def test_style_rule_reaches_each_model_entry_without_changing_the_brief():
    shared = svgdraw.writing_rules(PAGE)
    assert "每张图" in shared
    assert "克制的渐变与高光" not in shared
    assert shared == drawhost.guide(CANVAS)["writing_rules"]
    for text in (
        svgdraw.offer_block(PAGE),
        svgdraw.offer_block(PAGE, sure=True),
        svgdraw.revise_system(PAGE),
        svgdraw.revise_parts_system(PAGE),
        svgrevise.system(PAGE),
    ):
        assert shared in text
        assert "学科" in text and "用户" in text and "线描" in text and "雅致" in text
    assert "同一光向" in svgdraw.revise_prompt(art(), "画出断面", [], False)
    assert "不换风格" in svgrevise.system(PAGE)


@pytest.mark.parametrize("w", [42, 85, 178, 300])
def test_art_direction_applies_at_every_page_width(w):
    rules = svgdraw.writing_rules({"w": w, "h": 130})
    assert f"viewBox='0 0 {w} 130'" in rules
    assert "每张图" in rules and "接触" in rules and "线宽" in rules


def feedback(svg):
    from tavotto.engine import drawstyle

    objects = svgdraw.to_objects(svg, PAGE)
    original = copy.deepcopy(objects)
    found = drawstyle.feedback(objects)
    assert objects == original
    return found


@pytest.mark.parametrize(
    ("svg", "signal"),
    [
        (art(WARMDOT + GLINT, ""), "白色"),
        (art(BAR, BANDS), "条带"),
        (art(DOT + GLINT), "白色"),
    ],
)
def test_repeated_highlights_have_actionable_evidence(svg, signal):
    hints = feedback(svg)
    assert any(signal in s and "8" in s for s in hints)
    assert all("用户" in s and "AI" not in s for s in hints)
    assert len(hints) == 1


@pytest.mark.parametrize(
    "svg",
    [
        art(WARMDOT, ""),
        art(),  # 同一光向的球面明暗表达体积，不提示
        art(DOT, RADIAL.replace("cx='.28' cy='.27'", "cx='.5' cy='.5'")),
        art(DOT, RADIAL.replace("#fffffe", "#447281")),
        art(DOT, RADIAL.replace("stop-color='#fffffe'", "stop-color='#fffffe' stop-opacity='.1'")),
        art(DOT, RADIAL, 1),
        art(BAR, BANDS, 1),
        art(BAR, BANDS.replace("#f9fdfa", "#ff0000").replace("#f9fffc", "#ff0000")),
        art(BAR, BANDS.replace("offset='.77'", "offset='.48'")),
        art(WARMDOT + GLINT.replace("cx='-1.1'", "cx='-4.6'"), ""),
        art(WARMDOT + GLINT.replace("cx='-1.1' cy='-1.7'", "cx='0' cy='0'"), ""),
        art(WARMDOT + GLINT.replace("fill='#fff'", "fill='#ffe0a9'"), ""),
        art(GLINT + WARMDOT, ""),
        art(GLINT, ""),
    ],
)
def test_material_encoding_and_isolated_highlights_are_not_overruled(svg):
    assert feedback(svg) == []


def test_hidden_or_locked_elements_are_not_style_tasks():
    from tavotto.engine import drawstyle

    many = svgdraw.to_objects(art(), PAGE)
    for prop in ["hidden", "locked"]:
        assert drawstyle.feedback([{**o, prop: True} for o in many]) == []


def test_styles_do_not_cross_instance_boundaries():
    from tavotto.engine import drawstyle

    objs = svgdraw.to_objects(art(WARMDOT + GLINT, ""), PAGE)
    for i, obj in enumerate(objs):
        obj["groupId"] = f"g{i}"
        obj["groupPath"] = [f"g{i}"]
    assert not drawstyle.feedback(objs)


def test_review_can_see_polish_but_cannot_trade_it_for_a_clipped_label(monkeypatch):
    inputs = []
    glossy = art(WARMDOT + GLINT, "")
    op = {"op": "draw_svg", "svg": glossy}
    first = {"ops": [op], "unhandled": [], "drawing": {"svg": glossy}}

    def ask(system, user, validate, selection, **kw):
        inputs.append(user)
        return validate(
            {
                "edits": [
                    {"old": GLINT, "new": ""},
                    {"old": "x='22' y='59'", "new": "x='179' y='59'"},
                ]
            }
        )

    monkeypatch.setattr(cp, "_structured", ask)
    monkeypatch.setattr(drawhost, "licensed", lambda: True)
    result = cp.revise_drawing(first["drawing"], first, "画界面", CANVAS)
    assert len(inputs) == 1 and "画法复核" in inputs[0] and "8 处圆形" in inputs[0]
    assert result is first
    assert not svgdraw.findings(svgdraw.to_objects(glossy, PAGE), PAGE)


def test_intentional_material_style_can_be_accepted_without_a_forced_repaint(monkeypatch):
    monkeypatch.setattr(drawhost, "licensed", lambda: True)
    op = {"op": "draw_svg", "svg": art()}
    first = {"ops": [op], "unhandled": [], "drawing": {"svg": art()}}
    calls = []

    def ask(system, user, validate, selection, **kw):
        calls.append(user)
        return validate({"edits": []})

    monkeypatch.setattr(cp, "_structured", ask)
    result = cp.revise_drawing(first["drawing"], first, "保留作者的光泽示意", CANVAS)
    assert result is first and len(calls) == 1
    assert "保留作者的光泽示意" in calls[0]
    plan = vectorplan.plan(CANVAS, result["ops"])
    assert sum(bool(o.get("fillGradient")) for o in plan["objects"]) == 8


def test_duplicated_sparkles_on_a_single_disc_are_not_a_series():
    assert not feedback(art(WARMDOT + GLINT * 4, "", 1))
    hints = feedback(art(WARMDOT + GLINT * 2, "", 5))
    assert len(hints) == 1 and "5 处" in hints[0]


def test_reference_and_small_manual_artwork_share_the_default_without_forcing_a_restyle():
    prompt = vectorplan.system_prompt("zh")
    reference = vectorplan.reference_block()
    assert "雅致" in prompt and "分组" in prompt and "材质" in prompt
    assert "参考图" in reference and "照搬参考图配色" in reference


def test_the_brief_states_a_design_goal_instead_of_a_ban_list():
    prompt = svgdraw.writing_rules(PAGE)
    for goal in ("严谨", "雅致", "主次", "同一光向", "渐变", "饱和度适中", "不为装饰反复堆"):
        assert goal in prompt
    assert "都不用" not in prompt and "投影" not in prompt
    assert "已有" in prompt


def test_revision_only_reviews_the_material_of_added_or_repainted_objects():
    from tavotto.engine import drawstyle

    objects = svgdraw.to_objects(art(WARMDOT + GLINT, ""), PAGE)
    shifted = [{**o, "x": o["x"] + 4} for o in objects]
    assert drawstyle.changed_feedback(objects, shifted) == []
    cues = drawstyle.changed_feedback([], objects)
    assert "8 处圆形" in cues[0] and "本轮" in cues[0]
    locked = [{**o, "locked": True} for o in objects]
    assert drawstyle.changed_feedback([], locked) == []


def test_revision_of_one_part_leaves_existing_highlights_alone(monkeypatch):
    monkeypatch.setattr(drawhost, "licensed", lambda: True)
    plan = vectorplan.plan(CANVAS, [{"op": "draw_svg", "svg": art()}])
    canvas = {**CANVAS, "objects": plan["objects"]}
    original = copy.deepcopy(canvas)
    answers = [{"edits": [{"old": ">Control<", "new": ">Reference<"}]}, {"edits": []}]
    asked = []

    def ask(system, user, validate, selection, **kw):
        asked.append(user)
        return validate(answers.pop(0))

    monkeypatch.setattr(cp, "_structured", ask)
    first = cp.ask_vector_edits("只改对照标题", canvas, draw=True)
    assert cp.look_again(first, "只改对照标题", canvas) is first
    assert "画法复核" not in asked[1]
    assert original == canvas


def test_visible_new_material_is_reviewed_without_losing_the_revision(monkeypatch):
    monkeypatch.setattr(drawhost, "licensed", lambda: True)
    plan = vectorplan.plan(CANVAS, [{"op": "draw_svg", "svg": art(BAR, BANDS)}])
    canvas = {**CANVAS, "objects": plan["objects"]}
    asked = []

    def ask(system, user, validate, selection, **kw):
        asked.append(user)
        if len(asked) == 1:
            draft = user.split("<svg_now>")[1]
            old = canvas["objects"][0]["fillGradient"]["stops"][0]["color"]
            assert old in draft and old != "#112233"
            return validate({"edits": [{"old": old, "new": "#112233"}]})
        return validate({"edits": []})

    monkeypatch.setattr(cp, "_structured", ask)
    first = cp.ask_vector_edits("调整阴影颜色", canvas, draw=True)
    assert cp.look_again(first, "调整阴影颜色", canvas) is first
    assert len(asked) == 2 and "画法复核" in asked[1]


def _marks(body, defs=""):
    return f"<svg viewBox='0 0 180 128'><defs>{defs}</defs>{body}</svg>"


FADE = (
    "<linearGradient id='g'><stop stop-color='#4fc3ff'/>"
    "<stop offset='1' stop-color='#0050e0'/></linearGradient>"
)
GLOW = (
    "<radialGradient id='h'><stop stop-color='#ffee00' stop-opacity='.8'/>"
    "<stop offset='1' stop-color='#ffee00' stop-opacity='0'/></radialGradient>"
)
CARDS = "".join(
    f"<rect x='{x + 1}' y='21' width='44' height='70' fill='#000' fill-opacity='.18'/>"
    f"<rect x='{x}' y='20' width='44' height='70' fill='url(#g)'/>"
    f"<circle cx='{x + 22}' cy='55' r='18' fill='url(#h)'/>"
    for x in (12, 68, 124)
)


def test_stacked_shadows_are_named_but_shading_and_tinted_grounds_are_not():
    backdrop = "<rect x='2' y='2' width='176' height='106' fill='url(#g)'/>"
    (cue,) = feedback(_marks(backdrop + CARDS, FADE + GLOW))
    assert "3 处错开的半透明投影" in cue
    assert "渐变" not in cue and "光晕" not in cue
    assert (
        feedback(
            _marks(backdrop + CARDS.replace("fill-opacity='.18'", "fill-opacity='1'"), FADE + GLOW)
        )
        == []
    )


def test_one_line_width_everywhere_is_named_and_two_widths_are_not():
    def rows(widths):
        return _marks(
            "".join(
                f"<path d='M10 {10 + 8 * i}H{40 + 7 * i}' stroke='#222' stroke-width='{w}'/>"
                for i, w in enumerate(widths)
            )
        )

    assert "只有一种线宽" in feedback(rows([0.5] * 9))[0]
    assert feedback(rows([0.5] * 7)) == []
    assert feedback(rows([0.5] * 8 + [0.25])) == []


def test_meaningful_gradients_and_plain_shapes_are_not_reported():
    bar = "<rect x='40' y='100' width='100' height='6' fill='url(#g)'/>"
    field = "<rect x='10' y='10' width='50' height='40' fill='url(#g)'/>"
    cloud = "<circle cx='120' cy='40' r='20' fill='url(#h)'/>"
    pale = "".join(
        f"<rect x='{x}' y='60' width='30' height='20' fill='#e8f1fa'/>" for x in (10, 50, 90)
    )
    assert feedback(_marks(bar + field + cloud + pale, FADE + GLOW)) == []
    assert feedback(_marks(bar + bar.replace("y='100'", "y='112'"), FADE)) == []


def test_the_prompts_ask_for_steps_told_apart_by_shape_and_place():
    assert "不套一排一样的框" in svgdraw.writing_rules(PAGE)
