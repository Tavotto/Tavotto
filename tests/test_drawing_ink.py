"""用落地后的方向、实际文字和前后遮挡核对，测不准的背景不报对比度。"""

from __future__ import annotations

import copy

import pytest

from tavotto.engine import scenecurves, svgdraw

PAGE = {"w": 90, "h": 60}
LINE = "<path d='M20 29H70' stroke='#012' stroke-width='.5' fill='none'/>"
CIRCLE = "<circle cx='45' cy='29' r='8' fill='#25334f'/>"
PAPER = "<rect x='20' y='18' width='50' height='24' fill='#fff'/>"


def text(label="Ion", x=45, y=30, deg=0, color="#000", align="middle"):
    return (
        f"<text x='{x}' y='{y}' font-size='3' text-anchor='{align}' fill='{color}'"
        f" transform='rotate({deg} {x} {y})'>{label}</text>"
    )


def objects(*body):
    doc = f"<svg viewBox='0 0 90 60' font-family='Arial'>{''.join(body)}</svg>"
    return svgdraw.to_objects(doc, PAGE)


def issues(*body):
    return "\n".join(svgdraw.findings(objects(*body), PAGE))


@pytest.mark.parametrize("a,b", [(-90, 0), (90, -90), (20, -23), (-135, 146), (32, 32)])
def test_rotated_words_overlapping_in_their_own_directions(a, b):
    second_x = 47 if (a, b) == (90, -90) else 45
    assert "「carrier」与「charge」重叠" in issues(
        text("carrier", deg=a), text("charge", x=second_x, deg=b)
    )


@pytest.mark.parametrize("angle", [45, -45, 90, -90, 180])
def test_text_crossing_the_page_edge_is_not_ignored_when_turned(angle):
    assert "超出页面" in issues(text("Mitochondrion", x=2, y=2, deg=angle))
    assert "超出页面" not in issues(text("Mitochondrion", deg=angle))


def test_close_parallel_rotated_labels_have_overlapping_aabbs_but_separate_ink():
    assert not issues(text("fast capture", deg=45), text("slow capture", y=36, deg=45))


def test_a_vertical_word_can_fit_the_page_where_its_unrotated_box_does_not():
    assert not issues(text("Polymer", x=4, y=12, deg=90))


def test_a_wide_box_from_an_existing_canvas_is_not_a_wide_word():
    label, other = objects(text("A", x=5, align="start"), text("B", x=40))
    label["w"] = 60
    assert svgdraw.findings([label, other], PAGE) == []


def test_findings_include_shifted_script_ink_and_do_not_change_the_text():
    formula = "Ca<tspan baseline-shift='super' font-size='2'>2+</tspan>"
    (obj,) = objects(text(formula, x=50, align="start"))
    assert obj["textFormat"] == "latex"
    obj["y"] = -0.15
    assert svgdraw.findings([obj], PAGE) == []
    obj["y"] = -0.5
    before = copy.deepcopy(obj)
    assert "超出页面" in "".join(svgdraw.findings([obj], PAGE))
    assert obj == before


def test_subscript_clears_a_line_under_the_rest_of_a_word():
    formula = "O<tspan baseline-shift='sub' font-size='2'>2</tspan>"
    label = text(formula, x=45, align="start")
    assert "穿过" in issues(label, LINE.replace("M20 29H70", "M47.6 30.35H52"))
    assert "穿过" not in issues(label, LINE.replace("M20 29H70", "M42 30.65H45.9"))


def test_multiline_text_on_an_existing_canvas_uses_the_second_baseline():
    a, b = objects(text("Dark", x=8, align="start"), text("Light", x=8, y=33.75, align="start"))
    a.update(text="Dark\nFast", h=7.5, w=12)
    assert "重叠" in "".join(svgdraw.findings([a, b], PAGE))


@pytest.mark.parametrize(
    "tag",
    [
        "<line x1='20' y1='29' x2='70' y2='29' stroke='#456' opacity='.15'/>",
        "<path d='M20 29H70' fill='none' stroke='#012' stroke-opacity='.25'/>",
        "<path d='M20 29Q45 28 70 29' fill='none' stroke='#012' opacity='.4' stroke-opacity='.4'/>",
    ],
)
def test_faint_straight_and_curved_lines_are_treated_alike(tag):
    assert not issues(tag, text())


def test_a_thick_stroke_counts_even_when_its_centerline_misses_the_object_box():
    near = LINE.replace(" 29H", " 26.8H")
    assert "穿过" not in issues(near, text())
    assert "穿过" in issues(near.replace("'.5'", "'3.2'"), text())


def test_rotated_ink_uses_world_coordinates_for_occlusion():
    assert not issues(LINE, CIRCLE, text(deg=90, color="#fff"))
    assert "穿过" in issues(LINE, CIRCLE.replace("r='8'", "r='8' opacity='.2'"), text(deg=90))


