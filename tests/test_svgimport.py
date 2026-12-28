"""外部 SVG 导入（ADR 0189，`rendercore/svgimport.py`）。

1. 样例（Illustrator / Inkscape 风格）的导入结果与快照 `tests/golden/svgimport/*.json` 逐字段相同；
2. 几何：单位与 viewBox 换算、变换矩阵烤进锚点、弧换三次贝塞尔（中点落在圆上）、二次曲线精确升三次、S / T 反射、标志位紧写；
3. 样式：CSS 类 / id / 标签选择器按优先级、style 属性最高、继承、currentColor、渐变（userSpaceOnUse / 比例）、虚线换 pt；
4. 结构：组（两个以上子对象才成组）、use / defs / symbol、clipPath → 剪切组的蒙版（ADR 0191）；
5. 文字：字号、粗体、对齐、旋转；做不准的 dx / textPath / 斜切文字 → 不支持；tspan 的上下标（baseline-shift / dy 配小字号）与局部粗斜
   保留成文字对象的 LaTeX 子集（ADR 0208 第 5 期）；认不出的位置照样给出纯文字对象并记不支持；
6. 线端标记：简单三角 / 开口箭头 / 圆点的 `marker-start / marker-end` → 路径的 `headStart / headEnd`（ADR 0208 第 5 期），别的仍不支持；
7. 兜底：图片 / 蒙版 / 图案 / 复杂标记 / 复杂选择器 / 非静态元素记不支持；编辑器命名空间与无作用 CSS 放行；接口。攻击样例在 `test_svgimport_security.py`。
"""

from __future__ import annotations

import json
import math
from pathlib import Path

import pytest

from tavotto import richtext
from tavotto.rendercore import geometry, svgimport

ROOT = Path(__file__).resolve().parent
FIX = ROOT / "fixtures" / "svgimport"
GOLD = ROOT / "golden" / "svgimport"
PX = 25.4 / 96


def imp(body: str, attrs: str = 'viewBox="0 0 100 100" width="100" height="100"') -> dict:
    return svgimport.import_svg(f'<svg xmlns="http://www.w3.org/2000/svg" {attrs}>{body}</svg>')


def page_nodes(o: dict) -> list[list[tuple[float, float]]]:
    return [
        [(o["x"] + n["p"][0] * o["w"], o["y"] + n["p"][1] * o["h"]) for n in sp["nodes"]]
        for sp in o["subpaths"]
    ]


@pytest.mark.parametrize("name", sorted(p.stem for p in FIX.glob("*.svg")))
def test_fixture_matches_snapshot(name):
    got = svgimport.import_svg((FIX / f"{name}.svg").read_text(encoding="utf-8"))
    want = json.loads((GOLD / f"{name}.json").read_text(encoding="utf-8"))
    assert got == want


# ------------------------------------------------------------------ 几何
def test_units_viewbox_and_rect():
    r = imp(
        '<rect x="10" y="20" width="30" height="40" fill="red"/>',
        'viewBox="0 0 100 100" width="50mm" height="50mm"',
    )
    (o,) = r["objects"]
    assert r["size_mm"] == [50.0, 50.0]
    assert (o["x"], o["y"], o["w"], o["h"]) == pytest.approx((5, 10, 15, 20))
    assert o["fill"] == "#ff0000" and o["stroke"] is False


def test_transform_is_baked_into_anchors():
    r = imp('<rect width="10" height="10" transform="translate(50 50) rotate(45)" fill="#000"/>')
    (o,) = r["objects"]
    pts = page_nodes(o)[0]
    assert pts[0] == pytest.approx((50 * PX, 50 * PX))
    assert pts[2] == pytest.approx((50 * PX, (50 + 10 * math.sqrt(2)) * PX))
    assert "rotationDeg" not in o


def test_arc_becomes_cubics_on_the_circle():
    r = imp('<path d="M 10 50 A 40 40 0 0 1 90 50" fill="none" stroke="#000"/>')
    (o,) = r["objects"]
    segs = geometry.path_segments(
        {**o, "x_mm": o["x"], "y_mm": o["y"], "w_mm": o["w"], "h_mm": o["h"]}, o["w"], o["h"]
    )["fill"]
    assert [s[0] for s in segs] == ["M", "C", "C"]
    # 每段中点到圆心 (50, 50) 的距离 = 40（误差 < 0.03%）
    cx, cy = 50 * PX - o["x"], 50 * PX - o["y"]
    prev = segs[0][1:3]
    for s in segs[1:]:
        p0, c1, c2, p3 = prev, s[1:3], s[3:5], s[5:7]
        mid = [0.125 * p0[k] + 0.375 * c1[k] + 0.375 * c2[k] + 0.125 * p3[k] for k in (0, 1)]
        assert math.hypot(mid[0] - cx, mid[1] - cy) == pytest.approx(40 * PX, rel=3e-4)
        prev = p3


def test_relative_commands_reflections_and_compact_flags():
    r = imp(
        '<path d="m10 10 h20 v20 h-20 z" fill="#000"/>'
        '<path d="M0 50 Q 10 40 20 50 T 40 50" fill="none" stroke="#000"/>'
        '<path d="M0 80 C 0 70 10 70 10 80 S 20 90 20 80" fill="none" stroke="#000"/>'
        '<path d="M50 50a10 10 0 1020 0" fill="none" stroke="#000"/>'
    )
    sq, q, c, a = r["objects"]
    assert [tuple(round(v / PX, 4) for v in p) for p in page_nodes(sq)[0]] == [
        (10, 10),
        (30, 10),
        (30, 30),
        (10, 30),
    ]
    assert sq["subpaths"][0]["closed"] is True
    # T 反射：第二段的控制点 = 第一段控制点关于 (20,50) 的对称点 (30,60)，升三次后入手柄 = 终点 + 2/3·(Q − 终点)
    n = q["subpaths"][0]["nodes"]
    end_in = (q["x"] + n[2]["in"][0] * q["w"], q["y"] + n[2]["in"][1] * q["h"])
    assert end_in == pytest.approx(((40 + 2 / 3 * (30 - 40)) * PX, (50 + 2 / 3 * (60 - 50)) * PX))
    # S 反射：第二段的出手柄 = (10,80) 关于前一段入手柄 (10,70) 的对称 = (10,90)
    m = c["subpaths"][0]["nodes"]
    out1 = (c["x"] + m[1]["out"][0] * c["w"], c["y"] + m[1]["out"][1] * c["h"])
    assert out1 == pytest.approx((10 * PX, 90 * PX))
    # 标志位紧写（large=1 sweep=0，读成 1 / 0 / 20）：半圆，sweep=0 在 y 向下的屏幕上逆时针 = 从下面绕，y 从 50 到 60
    assert a["y"] == pytest.approx(50 * PX, abs=1e-6)
    assert a["h"] == pytest.approx(10 * PX, abs=1e-6)
    assert a["w"] == pytest.approx(20 * PX, abs=1e-6)


# ------------------------------------------------------------------ 样式
def test_css_specificity_style_attribute_and_inheritance():
    r = imp(
        "<style>#x{fill:yellow} .a{fill:green} rect{fill:blue}</style>"
        '<g fill="red" stroke="#123456" stroke-width="2">'
        '<rect width="1" height="1"/><rect class="a" width="1" height="1"/>'
        '<rect id="x" class="a" width="1" height="1"/><rect id="x2" class="a" style="fill:#abcdef" width="1" height="1"/>'
        '<circle r="1"/></g>'
    )
    fills = [o["fill"] for o in r["objects"]]
    assert fills == ["#0000ff", "#008000", "#ffff00", "#abcdef", "#ff0000"]
    assert all(o["color"] == "#123456" for o in r["objects"])
    assert r["objects"][0]["strokePt"] == pytest.approx(2 * PX / (25.4 / 72))


def test_current_color_opacity_and_dash_in_points():
    r = imp(
        '<g color="#00ff00" opacity="0.5"><path d="M0 0 L10 0" fill="none" stroke="currentColor" '
        'stroke-dasharray="4 2 1" stroke-opacity="0.8" stroke-linecap="round" stroke-linejoin="bevel"/></g>'
    )
    (o,) = r["objects"]
    assert o["color"] == "#00ff00"
    assert o["strokeOpacity"] == pytest.approx(0.4)
    k = PX / (25.4 / 72)
    assert o["dashPattern"] == pytest.approx([4 * k, 2 * k, 1 * k, 4 * k, 2 * k, 1 * k])
    assert o["lineCap"] == "round" and o["lineJoin"] == "bevel"


