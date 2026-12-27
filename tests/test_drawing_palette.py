"""收色只管从零画整张图时模型自己挑的颜色；点名的、约定俗成的、已有的和后续修改一律照给的值。"""

from __future__ import annotations

import colorsys
import copy
import itertools
import math

import pytest

from tavotto.engine import (
    changeplan as cp,
    drawhost,
    drawink,
    drawtone,
    svgdraw,
    svgrevise,
    vectoredit,
    vectorplan,
)
from tavotto.rendercore import svgimport

PAGE = {"w": 180, "h": 128}
CANVAS = {"page": PAGE, "objects": []}
SAMPLE = """<svg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 180 128'>
<desc>1 | Feed -> Interface | proposed route</desc>
<defs>
<linearGradient id='slice'>
  <stop offset='0' stop-color='#eef2ef'/>
  <stop offset='.33' stop-color='#baefd8' stop-opacity='.7'/>
  <stop offset='.7' stop-color='#00ee80'/>
  <stop offset='1' stop-color='#007068'/>
</linearGradient>
<radialGradient id='core' cx='.32' cy='.42' r='.71'>
  <stop stop-color='#ffffff'/><stop offset='1' stop-color='#fa4020'/>
</radialGradient>
</defs>
<g id='Feed'><circle cx='32' cy='55' r='7' fill='url(#core)' stroke='#f50'/>
<text x='32' y='70' font-size='3' text-anchor='middle' fill='#1400ff'>Feed #00ff00</text></g>
<g id='Interface'>
<path d='M90 47Q117 40 117 55V68H90Z' fill='url(#slice)' stroke='red'/>
<path d='M94 56C100 51 108 54 110 51' stroke='#eed1c6' stroke-width='.48' fill='none'/>
<text x='91' y='75' font-size='3' fill='#263a41'>Interface</text>
</g>
<g id='Flow' data-link='1'>
<path d='M41 55H85' fill='none' stroke='#008f87' stroke-width='.5'/>
<path d='M85 54.15L87 55L85 55.85Z' fill='#008f87'/>
</g>
</svg>"""


def rgb(value):
    return tuple(bytes.fromhex(value[1:]))


def ok(color):
    red, green, blue = rgb(color)
    saturation, spread = drawtone.LEVELS[0]
    return (
        colorsys.rgb_to_hsv(red, green, blue)[1] <= saturation / 100
        and max(rgb(color)) - min(rgb(color)) <= spread
    )


def luminance(color):
    def linear(channel):
        v = channel / 255
        return v / 12.92 if v <= 0.04045 else ((v + 0.055) / 1.055) ** 2.4

    return sum(weight * linear(v) for weight, v in zip((0.2126, 0.7152, 0.0722), rgb(color)))


def swatches(obj):
    for key in ("color", "fill"):
        if obj.get(key):
            yield obj[key]
    for key in ("fillGradient", "strokeGradient"):
        for stop in (obj.get(key) or {}).get("stops", []):
            yield stop["color"]


def plan(svg=SAMPLE, canvas=CANVAS, instruction=None):
    context = vectorplan.plan_context(instruction, None)
    proposal = vectorplan.plan(canvas, [{"op": "draw_svg", "svg": svg}], context=context)
    assert proposal["ok"], proposal.get("errors")
    return proposal


def dots(*colours, keep=None):
    attr = f" data-keep='{keep}'" if keep else ""
    marks = "".join(
        f"<circle cx='{10 + 12 * i}' cy='20' r='4' fill='{c}'/>" for i, c in enumerate(colours)
    )
    return f"<svg viewBox='0 0 180 128'{attr}>{marks}</svg>"


def fills(proposal):
    return [o["fill"] for o in proposal["objects"]]


def test_colours_the_model_picked_for_a_new_figure_are_eased():
    result = plan()
    objects = result["objects"]
    assert {o["type"] for o in objects} >= {"text", "arrow", "path", "shape"}
    assert any(o.get("text") == "Feed #00ff00" for o in objects)
    assert any(o.get("color") == "#263a41" for o in objects)
    assert result["echo_digest"] == plan()["echo_digest"]
    (red,) = fills(plan(dots("#ff0000")))
    assert red != "#ff0000" and ok(red)
    assert svgdraw.links(SAMPLE, PAGE)[0]["problem"] is None