def test_shield_follows_the_actual_disc_not_its_enclosing_square():
    near = "<circle cx='39' cy='23' r='6.1' fill='#fff'/>"
    assert "穿过" in issues(LINE, near, text())


def test_translucent_and_partial_shields_cannot_hide_an_entire_stroke():
    assert "穿过" in issues(LINE, PAPER.replace("fill=", "opacity='.2' fill="), text())
    assert "穿过" in issues(
        LINE, "<rect x='44.7' y='25' width='.6' height='8' fill='#fff'/>", text("Charge")
    )


def test_collisions_inside_an_even_odd_hole_are_not_suppressed():
    ring = "<path d='M25 14H65V42H25Z M35 20H55V37H35Z' fill='#fdfdfd' fill-rule='evenodd'/>"
    assert "穿过" in issues(LINE, ring, text())
    assert not issues(LINE, ring.replace("evenodd", "nonzero"), text())


@pytest.mark.parametrize("background,fg", [(PAPER, "#f2f2f2"), (CIRCLE, "#374358")])
def test_severe_contrast_loss_only_on_a_known_uniform_fill(background, fg):
    assert "对比度" in issues(background, text(color=fg))
    assert "对比度" not in issues(background, text(color="#000" if background == PAPER else "#fff"))


def test_gradient_or_mixed_background_requires_human_review():
    gradient = (
        "<defs><linearGradient id='g'><stop stop-color='#fff'/>"
        "<stop offset='1' stop-color='#000'/></linearGradient></defs>"
    )
    for unknown in (
        gradient + PAPER.replace("#fff", "url(#g)"),
        PAPER.replace("width='50'", "width='24'"),
        PAPER.replace("<rect ", "<rect opacity='.5' "),
    ):
        assert "对比度" not in issues(PAPER, unknown, text(color="#fff"))


def test_an_opaque_object_painted_later_can_erase_the_label():
    assert "遮住" in issues(text(), PAPER)
    assert "遮住" not in issues(PAPER, text())
    assert "遮住" not in issues(text(), PAPER.replace("fill=", "fill-opacity='.5' fill="))


def test_empty_hidden_or_offstage_objects_do_not_generate_extra_review_items():
    a, b = objects(text("first"), text("hidden"))
    b["hidden"] = True
    assert svgdraw.findings([a, b], PAGE) == []
    assert svgdraw.findings([], PAGE) == []
    assert svgdraw.findings([a, a, a], PAGE, most=0) == []


def test_distant_texture_curves_are_not_sampled_for_each_label(monkeypatch):
    far = "<path d='M10 8Q20 12 32 8' stroke='#123' fill='none'/>"
    stuff = objects(far, text(), text("Another", x=60))

    def unexpected(*_args, **_kwargs):
        pytest.fail("不经过任何字的曲线不应拍平")

    monkeypatch.setattr(scenecurves, "flatten", unexpected)
    assert not svgdraw.findings(stuff, PAGE)


def test_drawing_rules_describe_editable_components_and_print_legibility():
    rules = svgdraw.writing_rules(PAGE)
    assert all(s in rules for s in ("Illustrator", "锚点", "文字", "灰度", "渐变"))


def test_opposite_baselines_share_only_the_line_spacing():
    assert not issues(text("carrier", deg=90), text("charge", deg=-90))


def test_path_warning_obeys_the_cap_and_names_the_object():
    # 取一条外部画布中尚未整理的折线，检查反馈而不改它。
    obj = {
        "type": "path",
        "id": "k",
        "x": 4,
        "y": 4,
        "w": 51,
        "h": 4,
        "name": "Membrane",
        "strokePt": 1,
        "subpaths": [
            {"closed": False, "nodes": [{"p": [i / 39, (i / 39) ** 2]} for i in range(40)]}
        ],
    }
    before = copy.deepcopy(obj)
    rows = svgdraw.findings([obj], PAGE)
    assert len(rows) == 1 and "Membrane" in rows[0] and "锚点" in rows[0]
    assert svgdraw.findings([obj], PAGE, most=0) == []
    assert svgdraw.findings([{**obj, "hidden": True}], PAGE) == []
    assert obj == before


def test_white_paper_under_a_label_counts_even_if_the_blank_background_was_removed():
    full = "<rect width='90' height='60' fill='#fff'/>"
    assert "白纸" in issues(full, text(color="#fafafa"))
    assert "白纸" not in issues(full, CIRCLE, text(color="#fafafa"))
    assert "白纸" not in issues(text(color="#335577"))


def test_do_not_infer_paper_when_the_layout_contains_a_source_panel():
    panel = {"type": "panel", "x": 0, "y": 0, "w": 90, "h": 60}
    assert svgdraw.findings([panel, *objects(text(color="#fff"))], PAGE) == []