def test_gradients_map_to_object_box_fractions():
    r = imp(
        '<defs><linearGradient id="g" x1="0" y1="0" x2="1" y2="0"><stop offset="0" stop-color="#f00"/>'
        '<stop offset="1" stop-color="#00f" stop-opacity="0.5"/></linearGradient>'
        '<linearGradient id="u" gradientUnits="userSpaceOnUse" x1="20" y1="0" x2="30" y2="0" xlink:href="#g" '
        'xmlns:xlink="http://www.w3.org/1999/xlink"/></defs>'
        '<rect x="10" y="10" width="40" height="20" fill="url(#g)"/>'
        '<rect x="10" y="40" width="40" height="20" fill="url(#u)"/>'
    )
    a, b = r["objects"]
    assert a["fill"] == "#ff0000"
    assert a["fillGradient"] == {
        "kind": "linear",
        "stops": [
            {"offset": 0.0, "color": "#ff0000"},
            {"offset": 1.0, "color": "#0000ff", "opacity": 0.5},
        ],
        "from": [0.0, 0.0],
        "to": [1.0, 0.0],
    }
    # userSpaceOnUse：x 20..30 在 10..50 的框里 = 0.25..0.5；y = 0 在 40..60 的框外（−2，水平线，方向不变）；色标从 href 继承
    assert b["fillGradient"]["from"] == pytest.approx([0.25, -2.0])
    assert b["fillGradient"]["to"] == pytest.approx([0.5, -2.0])
    assert len(b["fillGradient"]["stops"]) == 2


# ------------------------------------------------------------------ 结构
def test_groups_need_two_children_use_and_symbol():
    r = imp(
        '<g><rect width="5" height="5"/></g>'
        '<g><rect width="5" height="5"/><circle r="2"/><g><rect width="1" height="1"/><rect width="2" height="2"/></g></g>'
        '<defs><symbol id="s"><rect width="3" height="3"/><rect x="4" width="3" height="3"/></symbol></defs>'
        '<use href="#s" x="50" y="50"/>'
    )
    o = r["objects"]
    assert "groupId" not in o[0]
    outer = o[1]["groupId"]
    assert o[2]["groupId"] == outer and "groupPath" not in o[1]
    assert o[3]["groupPath"][0] == outer and len(o[3]["groupPath"]) == 2
    assert o[5]["groupId"] == o[6]["groupId"] != outer
    assert o[5]["x"] == pytest.approx(50 * PX)


def test_clip_path_becomes_a_clip_group():
    r = imp(
        '<clipPath id="c"><circle cx="50" cy="50" r="20"/></clipPath>'
        '<g clip-path="url(#c)"><rect width="100" height="100" fill="#f00"/><rect width="10" height="10" fill="#0f0"/></g>'
    )
    o = r["objects"]
    mask = o[-1]
    assert mask["clipMask"] is True and mask["hidden"] is True
    assert (
        mask["groupId"] == o[0]["groupPath"][0]
        if o[0].get("groupPath")
        else mask["groupId"] == o[0]["groupId"]
    )
    assert mask["w"] == pytest.approx(40 * PX)


def test_a_group_wrapping_everything_is_dropped_but_not_a_clip_group():
    # SVG 写入器为翻 y 包的根组、Inkscape 的图层：包住全部对象的那一层不留
    r = imp(
        '<g><g><rect width="1" height="1"/><rect x="2" width="1" height="1"/></g><circle r="1"/></g>'
    )
    o = r["objects"]
    assert "groupId" not in o[2]
    assert o[0]["groupId"] == o[1]["groupId"] and "groupPath" not in o[0]


def test_clip_path_in_bounding_box_units_is_unsupported():
    r = imp(
        '<clipPath id="c" clipPathUnits="objectBoundingBox"><rect width="0.5" height="1"/></clipPath>'
        '<rect width="10" height="10" clip-path="url(#c)"/>'
    )
    assert r["unsupported"] == {"clip_units": 1}


# ------------------------------------------------------------------ 文字
def test_text_size_weight_anchor_rotation():
    r = imp(
        '<text x="50" y="40" font-size="12" font-weight="700" text-anchor="middle" font-family="Arial" '
        'fill="#333" transform="rotate(90 50 40)">Hi <tspan>there</tspan></text>'
    )
    (t,) = r["objects"]
    assert t["text"] == "Hi there"
    assert t["sizePt"] == pytest.approx(12 * PX / (25.4 / 72))
    assert t["bold"] is True and t["align"] == "center" and t["fontFamily"] == "sans-serif"
    assert t["rotationDeg"] == pytest.approx(90)
    assert t["color"] == "#333333"


def test_illustrator_postscript_names_carry_weight_and_style():
    r = imp(
        '<text x="0" y="10" font-family="\'Arial-BoldMT\'">a</text>'
        '<text x="0" y="20" font-family="Helvetica-Oblique">b</text>'
        '<text x="0" y="30" font-family="Times-Roman">c</text>'
    )
    a, b, c = r["objects"]
    assert (a["bold"], a["italic"], a["fontFamily"]) == (True, False, "sans-serif")
    assert (b["bold"], b["italic"]) == (False, True)
    assert (c["bold"], c["italic"]) == (False, False) and "fontFamily" not in c


@pytest.mark.parametrize(
    "body,code",
    [
        ('<text x="0" y="10" dx="1">a</text>', "text_layout"),
        ('<text x="0 5" y="10">ab</text>', "text_layout"),
        ('<path id="p" d="M0 0 L10 0"/><text><textPath href="#p">a</textPath></text>', "text_path"),
        ('<text x="0" y="10" transform="skewX(20)">a</text>', "skew_text"),
    ],
)
def test_text_that_cannot_be_placed_exactly_is_unsupported(body, code):
    assert code in imp(body)["unsupported"]


# ------------------------------------------------------------------ 做不准 → 不拆（攻击样例在 test_svgimport_security.py）
@pytest.mark.parametrize(
    "body,code",
    [
        (
            '<image href="data:image/png;base64,'
            + "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg=="
            + '" width="1" height="1"/>',
            "image",
        ),
        (
            '<defs><mask id="m"><rect width="1" height="1"/></mask></defs><rect width="1" height="1" mask="url(#m)"/>',
            "mask",
        ),
        (
            '<defs><pattern id="p" width="1" height="1"><rect width="1" height="1"/></pattern></defs><rect width="1" height="1" fill="url(#p)"/>',
            "pattern",
        ),
        (
            '<defs><marker id="k"><path d="M0 0 L1 1"/></marker></defs><path d="M0 0 L1 1" stroke="#000" marker-end="url(#k)"/>',
            "marker",
        ),
        ('<style>g > rect{fill:red}</style><rect width="1" height="1"/>', "css_selector"),
        (
            '<defs><filter id="f"/></defs><rect width="1" height="1" filter="url(#f)"/>',
            "unsupported_element",
        ),
        ('<foreignObject width="1" height="1"/>', "unsupported_element"),
    ],
)
def test_unsupported_features_are_reported(body, code):
    assert code in imp(body)["unsupported"]


@pytest.mark.parametrize("bad,code", [("<html/>", "not_svg"), ("<svg>", "bad_xml")])
def test_not_svg(bad, code):
    with pytest.raises(svgimport.SvgImportError) as e:
        svgimport.import_svg(bad)
    assert e.value.code == code


def test_editor_namespaces_and_inert_css_are_tolerated():
    r = svgimport.import_svg(
        '<svg xmlns="http://www.w3.org/2000/svg" xmlns:inkscape="http://www.inkscape.org/namespaces/inkscape" '
        'xmlns:sodipodi="http://sodipodi.sourceforge.net/DTD/sodipodi-0.dtd" viewBox="0 0 10 10" '
        'style="enable-background:new 0 0 10 10" inkscape:version="1.3">'
        '<sodipodi:namedview id="nv"/><metadata><rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#"/></metadata>'
        '<g inkscape:groupmode="layer"><rect width="2" height="2" style="fill:#f00;-inkscape-stroke:none;overflow:visible"/></g></svg>'
    )
    assert r["unsupported"] == {}
    assert [o["fill"] for o in r["objects"]] == ["#ff0000"]


