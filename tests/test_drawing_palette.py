"""低饱和度约束只管机理图新绘的颜色，不能退回栅格或改动作者的原稿。"""

from __future__ import annotations

import colorsys
import copy
import itertools
import math

import pytest

from tavotto.engine import changeplan as cp, drawhost, svgdraw, svgrevise, vectorplan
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
    return (
        colorsys.rgb_to_hsv(red, green, blue)[1] <= 0.48 and max(rgb(color)) - min(rgb(color)) <= 80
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


def plan(svg=SAMPLE, canvas=CANVAS):
    proposal = vectorplan.plan(canvas, [{"op": "draw_svg", "svg": svg}])
    assert proposal["ok"], proposal.get("errors")
    return proposal


def test_every_new_object_and_stop_has_a_bounded_palette():
    result = plan()
    objects = result["objects"]
    assert {o["type"] for o in objects} >= {"text", "arrow", "path", "shape"}
    assert all(ok(c) for o in objects for c in swatches(o))
    assert any(o.get("text") == "Feed #00ff00" for o in objects)
    assert any(o.get("color") == "#263a41" for o in objects)
    assert any(o.get("color") == "#eed1c6" for o in objects)
    assert svgdraw.links(SAMPLE, PAGE)[0]["problem"] is None
    assert result["echo_digest"] == plan()["echo_digest"]


def test_colour_change_is_local_to_drawing_and_preserves_highlight_geometry():
    # SVG 原样导入与稿件精确修订仍保留原色。不能在渲染器、通用导入器或文件读取时改。
    exact = copy.deepcopy(svgimport.import_svg(SAMPLE)["objects"])
    assert any(not ok(c) for o in exact for c in swatches(o))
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


def test_data_labels_and_existing_palette_are_not_new_paint():
    old = plan()["objects"]
    title = next(o for o in old if o["type"] == "text")
    title.update(color="#d000ff", name="Original", locked=True)
    canvas = {"page": PAGE, "objects": old}
    snapshot = copy.deepcopy(canvas)
    result = plan("<svg><circle cx='140' cy='80' r='3' fill='#00ee44'/></svg>", canvas)
    # vectorplan.plan 只返回变化项。旧画布、锁定字色和引入的对象应互相独立。
    assert canvas == snapshot and len(result["objects"]) == 1
    assert not {o["id"] for o in old} & {o["id"] for o in result["objects"]}
    assert ok(result["objects"][-1]["fill"])


def test_revision_limits_new_swatches_without_recolouring_a_moved_object():
    objects = plan()["objects"]
    title = next(o for o in objects if o.get("text") == "Interface")
    title["color"] = "#ff0088"
    canvas = {"page": PAGE, "objects": objects}
    new = "<g id='Cut'><circle cx='144' cy='61' r='4' fill='#f00'/><circle cx='152' cy='61' r='3' fill='#f00'/></g>"
    edits = [{"old": ">Interface<", "new": ">Surface<"}, {"old": "</svg>", "new": new + "</svg>"}]
    updated = vectorplan.plan(canvas, [{"op": "edit_drawing", "passes": [edits]}])
    assert updated["ok"]
    assert next(o for o in updated["objects"] if o.get("text") == "Surface")["color"] == "#ff0088"
    added = [o for o in updated["objects"] if o["id"] not in {a["id"] for a in objects}]
    assert len(added) == 2 and all(ok(o["fill"]) for o in added)
    assert added[0]["fill"] == added[1]["fill"]


def test_colour_and_texture_rule_reaches_every_generation_prompt():
    for text in [
        drawhost.guide(CANVAS)["writing_rules"],
        svgdraw.offer_block(PAGE),
        svgdraw.revise_system(PAGE),
        svgdraw.revise_parts_system(PAGE),
        svgrevise.system(PAGE),
        vectorplan.system_prompt("zh"),
        vectorplan.reference_block(),
    ]:
        assert "低饱和" in text and "高光" in text
    assert "低饱和" in svgdraw.revise_prompt(SAMPLE, "局部剖面", [], False)


def test_actual_review_checks_colours_on_the_painted_preview(monkeypatch):
    expected = [list(swatches(o)) for o in plan()["objects"]]
    seen = []

    assess = svgdraw.assess

    def inspect(objects, page, **kwargs):
        seen.append([list(swatches(o)) for o in objects])
        return assess(objects, page, **kwargs)

    monkeypatch.setattr(svgdraw, "assess", inspect)
    monkeypatch.setattr(drawhost, "licensed", lambda: True)
    monkeypatch.setattr(cp, "_structured", lambda *a, **kw: {"edits": []})
    first = {"ops": [{"op": "draw_svg", "svg": SAMPLE}], "drawing": {"svg": SAMPLE}}
    assert cp.revise_drawing(first["drawing"], first, "绘图", CANVAS) is first
    assert seen == [expected] and all(ok(c) for row in expected for c in row)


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
def test_draw_with_frame_palette_keeps_roles_and_explicit_text_distinct(mapping):
    op = add_surface(mapping)
    source = copy.deepcopy(op)
    ordinary = vectorplan.plan(CANVAS, [op])
    assert ordinary["ok"]
    assert next(o["color"] for o in ordinary["objects"] if o.get("text") == "Contact") == "#0022ef"
    ctx = vectorplan.plan_context("按参考图画完整示意图", None, draw=True)
    drawing = vectorplan.plan(CANVAS, [op], context=ctx)
    assert drawing["ok"] and source == op
    rows = drawing["objects"]
    assert [o["id"] for o in rows] == [o["id"] for o in ordinary["objects"]]
    assert all(ok(c) for o in rows for c in swatches(o))
    surface = next(o for o in rows if o.get("shape") == "ellipse")
    for field in ("fill", "color"):
        ref = surface["styleRefs"][field]
        assert ref["v"] == surface[field]
        if mapping:
            frame = next(o for o in rows if o.get("frameBox"))
            values = frame["styleTokens"]["values"]
            assert values[ref["ref"]] == ref["v"]
            assert values["stroke.normal"] == 0.9
    # 之后手改样式变量仍能换色，且不必遵守生成图的自动约束。
    change = {"op": "set_tokens", "tokens": {"roles.accent.fill": "#0000ff"}}
    if mapping:
        change["frame"] = frame["id"]
    from tavotto.engine import vectoredit

    new = vectoredit.apply_ops(rows, [change], {}, PAGE)
    edited = next(o for o in new["objects"] if o["id"] == surface["id"])
    assert edited["fill"] == "#0000ff"
    assert edited["styleRefs"]["fill"]["v"] == edited["fill"]


def test_change_only_new_text_ink_in_drawing_and_preserve_normal_edit():
    canvas = {"page": PAGE, "objects": plan()["objects"]}
    title = next(o for o in canvas["objects"] if o.get("text") == "Interface")
    title["color"] = "#ff3300"
    op = {"op": "set", "id": title["id"], "set": {"color": "#f80509"}}
    manual = vectorplan.plan(canvas, [op])["objects"][0]
    assert manual["color"] == "#f80509"
    ctx = vectorplan.plan_context("改标签颜色", None, draw=True)
    p = vectorplan.plan(canvas, [op], context=ctx)
    assert p["ok"] and ok(p["objects"][0]["color"])
    assert p["changes"][0]["after"] == p["objects"][0]["color"]
    move = {"op": "move", "id": title["id"], "by_mm": [2, 0]}
    moved = vectorplan.plan(canvas, [move], context=ctx)["objects"][0]
    assert moved["color"] == title["color"] == "#ff3300"