def test_mathtext_source_code_does_not_stand_in_for_the_printed_formula():
    (formula,) = objects(text(x=45))
    formula.update(w=90, x=0, textFormat="latex", text=r"$\frac{1}{T_1}$")
    (line,) = objects(LINE)
    assert svgdraw.findings([line, formula], PAGE) == []


def _gradient(kind, colors):
    stops = "".join(
        f"<stop offset='{i / (len(colors) - 1)}' stop-color='{c}'/>" for i, c in enumerate(colors)
    )
    return f"<defs><{kind} id='g'>{stops}</{kind}></defs>" + PAPER.replace("#fff", "url(#g)")


@pytest.mark.parametrize("kind", ["linearGradient", "radialGradient"])
@pytest.mark.parametrize(
    "colors,fg",
    [
        (["#fff", "#e9f1e4", "#f8f0ef"], "#fafafa"),
        (["#143252", "#001214"], "#152132"),
    ],
)
def test_label_fades_everywhere_on_a_low_contrast_gradient(kind, colors, fg):
    fill = _gradient(kind, colors)
    assert "对比度过低" in issues(fill, text("shell", color=fg))
    opposite = "#121212" if fg == "#fafafa" else "#fff"
    assert "对比度" not in issues(fill, text("shell", color=opposite))


def test_low_contrast_at_stops_does_not_prove_low_contrast_between_them():
    # 两端与字的亮度接近。中间的棕色更暗，两端的判断不能拿来推断整条渐变。
    colors = ["#ff0000", "#009500"]
    for end in colors:
        assert "对比度过低" in issues(PAPER.replace("#fff", end), text(color="#888"))
    assert "对比度" not in issues(PAPER.replace("#fff", "#804b00"), text(color="#888"))
    assert "对比度" not in issues(_gradient("linearGradient", colors), text(color="#888"))


def test_stops_with_transparency_or_multiple_layers_need_a_real_background():
    pale = _gradient("linearGradient", ["#eee", "#fff"])
    transparent = pale.replace("stop-color='#fff'", "stop-color='#fff' stop-opacity='.3'")
    assert "对比度" not in issues(transparent, text(color="#fff"))
    assert "对比度" not in issues(pale, CIRCLE, text(color="#fff"))
    assert "对比度" not in issues(pale, text("label", color="#fff"), PAPER)


@pytest.mark.parametrize(
    "tile",
    [
        "<ellipse cx='45' cy='29' rx='11' ry='8'/>",
        "<rect x='32' y='19' width='26' height='20' rx='6'/>",
    ],
)
@pytest.mark.parametrize("angle", [0, 36, 90, 165])
def test_label_in_the_center_of_a_badge_needs_no_flattening(tile, angle, monkeypatch):
    frame = tile.replace("/>", " stroke='#123' fill='#ffffff' stroke-width='.35'/>")
    stuff = objects(frame, text("Ion", deg=angle))

    def unexpected(*args, **kwargs):
        pytest.fail("文字连同描边余量完全落在内接菱形里，不必展开整圈")

    monkeypatch.setattr(scenecurves, "flatten", unexpected)
    assert not svgdraw.findings(stuff, PAGE)
    stuff[1]["color"] = "#eeeeee"
    assert "对比度" in "".join(svgdraw.findings(stuff, PAGE))


@pytest.mark.parametrize("align", ["inside", "center", "outside"])
@pytest.mark.parametrize("kind", ["ellipse", "rect"])
def test_badge_shortcut_preserves_the_actual_stroke_check(kind, align):
    from tavotto.engine import drawink

    frame = (
        "<rect x='31' y='22' width='28' height='14' stroke='#123' stroke-width='2' fill='none'/>"
    )
    badge, label = objects(frame, text())
    badge.update(shape=kind, strokeAlign=align, cornerRadius=3)
    for turn in [0, 29, 90]:
        layer = drawink._Layer(0, {**badge, "rotationDeg": turn})
        assert layer.segments
        for dy in (-7, -4, 0, 4, 7):
            for dx in (-14, -10, -3, 0, 3, 10, 14):
                for deg in (0, 42, 90):
                    line = {**label, "x": label["x"] + dx, "y": label["y"] + dy, "rotationDeg": deg}
                    (ink,) = drawink._ink(line)
                    left, top, right, bottom = ink.local
                    inset = min(0.2, (bottom - top) / 4)
                    top, bottom = top + inset, bottom - inset
                    x, y = ink.oriented[:2]
                    a, b, c, d = layer.bounds
                    if a < x < c and b < y < d:
                        top = bottom = (top + bottom) / 2
                    box = drawink._grow((left, top, right, bottom), layer.stroke)
                    assert layer.strikes(ink) == any(ink.sees(p, q, box) for p, q in layer.segments)