def test_public_svg_doctype_without_subset_is_tolerated():
    r = svgimport.import_svg(
        '<?xml version="1.0"?><!DOCTYPE svg PUBLIC "-//W3C//DTD SVG 1.1//EN" '
        '"http://www.w3.org/Graphics/SVG/1.1/DTD/svg11.dtd"><svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 4 4">'
        '<rect width="1" height="1"/></svg>'
    )
    assert r["unsupported"] == {} and len(r["objects"]) == 1


def test_endpoint(tmp_path):
    from tavotto import app as m

    m.app.config["TESTING"] = True
    client = m.app.test_client()
    r = client.post(
        "/api/svg/import", json={"svg": (FIX / "illustrator.svg").read_text(encoding="utf-8")}
    )
    assert r.status_code == 200 and r.get_json()["ok"] is True
    assert len(r.get_json()["objects"]) == 7
    assert client.post("/api/svg/import", json={"svg": "<p/>"}).get_json() == {
        "ok": False,
        "error": "not_svg",
    }
    assert client.post("/api/svg/import", json={}).status_code == 400


# ------------------------------------------------------------------ 线端标记 → 端型（ADR 0208 第 5 期）
def _marker(inner: str, **attrs) -> str:
    a = {
        "id": "m",
        "markerWidth": "4",
        "markerHeight": "4",
        "refX": "4",
        "refY": "2",
        "orient": "auto",
    }
    a.update(attrs)
    return (
        "<defs><marker "
        + " ".join(f'{k}="{v}"' for k, v in a.items())
        + f">{inner}</marker></defs>"
    )


TRI = '<path d="M0,0 L4,2 L0,4 z"/>'
HEADS = ("headStart", "headEnd", "headSizeStart", "headSizeEnd")


def heads(o: dict) -> dict:
    return {k: o[k] for k in HEADS if k in o}


def test_marker_end_triangle_path_with_orient_auto():
    r = imp(
        _marker(TRI) + '<path d="M5 5 L50 5" stroke="#000" stroke-width="1" marker-end="url(#m)"/>'
    )
    (o,) = r["objects"]
    assert r["unsupported"] == {} and "hints" not in r
    assert heads(o) == {"headEnd": "triangle"}  # 帽长 4 = 4 × 线宽 → 中档，不写档位


def test_marker_end_polygon_content_and_diagonal_line():
    r = imp(
        _marker('<polygon points="0,0 4,2 0,4"/>')
        + '<line x1="5" y1="5" x2="50" y2="50" stroke="#000" stroke-width="1" marker-end="url(#m)"/>'
    )
    assert r["unsupported"] == {}
    assert heads(r["objects"][0]) == {"headEnd": "triangle"}


def test_marker_units_stroke_width_scales_with_the_line_and_picks_the_size():
    # markerUnits 缺省 = strokeWidth：线越粗帽越大；帽长 = 4 × 标记单位 × 线宽 → 与线宽无关，档位由 markerWidth 决定
    body = '<path d="M5 5 L50 5" stroke="#000" stroke-width="{w}" marker-end="url(#m)"/>'
    small = imp(
        _marker(TRI, markerWidth="3", markerHeight="3", viewBox="0 0 4 4") + body.format(w=2)
    )
    assert heads(small["objects"][0]) == {
        "headEnd": "triangle",
        "headSizeEnd": "small",
    }  # 3/4 × 4 = 3 倍线宽
    big = imp(_marker(TRI, markerWidth="6", markerHeight="6", viewBox="0 0 4 4") + body.format(w=2))
    assert heads(big["objects"][0]) == {
        "headEnd": "triangle",
        "headSizeEnd": "large",
    }  # 6 倍线宽 → 1.5 倍


def test_marker_units_user_space_on_use_ignores_the_line_width():
    body = '<path d="M5 5 L50 5" stroke="#000" stroke-width="{w}" marker-end="url(#m)"/>'
    m = _marker(
        TRI, markerUnits="userSpaceOnUse", viewBox="0 0 4 4", markerWidth="8", markerHeight="8"
    )
    assert heads(imp(m + body.format(w=2))["objects"][0]) == {
        "headEnd": "triangle"
    }  # 8 = 4 × 2，中档
    assert heads(imp(m + body.format(w=1))["objects"][0]) == {
        "headEnd": "triangle",
        "headSizeEnd": "large",
    }


def test_marker_size_outside_the_three_steps_is_unsupported():
    m = _marker(
        TRI, markerUnits="userSpaceOnUse", viewBox="0 0 4 4", markerWidth="40", markerHeight="40"
    )
    r = imp(m + '<path d="M5 5 L50 5" stroke="#000" stroke-width="1" marker-end="url(#m)"/>')
    assert r["unsupported"] == {"marker": 1}


def test_marker_start_needs_the_tip_to_point_away_from_the_line():
    line = '<path d="M5 5 L50 5" stroke="#000" stroke-width="1" marker-start="url(#m)"/>'
    # orient=auto：标记的 +x 沿线前进，起点的尖朝线里面 → 不是起点箭头
    assert imp(_marker(TRI) + line)["unsupported"] == {"marker": 1}
    # auto-start-reverse：起点反向，尖朝外
    r = imp(_marker(TRI, orient="auto-start-reverse") + line)
    assert r["unsupported"] == {} and heads(r["objects"][0]) == {"headStart": "triangle"}
    # 尖朝 -x 的三角 + orient=auto 同样朝外
    r = imp(_marker('<path d="M4,0 L0,2 L4,4 z"/>', refX="0") + line)
    assert r["unsupported"] == {} and heads(r["objects"][0]) == {"headStart": "triangle"}


def test_marker_on_both_ends():
    r = imp(
        _marker(TRI, orient="auto-start-reverse")
        + '<path d="M5 5 L50 5" stroke="#000" stroke-width="1" marker-start="url(#m)" marker-end="url(#m)"/>'
    )
    assert heads(r["objects"][0]) == {"headStart": "triangle", "headEnd": "triangle"}


def test_marker_via_css_class_and_the_shorthand_is_not_accepted_by_the_parser():
    r = imp(
        "<style>.a{marker-start:url(#m);marker-end:url(#m)}</style>"
        + _marker(TRI, orient="auto-start-reverse")
        + '<path class="a" d="M5 5 L50 5" stroke="#000" stroke-width="1"/>'
    )
    assert r["unsupported"] == {}
    assert heads(r["objects"][0]) == {"headStart": "triangle", "headEnd": "triangle"}
    # 简写 `marker:` 过不了受限解析器的 CSS 白名单（svgcheck），整段拒绝；安全边界不动
    short = imp(
        "<style>.a{marker:url(#m)}</style>"
        + _marker(TRI)
        + '<path class="a" d="M5 5 L50 5" stroke="#000"/>'
    )
    assert short["objects"] == [] and short["unsupported"]


def test_marker_open_arrow_and_dot():
    line = '<path d="M5 5 L50 5" stroke="#000" stroke-width="1" marker-end="url(#m)"/>'
    r = imp(_marker('<path d="M0,0 L4,2 L0,4" fill="none" stroke="#000"/>') + line)
    assert heads(r["objects"][0]) == {"headEnd": "open"}
    r = imp(
        _marker('<circle cx="1.7" cy="1.7" r="1.7"/>', refX="1.7", refY="1.7", orient="0") + line
    )
    assert r["unsupported"] == {} and r["objects"][0]["headEnd"] == "dot"


def test_marker_tip_off_the_endpoint_moves_the_endpoint_to_the_tip():
    # refX=0：参考点在底边中点、尖在前面 4 个单位 → 路径末端要往前挪 4，尖才落在 SVG 里尖的位置
    ref_at_tip = imp(
        _marker(TRI) + '<path d="M0 5 L40 5" stroke="#000" stroke-width="1" marker-end="url(#m)"/>'
    )
    ref_at_base = imp(
        _marker(TRI, refX="0")
        + '<path d="M0 5 L36 5" stroke="#000" stroke-width="1" marker-end="url(#m)"/>'
    )
    a, b = ref_at_tip["objects"][0], ref_at_base["objects"][0]
    assert b["w"] == pytest.approx(a["w"]) and heads(a) == heads(b) == {"headEnd": "triangle"}