@pytest.mark.parametrize(
    ("instruction", "colour"),
    [
        ("品牌色用 #FF0000", "#ff0000"),
        ("accent #0f0, please", "#00ff00"),
        ("关键步骤用 rgb(0, 0, 255)", "#0000ff"),
    ],
)
def test_a_colour_written_in_the_instruction_is_kept_by_the_program(instruction, colour):
    other = "#ff00ff"
    got = fills(plan(dots(colour, other), instruction=instruction))
    assert got[0] == colour and got[1] != other
    assert fills(plan(dots(colour, other)))[0] != colour


@pytest.mark.parametrize(
    "reason",
    ["user", "reference", "canvas", "fluorescence", "indicator", "scale", "regulation", "standard"],
)
def test_declared_meaningful_colours_are_kept(reason):
    keep = f"#00FF00:{reason}; #00f:{reason}"
    got = fills(plan(dots("#00ff00", "#0000ff", "#ff0000", keep=keep)))
    assert got[:2] == ["#00ff00", "#0000ff"] and got[2] != "#ff0000"


@pytest.mark.parametrize("keep", ["#00ff00", "#00ff00:pretty", "green:user", "all:user"])
def test_a_declaration_without_a_recognised_reason_is_ignored(keep):
    assert fills(plan(dots("#00ff00", keep=keep))) != ["#00ff00"]


def test_listing_too_much_keeps_the_first_ones_as_written_and_says_so():
    many = ["#%02x0000" % (255 - 5 * i) for i in range(drawtone.MAX_KEEP + 3)]
    listed = "; ".join(f"{c}:user" for c in reversed(many))
    svg = dots(*many, keep=listed)
    assert drawtone.MAX_KEEP == 24
    assert drawtone.declared(svg) == frozenset(list(reversed(many))[:24])
    assert "前 24 种" in drawtone.notes(svg)[0]
    got = fills(plan(svg))
    assert got[3:] == many[3:] and got[0] != many[0]
    within = "; ".join(f"{c}:user" for c in many[:24])
    assert not drawtone.notes(dots(*many, keep=within))


def test_a_colour_already_on_the_page_is_not_changed_in_the_new_figure():
    old = plan(dots("#ff0000"), instruction="#ff0000")["objects"]
    canvas = {"page": PAGE, "objects": old}
    assert fills(plan(dots("#ff0000"), canvas)) == ["#ff0000"]
    assert fills(plan(dots("#ff0000"))) != ["#ff0000"]


TAB10 = "#1f77b4 #ff7f0e #2ca02c #d62728 #9467bd #8c564b #e377c2 #7f7f7f #bcbd22 #17becf".split()


@pytest.mark.parametrize(
    "colours",
    [TAB10, ["#ff0000", "#0000ff", "#808080"], ["#d62728", "#8c564b"], ["#e60000", "#44525c"]],
)
def test_colours_that_could_be_told_apart_still_can(colours):
    got = fills(plan(dots(*colours)))
    for i, j in itertools.combinations(range(len(colours)), 2):
        before = drawtone._apart(colours[i], colours[j])
        if before >= drawtone.DISTINCT:
            floor = min(before * drawtone.KEEP_RATIO, drawtone.ENOUGH)
            assert drawtone._apart(got[i], got[j]) >= floor, (colours[i], colours[j])