def test_unreadable_print_labels_are_counted_even_when_the_feedback_is_capped():
    labels = objects(
        *(
            text(f"Tag{i}", x=12 + i * 13).replace("font-size='3'", "font-size='1.7'")
            for i in range(6)
        )
    )
    labels[2]["hidden"] = True
    labels[4]["opacity"] = 0
    before = copy.deepcopy(labels)
    found = svgdraw.findings(labels, PAGE, most=2)
    assert len(found) == 2
    assert "90 × 60 mm" in found[0] and "4 处" in found[0] and "5.5 pt" in found[0]
    assert "Tag0" in found[0] and "Tag1" in found[1] and "4 处" not in found[1]
    assert len(svgdraw.findings(labels, PAGE)) == 4
    assert labels == before


def test_same_artwork_reduced_to_one_column_needs_a_new_type_layout():
    doc = (
        "<svg viewBox='0 0 180 120'><text x='10' y='50' font-size='3.2'>Charge</text>"
        "<text x='90' y='50' font-size='3.2'>Transport</text></svg>"
    )
    wide = {"w": 180, "h": 120}
    narrow = {"w": 85, "h": 85 * 2 / 3}
    assert not svgdraw.findings(svgdraw.to_objects(doc, wide), wide)
    found = svgdraw.findings(svgdraw.to_objects(doc, narrow), narrow)
    assert "85 ×" in found[0] and "2 处" in found[0]
    single = svgdraw.findings(svgdraw.to_objects(doc, narrow)[:1], narrow)
    assert len(single) == 1 and "只有" in single[0] and "处" not in single[0]
    rules = svgdraw.writing_rules(narrow)
    assert "最终栏宽" in rules and "85 mm" in rules and "单位" in rules and "限定" in rules


def test_a_text_background_is_the_ground_the_label_is_read_against():
    (label,) = objects(text(color="#ffffff"))
    assert "白纸" in "".join(svgdraw.findings([label], PAGE))
    label["bg"] = "#112233"
    assert svgdraw.findings([label], PAGE) == []
    label["color"] = "#152638"
    assert "和底色对比度过低" in "".join(svgdraw.findings([label], PAGE))


def test_a_translucent_text_background_is_mixed_with_what_is_under_it():
    (label,) = objects(text(color="#ffffff"))
    # 8 位色的后两位是底色的不透明度：盖得淡时仍是白纸底，盖得浓时不是。
    label["bg"] = "#11223320"
    assert "对比度过低" in "".join(svgdraw.findings([label], PAGE))
    label["bg"] = "#112233e0"
    assert svgdraw.findings([label], PAGE) == []
    # 整个对象半透明：字和底色一起与下面叠算。
    label.update(bg="#112233", opacity=0.15)
    assert "对比度过低" in "".join(svgdraw.findings([label], PAGE))
    label["opacity"] = 0.9
    assert svgdraw.findings([label], PAGE) == []


def test_an_opaque_text_background_hides_lines_below_it_but_not_lines_above():
    line, label = objects(LINE, text())
    assert "穿过" in "".join(svgdraw.findings([line, label], PAGE))
    label["bg"] = "#ffffff"
    assert svgdraw.findings([line, label], PAGE) == []
    assert "穿过" in "".join(svgdraw.findings([label, line], PAGE))
    label["opacity"] = 0.5
    assert "穿过" in "".join(svgdraw.findings([line, label], PAGE))


def _wrapped():
    long, other = objects(
        text("a long wrapped label of many words", x=10, y=20, align="start"),
        text("other", x=12, y=23.75, align="start"),
    )
    long.update(w=20, h=30)
    return long, other


def test_the_lines_of_a_wrapped_label_are_still_checked_for_overlap():
    long, other = _wrapped()
    for y in (other["y"] - 3.75, other["y"]):
        other["y"] = y
        assert "重叠" in "".join(svgdraw.findings([long, other], PAGE))


def test_the_empty_part_of_a_tall_text_box_is_not_ink():
    long, other = _wrapped()
    other["y"] = long["y"] + 22
    assert svgdraw.findings([long, other], PAGE) == []


def test_vertical_text_is_measured_by_its_own_box():
    tall, other = objects(text("纵向文字标题", x=20, align="start"), text("x", x=20, y=38))
    tall.update(writingMode="vertical", w=4, h=30, y=20)
    other["x"] = tall["x"]
    assert "重叠" in "".join(svgdraw.findings([tall, other], PAGE))
    other["x"] = tall["x"] + 8
    assert svgdraw.findings([tall, other], PAGE) == []


@pytest.mark.parametrize("fg", ["#1a2633", "#f4f4f4"])
def test_a_gradient_with_one_readable_end_is_not_reported(fg):
    assert "对比度" not in issues(_gradient("linearGradient", ["#fff", "#14202c"]), text(color=fg))