@pytest.mark.parametrize(
    "marker,line",
    [
        # 颜色与线不同：端型总是线色
        (_marker('<path d="M0,0 L4,2 L0,4 z" fill="#f00"/>'), 'stroke="#000"'),
        # 渐变 / 多个图形 / 曲线 / 四边形 / 不等腰
        (_marker('<path d="M0,0 L4,2 L0,4 z"/><circle r="1"/>'), 'stroke="#000"'),
        (_marker('<path d="M0,0 C2,0 4,1 4,2 L0,4 z"/>'), 'stroke="#000"'),
        (_marker('<path d="M0,0 L4,0 L4,4 L0,4 z"/>'), 'stroke="#000"'),
        (_marker('<path d="M0,0 L9,0 L0,4 z"/>'), 'stroke="#000"'),
        # 固定角度的朝向、与线不一致
        (_marker(TRI, orient="90"), 'stroke="#000"'),
        # 标记里的图形套了一层组
        (_marker('<g><path d="M0,0 L4,2 L0,4 z"/></g>'), 'stroke="#000"'),
    ],
)
def test_complex_markers_stay_unsupported_with_a_hint(marker, line):
    r = imp(marker + f'<path d="M5 5 L50 5" {line} stroke-width="1" marker-end="url(#m)"/>')
    assert r["unsupported"] == {"marker": 1}
    assert "arrow" in r["hints"]["marker"]


@pytest.mark.parametrize(
    "line",
    [
        '<path d="M5 5 L50 5 L50 30" stroke="#000" marker-mid="url(#m)"/>',  # marker-mid
        '<path d="M5 5 L50 5 L50 30 z" stroke="#000" marker-end="url(#m)"/>',  # 闭合路径：起点终点是同一个顶点
        '<g marker-end="url(#m)"><path d="M5 5 L50 5" stroke="#000"/></g>',  # 组上的（继承）
        '<rect width="10" height="10" stroke="#000" marker-end="url(#m)"/>',  # rect 本来就没有标记
        '<path d="M5 5 L50 5" stroke="none" fill="none" marker-end="url(#m)"/>',  # 线没有描边：端型没有颜色可借
    ],
)
def test_marker_in_unsupported_places_stays_unsupported(line):
    assert imp(_marker(TRI) + line)["unsupported"] == {"marker": 1}


def test_marker_pointing_at_a_missing_id_is_rejected_by_the_parser():
    r = imp('<path d="M5 5 L50 5" stroke="#000" marker-end="url(#nope)"/>')
    assert r["unsupported"] == {"external_ref": 1}


def test_marker_with_a_curved_last_segment_and_tip_offset_is_unsupported():
    # 尖不在端点上又要移端点，但末段是曲线：移不了
    r = imp(
        _marker(TRI, refX="0")
        + '<path d="M5 5 C20 5 30 20 50 20" stroke="#000" stroke-width="1" marker-end="url(#m)"/>'
    )
    assert r["unsupported"] == {"marker": 1}
    # 尖在端点上：曲线末段也能换（切线取手柄方向）
    r = imp(
        _marker(TRI)
        + '<path d="M5 5 C20 5 30 20 50 20" stroke="#000" stroke-width="1" marker-end="url(#m)"/>'
    )
    assert r["unsupported"] == {} and heads(r["objects"][0]) == {"headEnd": "triangle"}


# ------------------------------------------------------------------ tspan 的上下标与局部粗斜（ADR 0208 第 5 期）
def one_text(body: str) -> dict:
    r = imp(body)
    assert r["unsupported"] == {}, r["unsupported"]
    (t,) = r["objects"]
    return t


def runs_of(t: dict):
    from tavotto import richtext

    return [
        (r.text, r.script, r.bold, r.italic)
        for r in richtext.parse_runs(t["text"], t.get("textFormat"))
    ]


def test_tspan_baseline_shift_super_keeps_the_superscript():
    t = one_text(
        '<text x="5" y="20" font-size="12">Ca<tspan baseline-shift="super" font-size="8">2+</tspan> ok</text>'
    )
    assert t["textFormat"] == "latex" and t["text"] == "Ca\\textsuperscript{2+} ok"
    assert runs_of(t) == [
        ("Ca", "", False, False),
        ("2+", "sup", False, False),
        (" ok", "", False, False),
    ]


def test_tspan_baseline_shift_keyword_alone_and_subscript():
    t = one_text('<text x="5" y="20" font-size="12">H<tspan baseline-shift="sub">2</tspan>O</text>')
    assert runs_of(t) == [
        ("H", "", False, False),
        ("2", "sub", False, False),
        ("O", "", False, False),
    ]


def test_tspan_baseline_shift_length_from_css_class():
    t = one_text(
        "<style>.s{baseline-shift:4px;font-size:8px}</style>"
        '<text x="5" y="20" font-size="12">m<tspan class="s">2</tspan></text>'
    )
    assert runs_of(t)[1] == ("2", "sup", False, False)


def test_tspan_dy_with_small_font_is_a_script_until_dy_is_reset():
    t = one_text(
        '<text x="5" y="20" font-size="12">Ca<tspan dy="-4" font-size="8">2+</tspan><tspan dy="4" font-size="12"> ion</tspan></text>'
    )
    assert runs_of(t) == [
        ("Ca", "", False, False),
        ("2+", "sup", False, False),
        (" ion", "", False, False),
    ]
    t = one_text(
        '<text x="5" y="20" font-size="12">x<tspan dy="0.3em" font-size="70%">i</tspan></text>'
    )
    assert runs_of(t)[1] == ("i", "sub", False, False)  # dy 向下 = 下标；em / % 按正文字号


def test_tspan_script_never_flattens_into_plain_digits():
    for body in (
        '<text x="5" y="20" font-size="12">Ca<tspan baseline-shift="super" font-size="8">2+</tspan></text>',
        '<text x="5" y="20" font-size="12">Ca<tspan dy="-4" font-size="8">2+</tspan></text>',
    ):
        assert one_text(body)["text"] != "Ca2+"


def test_tspan_shift_that_is_not_a_script_is_unsupported_not_flattened():
    for body in (
        '<text x="5" y="20" font-size="12">x<tspan dy="-4">2</tspan></text>',  # 偏了但字号没缩小
        '<text x="5" y="20" font-size="12">Ca<tspan dy="-4" font-size="8">2+</tspan> ion</text>',  # dy 没复位，后面的字还在抬高
        '<text x="5" y="20"><tspan dy="1 2">ab</tspan></text>',  # 逐字 dy
        '<text x="5" y="20" font-size="12">x<tspan baseline-shift="middle">2</tspan></text>',
    ):
        assert imp(body)["unsupported"] == {"text_layout": 1}, body


def _script_text(body: str) -> list[tuple[str, str]]:
    """`font-size="2.5"` 的一行 → [(文字, 上下标)]；必须没有任何不支持。"""
    t = one_text(f'<text x="5" y="20" font-size="2.5">{body}</text>')
    return [(text, script) for text, script, _, _ in runs_of(t)]


def _sub(ch: str, size: str = "2.3", dy: float = 0.5) -> str:
    """模型画机理图时的写法：字号几乎不缩，用 dy 挪下去，下一段再挪回来。"""
    return f'<tspan dy="{dy}" font-size="{size}">{ch}</tspan><tspan dy="{-dy}">'


@pytest.mark.parametrize(
    "body, want",
    [
        (f"CO{_sub('2')}</tspan>", [("CO", ""), ("2", "sub")]),
        (f"H{_sub('2')}O（水蒸气）</tspan>", [("H", ""), ("2", "sub"), ("O（水蒸气）", "")]),
        (f"CH{_sub('4')}（甲烷）</tspan>", [("CH", ""), ("4", "sub"), ("（甲烷）", "")]),
        (f"CO{_sub('2', '2.5', 0.45)} 分子</tspan>", [("CO", ""), ("2", "sub"), (" 分子", "")]),
        ('Li<tspan dy="-0.9" font-size="1.7">+</tspan>', [("Li", ""), ("+", "sup")]),
        (
            'SO<tspan dy="0.5" font-size="2.3">4</tspan><tspan dy="-1.3" font-size="2.3">2−</tspan>'
            '<tspan dy="0.8">根</tspan>',
            [("SO", ""), ("4", "sub"), ("2−", "sup"), ("根", "")],
        ),
        (
            f"（CO{_sub('2', '2.5', 0.45)}、H</tspan>{_sub('2', '2.5', 0.45)}O、CH</tspan>"
            f"{_sub('4', '2.5', 0.45)} 等）</tspan>",
            [("（CO", ""), ("2", "sub"), ("、H", ""), ("2", "sub"), ("O、CH", ""), ("4", "sub"), (" 等）", "")],
        ),
        (f"C{_sub('6')}</tspan>{_sub('12')}</tspan>", [("C", ""), ("612", "sub")]),
        ('C<tspan dy="0.5" font-size="1.7">6</tspan><tspan font-size="1.7">12</tspan>', [("C", ""), ("612", "sub")]),
        ('CO<tspan baseline-shift="-0.5">2</tspan> 气体', [("CO", ""), ("2", "sub"), (" 气体", "")]),
        ('CO<tspan dx="0.1" dy="0.5" font-size="1.7">2</tspan>', [("CO", ""), ("2", "sub")]),
        ('Li<tspan dy="-1">+</tspan>', [("Li", ""), ("+", "sup")]),
        ('Ca<tspan dy="-1">2+</tspan>', [("Ca", ""), ("2+", "sup")]),
        (f"CO{_sub('2', '2.5', 0.21)} 气体</tspan>", [("CO", ""), ("2", "sub"), (" 气体", "")]),
    ],
    ids=["co2", "h2o", "ch4", "same-size", "li+", "so4", "mixed-cjk", "adjacent", "two-sub-tspans", "baseline-shift", "dx-nudge", "same-size-li+", "same-size-charge", "tiny-shift"],
)  # fmt: skip
def test_scripts_written_with_dy_are_recognised(body, want):
    assert _script_text(body) == want