def test_colour_change_is_local_to_drawing_and_preserves_highlight_geometry():
    # SVG 原样导入与稿件精确修订仍保留原色。不能在渲染器、通用导入器或文件读取时改。
    exact = copy.deepcopy(svgimport.import_svg(SAMPLE)["objects"])
    raw = svgdraw.to_objects(SAMPLE, PAGE)
    paper = plan()["objects"]
    assert [o["type"] for o in paper] == [o["type"] for o in raw]
    for a, b in zip(raw, paper):
        for attr in (
            "x",
            "y",
            "w",
            "h",
            "rotationDeg",
            "opacity",
            "strokePt",
            "subpaths",
            "start",
            "end",
        ):
            assert a.get(attr) == b.get(attr)
        for attr in ("fillGradient", "strokeGradient"):
            g = a.get(attr)
            if not g:
                continue
            p = b[attr]
            assert {k: v for k, v in g.items() if k != "stops"} == {
                k: v for k, v in p.items() if k != "stops"
            }
            assert len(g["stops"]) == len(p["stops"])
            for initial, final in zip(g["stops"], p["stops"]):
                assert {**initial, "color": final["color"]} == final
                if ok(initial["color"]):
                    assert initial == final
                assert abs(luminance(initial["color"]) - luminance(final["color"])) < 0.005
    assert svgimport.import_svg(SAMPLE)["objects"] == exact


def test_later_edits_write_exactly_the_colour_asked_for():
    objects = plan()["objects"]
    title = next(o for o in objects if o.get("text") == "Interface")
    canvas = {"page": PAGE, "objects": objects}
    ctx = vectorplan.plan_context("改成纯绿", None)
    changed = vectorplan.plan(
        canvas, [{"op": "set", "id": title["id"], "set": {"color": "#00ff00"}}], context=ctx
    )
    assert changed["objects"][0]["color"] == "#00ff00"
    mark = "<g id='Cut'><circle cx='144' cy='61' r='4' fill='#f00'/></g>"
    edits = [
        {"old": ">Interface<", "new": " fill='#ff00ff'>Surface<"},
        {"old": "</svg>", "new": mark + "</svg>"},
    ]
    draft = svgrevise.write(objects, PAGE)
    tag = next(line for line in draft.split("\n") if ">Interface<" in line)
    recoloured = tag.replace(f"fill='{title['color']}'", "fill='#00ff00'")
    assert recoloured != tag
    edits[0] = {"old": tag, "new": recoloured}
    updated = vectorplan.plan(canvas, [{"op": "edit_drawing", "passes": [edits]}], context=ctx)
    assert updated["ok"]
    rows = updated["objects"]
    assert next(o for o in rows if o.get("text") == "Interface")["color"] == "#00ff00"
    assert next(o for o in rows if o.get("shape") == "ellipse" and o["w"] == 8)["fill"] == "#ff0000"


def test_guidance_reaches_every_generation_prompt():
    for text in [
        drawhost.guide(CANVAS)["writing_rules"],
        svgdraw.offer_block(PAGE),
        svgdraw.revise_system(PAGE),
        svgdraw.revise_parts_system(PAGE),
        svgrevise.system(PAGE),
    ]:
        assert "data-keep" in text and str(drawtone.MAX_KEEP) in text
        assert "照原色" in text
        assert all(word in text for word in ("严谨", "雅致", "主次", "同一光向", "饱和度适中"))
    for text in [vectorplan.system_prompt("zh"), svgdraw.revise_prompt(SAMPLE, "剖面", [], False)]:
        assert "雅致" in text and "照原" in text


def test_actual_review_checks_colours_on_the_painted_preview(monkeypatch):
    expected = [list(swatches(o)) for o in plan()["objects"]]
    seen = []

    def inspect(objects, _page, **_kw):
        seen.append([list(swatches(o)) for o in objects])
        return drawink.Report([], [])

    monkeypatch.setattr(svgdraw, "assess", inspect)
    monkeypatch.setattr(drawhost, "licensed", lambda: True)
    monkeypatch.setattr(cp, "_structured", lambda *a, **kw: {"edits": []})
    first = {"ops": [{"op": "draw_svg", "svg": SAMPLE}], "drawing": {"svg": SAMPLE}}
    assert cp.revise_drawing(first["drawing"], first, "绘图", CANVAS) is first
    assert seen == [expected]