@pytest.mark.parametrize("word", ["x", "δ", "1−x", "1-x", "n−1"])
def test_an_index_expression_barely_smaller_than_the_text_is_still_a_subscript(word):
    # 模型常把下标字号只缩一点（12 → 11.3）：带变量的下标式不能因此被排成正文。
    t = one_text(
        f'<text x="5" y="20" font-size="12">Li<tspan dy="2.7" font-size="11.3">{word}</tspan>'
        '<tspan dy="-2.7">MO</tspan></text>'
    )
    assert [r[:2] for r in runs_of(t)] == [("Li", ""), (word, "sub"), ("MO", "")]


@pytest.mark.parametrize(
    "body",
    [
        'Li<tspan dy="2.7">1−x</tspan><tspan dy="-2.7">MO</tspan>',  # 字号没缩
        'Li<tspan dy="2.7" font-size="11.3">1−x</tspan>',  # 不回基线
        'Li<tspan dy="2.7">x</tspan><tspan dy="-2.7">C</tspan>',  # 单个字母、字号没缩
        'at<tspan dy="2.7" font-size="11.3">a</tspan><tspan dy="-2.7">B</tspan>',  # 不是常见的变量字母
        'at<tspan dy="2.7" font-size="11.3">max</tspan><tspan dy="-2.7">B</tspan>',
    ],
)
def test_other_shifted_words_are_still_not_guessed(body):
    got = imp(f'<text x="5" y="20" font-size="12">{body}</text>')
    assert got["unsupported"] == {"text_layout": 1}


@pytest.mark.parametrize("word", ["total", "crit", "cell", "环境温度"])
def test_small_font_subscripts_of_any_length_are_kept(word):
    t = one_text(
        f'<text x="5" y="20" font-size="12">k<tspan dy="3" font-size="70%">{word}</tspan></text>'
    )
    assert [r[:2] for r in runs_of(t)] == [("k", ""), (word, "sub")]


@pytest.mark.parametrize(
    "body",
    [
        'A<tspan dy="4">word</tspan><tspan dy="-4">B</tspan>',
        'A<tspan dy="6" font-size="11">next</tspan>',
        'A<tspan dy="4" font-size="11">max</tspan><tspan dy="-4">B</tspan>',  # 带字母的要确实缩了字号（12 里的 11 不算）
        'A<tspan dy="4">ab</tspan><tspan dy="-4">B</tspan>',
        '第<tspan dy="4">12</tspan><tspan dy="-4">章</tspan>',
        'Fig <tspan dy="4">12</tspan><tspan dy="-4">. 结果</tspan>',
        '编号<tspan dy="-4" font-size="11.9">3</tspan>',
    ],
)
def test_staggered_words_are_not_turned_into_scripts(body):
    got = imp(f'<text x="5" y="20" font-size="12">{body}</text>')
    assert got["unsupported"] == {"text_layout": 1}
    assert all("textFormat" not in o for o in got["objects"])


@pytest.mark.parametrize(
    "body",
    [
        '<text rotate="10">Start<tspan x="5"/>Hello</text>',
        '<text><tspan/>Hello</text>',
        '<text x="5" y="20">Start<tspan x="5"/>Hello</text>',  # 严格路径
        '<text x="5" y="20">a<tspan x="5"> </tspan>b</text>',
        '<text><tspan x="5" dy="9"></tspan>尾<tspan y="30"/>巴</text>',
        '<text x="5" y="20"><title>t</title>标题后<desc>d</desc>面</text>',
        '<text x="5" y="20">外<tspan>内<title>t</title>尾<tspan/>又<tspan>深</tspan>浅</tspan>末</text>',
        '<text x="5" y="20" rotate="1">外<tspan dx="1 2">内<tspan x="3"/>尾<tspan y="9">深</tspan>浅</tspan>末</text>',
        '<path id="p" d="M0 9H90"/><text>前<textPath href="#p">沿<tspan/>线</textPath>后</text>',
        '<text x="1 2 3" dy="1 2">逐<tspan dy="1 2">字</tspan>定<tspan x="4 5">位</tspan>尾</text>',
    ],
)  # fmt: skip
def test_no_visible_character_is_lost_from_odd_text(body):
    from xml.etree import ElementTree

    def visible(el):
        if el.tag in ("title", "desc"):
            return ""
        return (el.text or "") + "".join(visible(c) + (c.tail or "") for c in el)

    root = ElementTree.fromstring(f"<svg>{body}</svg>")
    want = "".join("".join(visible(t).split()) for t in root.iter("text"))
    objs = [o for o in imp(body)["objects"] if o["type"] == "text"]
    got = "".join(r.text for o in objs for r in richtext.parse_runs(o["text"], o.get("textFormat")))
    assert "".join(got.split()) == want


def test_lines_with_scripts_stay_separate_lines():
    got = imp(
        '<text x="5" y="20" font-size="4">吸收 CO<tspan dy="0.8" font-size="3">2</tspan>'
        '<tspan x="5" dy="4">放出 O</tspan><tspan dy="0.8" font-size="3">2</tspan></text>'
    )
    assert not got["unsupported"]
    first, second = got["objects"]
    assert [r[:2] for r in runs_of(first)] == [("吸收 CO", ""), ("2", "sub")]
    assert [r[:2] for r in runs_of(second)] == [("放出 O", ""), ("2", "sub")]
    assert second["y"] - first["y"] == pytest.approx(4.8 * PX, abs=1e-3)  # 下标没回正的量一直算数


@pytest.mark.parametrize(
    "body, code, words",
    [
        ('<text x="5" y="20" font-size="12">x<tspan dy="-4">2</tspan></text>', "text_layout", ["x2"]),
        ('<text x="5" y="20" font-size="12">升<tspan dy="-9">高很多的话</tspan></text>', "text_layout", ["升高很多的话"]),
        ('<text x="5" y="20" dy="1 2 3">逐字下移</text>', "text_layout", ["逐字下移"]),
        ('<text x="5 9 13" y="20">逐字定位</text>', "text_layout", ["逐字定位"]),
        ('<text x="5" y="20">a<tspan dx="1 2">逐字</tspan>b</text>', "text_layout", ["a逐字b"]),
        ('<text x="5" y="20" font-size="12">大<tspan dx="30">间隔</tspan></text>', "text_layout", ["大间隔"]),
        ('<text x="5" y="20" rotate="10">歪</text>', "text_layout", ["歪"]),
        ('<text x="5" y="20" transform="scale(2 1)">拉宽</text>', "skew_text", ["拉宽"]),
        ('<path id="p" d="M10 40H90"/><text><textPath href="#p">沿着线</textPath></text>', "text_path", ["沿着线"]),
    ],
)  # fmt: skip
def test_text_that_cannot_be_placed_is_kept_as_plain_text_and_still_reported(body, code, words):
    got = imp(body)
    assert got["unsupported"] == {code: 1}
    assert [o["text"] for o in got["objects"] if o["type"] == "text"] == words
    assert all("textFormat" not in o for o in got["objects"])


def test_fallback_keeps_the_position_that_can_be_read():
    (o,) = imp('<text x="10" y="20" dy="6">A</text>')["objects"]
    (same,) = imp('<text x="10" y="26">A</text>')["objects"]
    assert (o["x"], o["y"]) == pytest.approx((same["x"], same["y"]))
    (on_path,) = [
        o
        for o in imp('<path id="p" d="M10 40H90"/><text><textPath href="#p">A</textPath></text>')[
            "objects"
        ]
        if o["type"] == "text"
    ]
    (there,) = imp('<text x="10" y="40">A</text>')["objects"]
    assert (on_path["x"], on_path["y"]) == pytest.approx((there["x"], there["y"]))


def test_tspan_local_bold_and_italic():
    t = one_text(
        '<text x="5" y="20" font-size="12">a <tspan font-weight="bold">b</tspan> <tspan font-style="italic">c</tspan></text>'
    )
    assert t["bold"] is False and t["italic"] is False
    assert runs_of(t) == [
        ("a ", "", False, False),
        ("b", "", True, False),
        (" ", "", False, False),
        ("c", "", False, True),
    ]


def test_tspan_whole_text_bold_stays_on_the_object_and_script_still_kept():
    t = one_text(
        '<text x="5" y="20" font-size="12" font-weight="bold">E<tspan baseline-shift="super" font-size="8">2</tspan></text>'
    )
    assert t["bold"] is True
    assert runs_of(t) == [("E", "", False, False), ("2", "sup", False, False)]


def test_tspan_nested_bold_and_script():
    t = one_text(
        '<text x="5" y="20" font-size="12">a<tspan font-weight="bold">b<tspan baseline-shift="super" font-size="8">c</tspan>d</tspan></text>'
    )
    assert runs_of(t) == [
        ("a", "", False, False),
        ("b", "", True, False),
        ("c", "sup", True, False),
        ("d", "", True, False),
    ]


def test_unicode_superscripts_are_kept_as_text():
    t = one_text('<text x="5" y="20">Ca²⁺ 10⁻³</text>')
    assert t["text"] == "Ca²⁺ 10⁻³" and "textFormat" not in t


def test_literal_markup_characters_in_imported_text_are_escaped():
    # `_{on}` 在旧标记里是下标：字面的下划线花括号要走 LaTeX 子集的转义，显示出来仍是 k_{on}
    t = one_text('<text x="5" y="20">k_{on} a\\b</text>')
    assert t["textFormat"] == "latex" and runs_of(t) == [("k_{on} a\\b", "", False, False)]


def test_plain_text_objects_are_unchanged():
    t = one_text('<text x="5" y="20">Hello <tspan>world</tspan></text>')
    assert t["text"] == "Hello world" and "textFormat" not in t


# ------------------------------------------------------------------ filter 与 pattern 分开测（ADR 0208 修订）
def test_filter_element_alone_rejects_the_whole_svg_even_when_unused():
    # `<filter>` 是受限解析器的非静态元素：只要出现就整段拒绝（原因码 unsupported_element），不用也拒
    r = imp(
        '<defs><filter id="f"><feGaussianBlur stdDeviation="2"/></filter></defs><rect width="10" height="10"/>'
    )
    assert r["objects"] == [] and r["unsupported"] == {"unsupported_element": 1}


def test_pattern_element_alone_is_fine_only_a_pattern_fill_is_unsupported():
    pat = '<defs><pattern id="p" width="4" height="4" patternUnits="userSpaceOnUse"><rect width="2" height="2"/></pattern></defs>'
    unused = imp(pat + '<rect width="10" height="10" fill="#f00"/>')
    assert unused["unsupported"] == {} and len(unused["objects"]) == 1
    used = imp(pat + '<rect width="10" height="10" fill="url(#p)"/>')
    assert used["unsupported"] == {"pattern": 1}


# ------------------------------------------------------------------ 标记图形「看起来」的样子（Codex P1）
LINE_M = '<path d="M5 5 L50 5" stroke="#000" stroke-width="1" marker-end="url(#m)"/>'


@pytest.mark.parametrize(
    "inner",
    [
        '<path d="M0,0 L4,2 L0,4 z" display="none"/>',
        '<path d="M0,0 L4,2 L0,4 z" opacity="0"/>',
        '<path d="M0,0 L4,2 L0,4 z" fill-opacity="0"/>',
        '<path d="M0,0 L4,2 L0,4 z" visibility="hidden"/>',
        '<path d="M0,0 L4,2 L0,4" fill="none" stroke="#000" stroke-opacity="0"/>',
        '<path d="M0,0 L4,2 L0,4 z" style="opacity:0"/>',
    ],
)
def test_invisible_marker_shape_gives_no_head(inner):
    r = imp(_marker(inner) + LINE_M)
    assert r["unsupported"] == {} and heads(r["objects"][0]) == {}


def test_invisible_through_marker_element_or_inherited_paint():
    assert heads(imp(_marker(TRI, opacity="0") + LINE_M)["objects"][0]) == {}
    assert heads(imp(_marker(TRI, visibility="hidden") + LINE_M)["objects"][0]) == {}
    assert heads(imp(_marker(TRI, **{"fill-opacity": "0"}) + LINE_M)["objects"][0]) == {}


@pytest.mark.parametrize(
    "inner",
    [
        '<path d="M0,0 L4,2 L0,4 z" opacity="0.5"/>',
        '<path d="M0,0 L4,2 L0,4 z" fill-opacity="0.5"/>',
        '<path d="M0,0 L4,2 L0,4 z" fill="rgba(0,0,0,0.5)"/>',
        '<path d="M0,0 L4,2 L0,4" fill="none" stroke="#000" stroke-opacity="0.5"/>',
        '<path d="M0,0 L4,2 L0,4 z" clip-path="url(#c)"/>',
        '<path d="M0,0 L4,2 L0,4 z" paint-order="stroke"/>',
    ],
)
def test_partly_transparent_or_clipped_marker_shape_stays_unsupported(inner):
    defs = '<defs><clipPath id="c"><rect width="2" height="4"/></clipPath></defs>'
    assert imp(defs + _marker(inner) + LINE_M)["unsupported"] == {"marker": 1}


def test_partly_transparent_marker_element_stays_unsupported():
    assert imp(_marker(TRI, opacity="0.5") + LINE_M)["unsupported"] == {"marker": 1}


def test_context_fill_and_context_stroke_use_their_own_paint():
    red_black = (
        '<path d="M5 5 L50 5" fill="red" stroke="#000" stroke-width="1" marker-end="url(#m)"/>'
    )
    r = imp(_marker('<path d="M0,0 L4,2 L0,4 z" fill="context-fill"/>') + red_black)
    assert r["unsupported"] == {"marker": 1}  # 头是红的、线是黑的：端型只能是线色
    r = imp(_marker('<path d="M0,0 L4,2 L0,4 z" fill="context-stroke"/>') + red_black)
    assert r["unsupported"] == {} and heads(r["objects"][0]) == {"headEnd": "triangle"}
    same = '<path d="M5 5 L50 5" fill="#000" stroke="#000" stroke-width="1" marker-end="url(#m)"/>'
    r = imp(_marker('<path d="M0,0 L4,2 L0,4 z" fill="context-fill"/>') + same)
    assert r["unsupported"] == {} and heads(r["objects"][0]) == {"headEnd": "triangle"}


def test_open_arrow_marker_needs_the_same_stroke_width_as_the_line():
    arrow = '<path d="M0,0 L4,2 L0,4" fill="none" stroke="#000" stroke-width="{w}"/>'
    ok = imp(_marker(arrow.format(w=1)) + LINE_M)  # markerUnits=strokeWidth：1 × 线宽 1 = 等宽
    assert ok["unsupported"] == {} and heads(ok["objects"][0]) == {"headEnd": "open"}
    thick = imp(_marker(arrow.format(w=2)) + LINE_M)
    assert thick["unsupported"] == {"marker": 1}
    # 用户单位：标记里线宽 1.05 与线宽 1 差 5%，仍算等宽
    near = imp(_marker(arrow.format(w=1.05), markerUnits="userSpaceOnUse") + LINE_M)
    assert near["unsupported"] == {}