@pytest.mark.parametrize("step", [17])
def test_palette_bound_is_stable_and_preserves_hue_and_luminance(step):
    # 覆盖角点、灰阶、原色和暗色。颜色约束独立于名称、论文题材和使用次数。
    from tavotto.engine import drawtone

    for channels in itertools.product(range(0, 256, step), repeat=3):
        source = "#%02x%02x%02x" % channels
        toned = drawtone.swatch(source)
        assert ok(toned)
        assert drawtone.swatch(toned) == toned
        if ok(source):
            assert toned == source
        assert abs(luminance(source) - luminance(toned)) < 0.005
        if max(rgb(toned)) - min(rgb(toned)) >= 10:
            hue = colorsys.rgb_to_hsv(*channels)[0]
            final = colorsys.rgb_to_hsv(*rgb(toned))[0]
            assert abs(math.remainder(hue - final, 1)) <= 0.01


def add_surface(tokens=None):
    frame = {
        "kind": "frame",
        "name": "view",
        "title": "Section",
        "at_mm": [5, 5],
        "size_mm": [52, 34],
    }
    if tokens:
        frame["tokens"] = {"values": tokens}
    section = {
        "kind": "shape",
        "name": "contact",
        "frame": "view",
        "shape": "ellipse",
        "at": {"anchor": {"item": {"name": "view", "point": "nw"}}, "offset_mm": [9, 11]},
        "size_mm": [12, 9],
        "attach": "nw",
        "role": "accent",
    }
    label = {
        "kind": "text",
        "name": "letter",
        "frame": "view",
        "text": "Contact",
        "color": "#0022ef",
        "at": {"anchor": {"item": {"name": "contact", "point": "e"}}, "offset_mm": [3, 0]},
        "attach": "w",
    }
    return {"op": "add", "items": [frame, section, label]}


@pytest.mark.parametrize(
    "mapping",
    [None, {"roles.accent.fill": "#ff2400", "roles.accent.line": "#1653ff", "stroke.normal": 0.9}],
)
def test_added_items_roles_and_frame_tokens_are_written_as_given(mapping):
    result = vectorplan.plan(
        CANVAS, [add_surface(mapping)], context=vectorplan.plan_context("按参考图画", None)
    )
    assert result["ok"]
    rows = result["objects"]
    assert next(o["color"] for o in rows if o.get("text") == "Contact") == "#0022ef"
    surface = next(o for o in rows if o.get("shape") == "ellipse")
    if mapping:
        assert (surface["fill"], surface["color"]) == ("#ff2400", "#1653ff")
    # 同一角色先后两次添加，颜色必须一样。
    again = vectorplan.plan({"page": PAGE, "objects": rows}, [add_surface(mapping)])
    second = next(o for o in again["objects"] if o.get("shape") == "ellipse")
    assert (second["fill"], second["color"]) == (surface["fill"], surface["color"])
    change = {"op": "set_tokens", "tokens": {"roles.accent.fill": "#0000ff"}}
    if mapping:
        change["frame"] = next(o for o in rows if o.get("frameBox"))["id"]
    new = vectoredit.apply_ops(rows, [change], {}, PAGE)
    assert next(o for o in new["objects"] if o["id"] == surface["id"])["fill"] == "#0000ff"


def test_the_plan_route_does_not_recolour_adds_or_sets_after_a_drawing():
    """续改批里常带 `draw: true`（前端记住了机理图入口）：同一角色两次添加、改色都得是给定值。"""
    from tavotto import app

    app.app.config["TESTING"] = True
    client = app.app.test_client()
    mapping = {"roles.accent.fill": "#ff2400", "roles.accent.line": "#1653ff"}

    def post(canvas, ops, **extra):
        r = client.post("/api/vector-edit/plan", json={"canvas": canvas, "ops": ops, **extra})
        assert r.status_code == 200 and r.get_json()["ok"], r.get_json()
        return r.get_json()["objects"]

    def surface(rows):
        return next(o for o in rows if o.get("shape") == "ellipse")

    first = post(CANVAS, [add_surface(mapping)])
    second = post(CANVAS, [add_surface(mapping)], draw=True)
    assert surface(second)["fill"] == surface(first)["fill"] == "#ff2400"
    title = next(o for o in first if o.get("text") == "Contact")
    op = {"op": "set", "id": title["id"], "set": {"color": "#00ff00"}}
    (changed,) = post({"page": PAGE, "objects": first}, [op], draw=True)
    assert changed["color"] == "#00ff00"