# ------------------------------------------------------------------ 允许名单（Codex 第三轮）
def test_context_fill_with_a_translucent_reference_fill_is_unsupported_not_dropped():
    # 引用路径的 fill 带 alpha：头在原图里是半透明可见的，端型表达不了 → 当图片，不能静默丢头
    line = '<path d="M5 5 L50 5" fill="{f}" stroke="#000" stroke-width="1" marker-end="url(#m)"/>'
    m = _marker('<path d="M0,0 L4,2 L0,4 z" fill="context-fill"/>')
    assert imp(m + line.format(f="rgba(0,0,0,0.5)"))["unsupported"] == {"marker": 1}
    # alpha 恰为 0：确定没画 → 没有头
    r = imp(m + line.format(f="rgba(0,0,0,0)"))
    assert r["unsupported"] == {} and heads(r["objects"][0]) == {}
    # context-stroke 引用到半透明的线
    m2 = _marker('<path d="M0,0 L4,2 L0,4 z" fill="context-stroke"/>')
    t = '<path d="M5 5 L50 5" stroke="rgba(0,0,0,0.5)" stroke-width="1" marker-end="url(#m)"/>'
    assert imp(m2 + t)["unsupported"] == {"marker": 1}


@pytest.mark.parametrize(
    "where",
    [
        'style="paint-order:stroke"',
        'class="po"',
        'style="vector-effect:non-scaling-stroke"',
        'style="shape-rendering:crispEdges"',
        'style="stroke-dasharray:1 1"',
        'stroke-linejoin="round" style="stroke-dashoffset:2"',
        'fill-rule="evenodd"',
        'fill="mystery-color"',
    ],
)
def test_marker_shape_with_any_other_visual_property_is_unsupported(where):
    css = "<style>.po{paint-order:stroke}</style>"
    r = imp(css + _marker(f'<path d="M0,0 L4,2 L0,4 z" {where}/>') + LINE_M)
    assert r["unsupported"] == {"marker": 1}, where


def test_marker_ancestor_or_marker_with_unknown_property_is_unsupported():
    css = "<style>marker{paint-order:stroke}</style>"
    assert imp(css + _marker(TRI) + LINE_M)["unsupported"] == {"marker": 1}
    r = imp(_marker(TRI, style="paint-order:stroke") + LINE_M)
    assert r["unsupported"] == {"marker": 1}


def test_filled_marker_shape_with_a_stroke_is_unsupported():
    r = imp(_marker('<path d="M0,0 L4,2 L0,4 z" stroke="#000" stroke-width="2"/>') + LINE_M)
    assert r["unsupported"] == {"marker": 1}


# ---- 闭合回到起点：末锚点与首锚点只差浮点噪声时也要并掉 --------------------------------------
#
# `Z` 前的最后一个锚点落回起点时，导入要把它并进首锚点（末段的入手柄交给首锚点），不留重合的末锚点。
# 原来只认 `==`：相对坐标（`c` / `l`）累加出来的终点常和起点差 1e-16 量级的浮点噪声，并不掉，
# 留下一个与首锚点重合的末锚点，`pathquality` 报成 `zero_length_segment`。


def _subs(d: str) -> list[dict]:
    return svgimport.parse_path_d(d)


def test_float_noise_actually_present_in_the_relative_fixture():
    assert 0.1 + 0.3 - 0.3 != 0.1  # 下面几条用例靠它：相对坐标回到起点不是逐位相等


def test_closing_curve_segment_with_float_noise_folds_into_first_anchor():
    (sub,) = _subs("M.1 .2 l.3 0 l0 .3 c-.1 .2 -.2 .2 -.3 -.3 z")
    assert sub["closed"] is True and len(sub["nodes"]) == 3
    first = sub["nodes"][0]
    assert first["p"] == pytest.approx((0.1, 0.2))
    # 末段曲线的第二个控制点（0.2, 0.7）成了首锚点的入手柄
    assert first["in"] == pytest.approx((0.2, 0.7))
    assert sub["nodes"][-1]["out"] == pytest.approx(
        (0.3, 0.7)
    )  # 末段的第一个控制点仍在倒数第二个锚点的出手柄上


def test_closing_straight_segment_with_float_noise_folds_into_first_anchor():
    (sub,) = _subs("M.1 .2 l.3 0 l0 .3 l-.3 -.3 z")
    assert sub["closed"] is True and len(sub["nodes"]) == 3
    assert sub["nodes"][0]["in"] == sub["nodes"][0]["p"]  # 直线末段：入手柄就是锚点本身


def test_closing_back_to_start_with_exact_coordinates_still_folds():
    (sub,) = _subs("M0 0 L10 0 L10 10 C5 12 1 8 0 0 Z")
    assert len(sub["nodes"]) == 3 and sub["nodes"][0]["in"] == (1, 8)


def test_ordinary_closed_path_whose_end_is_not_the_start_is_untouched():
    (sub,) = _subs("M0 0 L10 0 L10 10 L0 10 Z")
    assert sub["closed"] is True and [n["p"] for n in sub["nodes"]] == [
        (0, 0),
        (10, 0),
        (10, 10),
        (0, 10),
    ]


def test_real_small_gap_is_not_merged():
    (sub,) = _subs("M0 0 L10 0 L10 10 L0 0.001 Z")
    assert len(sub["nodes"]) == 4  # 差 0.001 个用户单位是真实的几何，不当噪声


def test_open_path_ending_at_its_start_is_not_closed_or_merged():
    (sub,) = _subs("M.1 .2 l.3 0 l0 .3 l-.3 -.3")
    assert sub["closed"] is False and len(sub["nodes"]) == 4


def test_closing_noise_on_large_coordinates_is_still_folded():
    # 大坐标上的浮点噪声（绝对值大得多、ulp 也大得多）同样并掉
    (sub,) = _subs("M1000.1 2000.2 l300.3 0 l0 300.3 l-300.3 -300.3 z")
    assert len(sub["nodes"]) == 3
    (sub,) = _subs("M1000000.1 2000000.2 l300.3 0 l0 300.3 l-300.3 -300.3 z")
    assert len(sub["nodes"]) == 3


def test_real_small_closing_edge_far_from_the_origin_is_kept():
    # Codex #2386：容差不能随坐标变大。0.0005 个单位的闭合边在 1e6 处也是真实几何（视口 .01 里占 5%）
    far = 'viewBox="1000000 0 .01 .01" width="10" height="10"'
    near = 'viewBox="0 0 .01 .01" width="10" height="10"'
    d_far = "M1000000 0 l.01 0 l0 .01 l-.01 -.0095 z"
    d_near = "M0 0 l.01 0 l0 .01 l-.01 -.0095 z"
    assert len(_subs(d_far)[0]["nodes"]) == 4 and len(_subs(d_near)[0]["nodes"]) == 4
    for attrs, d in ((far, d_far), (near, d_near)):
        (o,) = imp(f'<path d="{d}" fill="#000"/>', attrs)["objects"]
        assert len(o["subpaths"][0]["nodes"]) == 4, attrs


def test_closing_tolerance_scales_with_segment_count_not_coordinate_magnitude():
    n = svgimport._same_point  # noqa: SLF001
    assert n((1e6, 0.0), (1e6, 0.0)) is True  # 逐位相等一定并
    assert n((1e6, 0.0), (1e6 + 0.0005, 0.0), 3) is False
    assert n((1e6, 0.0), (1e6 + 1e-7, 0.0), 3) is False  # 1e6 处 3 段的误差上界约 3.5e-9
    assert n((1e6, 0.0), (1e6 + 2e-9, 0.0), 3) is True
    assert n((0.1, 0.2), (0.10000000000000003, 0.2), 3) is True
    assert n((0.1, 0.2), (0.1001, 0.2), 3) is False
    # 段数多一点，容差跟着放宽（线性），但仍是浮点量级
    assert n((1.0, 0.0), (1.0 + 1e-13, 0.0), 1000) is True
    assert n((1.0, 0.0), (1.0 + 1e-9, 0.0), 1000) is False


def test_import_has_no_coincident_end_anchor_and_pathquality_is_clean():
    from tavotto.engine import pathquality

    r = imp(
        '<path d="M10.1 20.2 l30.3 0 l0 30.3 c-10.1 20.2 -20.2 20.2 -30.3 -30.3 z" fill="#369"/>'
    )
    (o,) = r["objects"]
    assert len(o["subpaths"][0]["nodes"]) == 3
    codes = [i["code"] for i in pathquality.check_path(o)["issues"]]
    assert "zero_length_segment" not in codes and "coincident_anchors" not in codes


def _raster(objects, tmp_path, name):
    pytest.importorskip("pypdfium2")
    from tavotto.rendercore import fonts, plan
    from tavotto.rendercore.hbshaper import HbFaceProvider
    from tavotto.rendercore.pdfwriter import write_pdf

    reg = fonts.FontRegistry.discover()
    if reg.missing:
        pytest.skip(f"not_run: approved fonts missing: {reg.missing}")
    import pypdfium2

    provider = HbFaceProvider(reg)
    # 导入结果（画布驼峰字段）→ 渲染计划的对象（`_mm` / 蛇形字段）；这里只有填充路径
    objs = [
        {
            "type": "path", "id": o["id"], "subpaths": o["subpaths"], "fill": o.get("fill"),
            "x_mm": o["x"], "y_mm": o["y"], "w_mm": o["w"], "h_mm": o["h"],
            "color": o.get("color", "#000000"), "stroke": False,
        }
        for o in objects
    ]  # fmt: skip
    compiled = plan.compile_page(60, 60, objs, sources=None, faces=None)
    pdf = tmp_path / f"{name}.pdf"
    write_pdf(compiled.page, pdf, provider)
    with pypdfium2.PdfDocument(pdf) as doc:
        page = doc[0]
        try:
            bm = page.render(scale=2)
            try:
                return bm.to_pil().convert("L")
            finally:
                bm.close()
        finally:
            page.close()


def test_roundtrip_pixels_are_the_same_with_float_noise_and_with_exact_coordinates(tmp_path):
    # 同一个形状：相对坐标（终点有浮点噪声）与绝对坐标（逐位相等）导入后画出来逐像素相同
    from PIL import ImageChops

    rel = imp(
        '<path d="M10.1 20.2 l30.3 0 l0 30.3 c-10.1 20.2 -20.2 20.2 -30.3 -30.3 z" fill="#369"/>'
    )
    ab = imp(
        '<path d="M10.1 20.2 L40.4 20.2 L40.4 50.5 C30.3 70.7 20.2 70.7 10.1 20.2 Z" fill="#369"/>'
    )
    for r in (rel, ab):
        assert len(r["objects"][0]["subpaths"][0]["nodes"]) == 3
    a, b = _raster(rel["objects"], tmp_path, "rel"), _raster(ab["objects"], tmp_path, "ab")
    assert a.size == b.size and ImageChops.difference(a, b).getextrema()[1] <= 1


def test_roundtrip_pixels_are_unchanged_by_dropping_the_duplicate_end_anchor(tmp_path):
    """修之前的表示（末尾多一个与首锚点重合的锚点，入手柄在它身上）与修之后（折进首锚点）画出来逐像素相同。"""
    import copy

    from PIL import ImageChops

    r = imp(
        '<path d="M10.1 20.2 l30.3 0 l0 30.3 c-10.1 20.2 -20.2 20.2 -30.3 -30.3 z" fill="#369"/>'
    )
    fixed = r["objects"]
    old = copy.deepcopy(fixed)
    nodes = old[0]["subpaths"][0]["nodes"]
    first = dict(nodes[0])
    tail = {"p": list(first["p"]), "in": first.pop("in")}  # 修之前：入手柄挂在重合的末锚点上
    nodes[0] = first
    nodes.append(tail)
    assert len(nodes) == len(fixed[0]["subpaths"][0]["nodes"]) + 1
    a, b = _raster(fixed, tmp_path, "fixed"), _raster(old, tmp_path, "old")
    assert a.size == b.size and ImageChops.difference(a, b).getextrema()[1] <= 1


def test_one_corner_radius_rounds_both_ways():
    """只写 `rx`（最常见的写法）：两个方向一样圆，框不走样。"""
    one = imp('<rect x="10" y="10" width="80" height="40" rx="8" fill="#eee"/>')["objects"][0]
    both = imp('<rect x="10" y="10" width="80" height="40" rx="8" ry="8" fill="#eee"/>')["objects"][
        0
    ]
    other = imp('<rect x="10" y="10" width="80" height="40" ry="8" fill="#eee"/>')["objects"][0]
    assert one == both == other
    assert all(0 <= v <= 1 for n in one["subpaths"][0]["nodes"] for v in n["p"])
    assert one["h"] == pytest.approx(40 * 25.4 / 96, abs=1e-3)


def test_lines_broken_with_x_and_dy_become_separate_texts():
    got = imp(
        '<text x="5" y="20" font-size="10"><tspan x="5">one</tspan><tspan x="5" dy="12">two</tspan>'
        '<tspan x="5" dy="1.2em">three</tspan></text>'
    )
    assert not got["unsupported"]
    assert [o["text"] for o in got["objects"]] == ["one", "two", "three"]
    ys = [o["y"] for o in got["objects"]]
    px = 25.4 / 96
    assert ys[1] - ys[0] == pytest.approx(12 * px, abs=1e-3)
    assert ys[2] - ys[1] == pytest.approx(12 * px, abs=1e-3)


def test_text_baseline_matches_the_typesetter():
    from tavotto.rendercore import typography

    up, down = typography.line_box([], 1.0, svgimport.LINE_EM)
    assert up == pytest.approx(svgimport.BASELINE_EM)
    assert up + down == pytest.approx(svgimport.LINE_EM)


def test_group_names_only_when_asked():
    svg = '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 9 9"><g id="pump"><path d="M0 0H5"  stroke="red"/><path d="M0 2H5" stroke="red"/></g><path d="M0 4H5" stroke="red"/></svg>'
    assert "group_names" not in svgimport.import_svg(svg)
    got = svgimport.import_svg(svg, names=True)
    assert got["group_names"][got["objects"][0]["groupId"]] == "pump"


def test_measure_selected_subtrees_keeps_source_identity_and_parent_coordinates():
    source = """<svg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 120 80' width='120mm' height='80mm'>
    <defs><g id='origin'><circle r='4'/><circle cx='1' cy='-1' r='1' fill='white'/></g></defs>
    <g transform='translate(8 3)' fill='#728089'>
      <g id='ignored'><rect width='12' height='6'/></g>
      <g id='assembly'>
        <use id='left' href='#origin' x='22' y='30'/>
        <use id='right' href='#origin' x='71' y='30'/>
        <g display='none'><use id='absent' href='#origin'/></g>
      </g>
      <path id='tail' d='M5 70H80' stroke='gray'/>
    </g></svg>"""
    original = svgimport.import_svg(source)
    assert len(original["objects"]) == 6 and "spans" not in original

    def choose(tree):
        return [e for e in tree.iter() if e.get("id") in {"assembly", "left", "right", "absent"}]

    selected = svgimport.import_svg(source, select=choose)
    spans = {e.get("id"): pair for e, pair in selected["spans"].items()}
    assert spans == {"assembly": (0, 4), "left": (0, 2), "right": (2, 4), "absent": (0, 0)}

    def content(items):
        return [
            {k: v for k, v in o.items() if k not in ("id", "groupId", "groupPath")} for o in items
        ]

    assert content(selected["objects"]) == content(original["objects"][1:5])
    assert svgimport.import_svg(source) == original


def test_measure_only_a_use_of_another_visible_object_keeps_its_own_transform():
    source = """<svg viewBox='0 0 120 80' width='120mm' height='80mm'>
    <circle id='source' r='2' cx='10' cy='18'/><use id='placement' href='#source' x='33'/>
    <g transform='translate(60 0)'><use href='#source'/></g></svg>"""

    def both(root):
        return (e for e in root.iter() if e.get("id"))

    one = svgimport.import_svg(source, select=both)
    assert {el.get("id"): r for el, r in one["spans"].items()} == {
        "source": (0, 1),
        "placement": (1, 2),
    }
    a, b = one["objects"]
    assert b["x"] - a["x"] == pytest.approx(33, abs=0.001)
    empty = svgimport.import_svg(source, select=lambda _root: ())
    assert empty["spans"] == {} and empty["objects"] == []


def test_measurement_accounts_for_clips_and_invisible_selections():
    source = """<svg width='80' height='40'>
    <defs><clipPath id='window'><rect x='6' y='6' width='28' height='28'/></clipPath></defs>
    <g id='cut' clip-path='url(#window)'><circle cx='18' cy='18' r='17'/></g>
    <g id='hidden' opacity='0'><path d='M3 3H48' stroke='#555'/></g>
    <g id='missing' visibility='hidden'><path d='M3 3H48' stroke='#555'/></g></svg>"""
    parts = svgimport.import_svg(source, select=lambda tree: [e for e in tree if e.get("id")])
    spans = {el.get("id"): r for el, r in parts["spans"].items()}
    assert spans == {"cut": (0, 2), "hidden": (0, 0), "missing": (0, 0)}
    assert parts["objects"][1]["clipMask"]
