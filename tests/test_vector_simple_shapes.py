"""桌面改图助手画简单几何图形（ADR 0212 修订 2026-12-09）：`add` 的 shape 条目开放 `star` / `polygon` 的 `sides`、`starRatio`、
`rotationDeg`、`stroke`，范围与字段表 `profiles/agent_objects.json` 同一组；提示词与插件说明都写明可画。

盯的是：五角星带旋转真能落成对象并进导出载荷；越界 / 错类型的键整批拒（不静默夹到范围内）；提示词里有 star 与「简单图形可画」；
mock 模型回一份「五星红旗」补丁，得到 1 个大星 + 4 个小星（旋转后）+ 1 块红底，并且能按导出载荷渲出像素。"""

from __future__ import annotations

import copy
import math
import sys
from pathlib import Path

import pytest

from tavotto.engine import agentobjects, vectoredit as ve, vectorplan as vp, vectorscene
from test_layoutannotate import _doc
from test_vectoredit import MINE

ROOT = Path(__file__).resolve().parent.parent


def _canvas():
    return copy.deepcopy(_doc(MINE)["canvases"][0])


def _star(name="s", **extra):
    return {
        "kind": "shape",
        "name": name,
        "shape": "star",
        "at": {"anchor": {"panel": {"id": "P1", "point": "nw"}}, "offset_mm": [10, 10]},
        "size_mm": [6, 6],
        "fill": "#FFDE00",
        "stroke": False,
        **extra,
    }


def _plan(*items):
    return ve.propose_memory(_canvas(), [{"op": "add", "items": list(items)}])


def test_a_rotated_five_point_star_lands_as_a_shape_object():
    res = _plan(_star(rotationDeg=36.0))
    assert res["ok"], res
    (new,) = [o for o in res["changed"] if o["type"] == "shape"]
    assert new["shape"] == "star" and new["rotationDeg"] == 36.0
    assert new["fill"] == "#FFDE00" and new["stroke"] is False
    assert "sides" not in new  # 缺省角数不写（落盘形态与前端新建的星一致）
    exported = agentobjects.to_export_object(new)
    assert (
        exported["shape"] == "star" and exported["sides"] == 5 and exported["rotation_deg"] == 36.0
    )
    assert exported["stroke"] is False


def test_sides_and_star_ratio_pass_through_in_range():
    res = _plan(_star(sides=7, starRatio=0.5))
    assert res["ok"], res
    (new,) = [o for o in res["changed"] if o["type"] == "shape"]
    assert new["sides"] == 7 and new["starRatio"] == 0.5
    poly = _plan({**_star("hex"), "shape": "polygon", "sides": 8})
    assert poly["ok"] and next(o for o in poly["changed"] if o["type"] == "shape")["sides"] == 8


@pytest.mark.parametrize(
    "extra",
    [
        {"sides": 2},
        {"sides": 13},
        {"sides": 5.5},
        {"sides": True},
        {"starRatio": 0.0},
        {"starRatio": 0.96},
        {"starRatio": "0.4"},
        {"rotationDeg": 361},
        {"rotationDeg": -361},
        {"rotationDeg": float("nan")},
        {"rotationDeg": "20"},
        {"stroke": "no"},
    ],
)
def test_out_of_range_or_mistyped_values_reject_the_whole_batch(extra):
    res = _plan(_star(**extra))
    assert not res["ok"]
    assert res["errors"][0]["code"] == "bad_item"
    assert res["errors"][0]["field"] == "s"


def test_sides_and_star_ratio_only_fit_the_shapes_that_have_them():
    for shape, key, val in [
        ("rect", "sides", 5),
        ("ellipse", "starRatio", 0.4),
        ("polygon", "starRatio", 0.4),
    ]:
        res = _plan({**_star(), "shape": shape, key: val})
        assert not res["ok"] and res["errors"][0]["code"] == "bad_item", (shape, key)


def test_unknown_shape_kind_is_still_refused_by_the_field_table():
    res = _plan({**_star(), "shape": "flag"})
    assert not res["ok"]


def test_ranges_are_the_field_table_ranges():
    t = agentobjects.table()
    shape = t["types"]["shape"]
    assert (shape["sides"]["min"], shape["sides"]["max"]) == vectorscene.SIDES_RANGE
    assert (shape["starRatio"]["min"], shape["starRatio"]["max"]) == vectorscene.STAR_RATIO_RANGE
    assert (
        t["common"]["rotationDeg"]["min"],
        t["common"]["rotationDeg"]["max"],
    ) == vectorscene.ROTATION_RANGE


def test_prompt_and_docs_say_simple_shapes_can_be_drawn():
    prompt = vp.system_prompt()
    for word in (
        "star",
        "polygon",
        "triangle",
        "diamond",
        "rotationDeg",
        "starRatio",
        "简单几何图形",
    ):
        assert word in prompt, word
    assert vectorscene.ITEMS_DOC in ve.OPS_DOC
    # 取值表里每个形状都在文档里（加了形状忘了写说明 = 模型不知道有它）
    for kind in ("rect", "ellipse", "triangle", "diamond", "polygon", "star"):
        assert kind in vectorscene.ITEMS_DOC, kind
    sys.path.insert(0, str(ROOT / "codex-plugin" / "mcp"))
    try:
        from tavotto_mcp import server

        assert "star" in server._LAYOUT_ITEMS["description"]  # noqa: SLF001
        assert ve.OPS_DOC in server._layout_ops_schema()["description"]  # noqa: SLF001
    finally:
        sys.path.remove(str(ROOT / "codex-plugin" / "mcp"))
    md = (ROOT / "codex-plugin/skills/tavotto-figure/references/layout-annotate.md").read_text(
        encoding="utf-8"
    )
    assert "`star`" in md and "`rotationDeg`" in md


# ---- 假模型：「画一面五星红旗」 -------------------------------------------------------------------

FLAG_W, FLAG_H = (
    30.0,
    20.0,
)  # 毫米（3:2）；大星中心 (5, 5) 半径 3，小星中心如下、半径 1（国旗制法：1 单位 = 1 mm）
BIG = (5.0, 5.0)
SMALL = [(10.0, 2.0), (12.0, 4.0), (12.0, 7.0), (10.0, 9.0)]


def _toward_big(cx: float, cy: float) -> float:
    """小星的一个角（缺省朝上）转到朝向大星中心：顺时针度数（y 向下）"""
    dx, dy = BIG[0] - cx, BIG[1] - cy
    return round(math.degrees(math.atan2(dx, -dy)), 3)


def _at(x: float, y: float) -> dict:
    return {"anchor": {"panel": {"id": "P1", "point": "nw"}}, "offset_mm": [x, y]}


def _flag_ops() -> dict:
    items = [
        {
            "kind": "shape",
            "name": "flag",
            "shape": "rect",
            "at": _at(2, 2),
            "attach": "nw",
            "size_mm": [FLAG_W, FLAG_H],
            "fill": "#DE2910",
            "stroke": False,
        },
        {
            "kind": "shape",
            "name": "big",
            "shape": "star",
            "at": _at(2 + BIG[0], 2 + BIG[1]),
            "size_mm": [6, 6],
            "fill": "#FFDE00",
            "stroke": False,
        },
    ]
    for i, (x, y) in enumerate(SMALL):
        items.append(
            {
                "kind": "shape",
                "name": f"small{i + 1}",
                "shape": "star",
                "at": _at(2 + x, 2 + y),
                "size_mm": [2, 2],
                "fill": "#FFDE00",
                "stroke": False,
                "rotationDeg": _toward_big(x, y),
            }
        )
    return {"ops": [{"op": "add", "items": items}], "unhandled": []}


def test_flag_from_a_mock_model_is_one_big_star_four_small_rotated_ones():
    # 走与 `changeplan.ask_vector_edits` 同一个校验入口：模型回包 → 干跑 → 方案
    out = vp.validate_ops(_flag_ops(), _canvas())
    assert out["unhandled"] == [] and len(out["ops"]) == 1
    res = ve.propose_memory(_canvas(), out["ops"])
    assert res["ok"], res
    objs = [o for o in res["changed"] if o["type"] == "shape"]
    stars = [o for o in objs if o["shape"] == "star"]
    assert len(objs) == 6 and len(stars) == 5
    big = max(stars, key=lambda o: o["w"])
    small = [o for o in stars if o is not big]
    assert big["w"] == 6 and not big.get("rotationDeg")
    assert len(small) == 4 and all(o["w"] == 2 for o in small)
    # 四颗小星各自转向大星，且互不相同（上下对称的两对角度相反）
    rots = sorted(o["rotationDeg"] for o in small)
    assert len(set(rots)) == 4 and all(-360 <= r <= 360 for r in rots)
    for o in small:
        cx, cy = o["x"] + o["w"] / 2, o["y"] + o["h"] / 2
        bx, by = big["x"] + big["w"] / 2, big["y"] + big["h"] / 2
        want = math.degrees(math.atan2(bx - cx, -(by - cy)))
        assert o["rotationDeg"] == pytest.approx(want, abs=0.01)


def test_flag_objects_render_to_pixels(tmp_path):
    """导出载荷真能画出来：叠到一张空白 PDF 上栅格化，红底里有黄色星（不是只在数据里）。"""
    import io

    np = pytest.importorskip("numpy")
    pikepdf = pytest.importorskip("pikepdf")
    Image = pytest.importorskip("PIL.Image")

    from tavotto.rendercore import facade

    res = ve.propose_memory(_canvas(), vp.validate_ops(_flag_ops(), _canvas())["ops"])
    shapes = [o for o in res["changed"] if o["type"] == "shape"]
    assert len(shapes) == 6
    w_mm = max(o["x"] + o["w"] for o in shapes) + 4
    h_mm = max(o["y"] + o["h"] for o in shapes) + 4
    pdf = tmp_path / "blank.pdf"
    doc = pikepdf.new()
    doc.add_blank_page(page_size=(w_mm / 25.4 * 72, h_mm / 25.4 * 72))
    doc.save(pdf)
    facade.annotate_asset(pdf, None, [agentobjects.to_export_object(o) for o in shapes])
    png = tmp_path / "flag.png"
    facade.render_preview_png(pdf, 1200, png)
    img = np.asarray(Image.open(io.BytesIO(png.read_bytes())).convert("RGB")).astype(int)
    red = (
        (abs(img[:, :, 0] - 0xDE) < 8)
        & (abs(img[:, :, 1] - 0x29) < 8)
        & (abs(img[:, :, 2] - 0x10) < 8)
    )
    gold = (img[:, :, 0] > 240) & (abs(img[:, :, 1] - 0xDE) < 8) & (img[:, :, 2] < 8)
    px_per_mm = img.shape[1] / w_mm
    # 红底面积 ≈ 30 × 20 mm 减去星的面积；黄色五颗星面积之和 = 大星 + 4 颗小星（正五角星面积 ≈ 0.2 倍外接圆面积 × 2.5 ……按范围查）
    assert red.sum() / px_per_mm**2 == pytest.approx(FLAG_W * FLAG_H, rel=0.15)
    assert 4 < gold.sum() / px_per_mm**2 < 60
    # 大星的黄色重心在大星中心上（距旗面左上角 (5, 5) mm）
    x0 = min(o["x"] for o in shapes if o["w"] == FLAG_W)
    y0 = min(o["y"] for o in shapes if o["w"] == FLAG_W)
    ys, xs = np.where(gold[:, : int((x0 + 9) * px_per_mm)])
    assert (
        abs(xs.mean() / px_per_mm - (x0 + 5)) < 1.0 and abs(ys.mean() / px_per_mm - (y0 + 5)) < 1.0
    )


def test_model_nulls_for_absent_optional_keys_are_ignored():
    """真机 2026-12-09：模型给 add 操作写了 `"frame": null`，整批被拒、什么都没画；null 当没写（只对模型回包这一路）。"""
    ops = _flag_ops()
    ops["ops"][0]["frame"] = None
    ops["ops"][0]["items"][1]["rotationDeg"] = None
    out = vp.validate_ops(ops, _canvas())
    assert out["unhandled"] == [] and len(out["ops"]) == 1
    # 直接给补丁（插件 / ops 模式）仍是严格闭集
    strict = ve.propose_memory(
        _canvas(), [{"op": "add", "frame": None, "items": ops["ops"][0]["items"]}]
    )
    assert not strict["ok"] and strict["errors"][0]["code"] == "bad_op"


def test_rotated_shape_anchors_agree_between_one_batch_and_two():
    """Codex P1：同批里的旋转形状，别的条目锚在它边上用的是旋转后的外接框（与分两批、锚到画布已有对象同一口径）。"""
    rect = {
        "kind": "shape",
        "name": "bar",
        "shape": "rect",
        "at": _at(30, 30),
        "size_mm": [20, 4],
        "rotationDeg": 90,
        "fill": "#DE2910",
    }
    arrow = {
        "kind": "arrow",
        "name": "pt",
        "from": {"anchor": {"item": {"name": "bar", "point": "e"}}, "offset_mm": [6, 0]},
        "to": {"anchor": {"item": {"name": "bar", "point": "e"}}},
    }
    one = ve.propose_memory(_canvas(), [{"op": "add", "items": [rect, arrow]}])
    assert one["ok"], one
    first = ve.propose_memory(_canvas(), [{"op": "add", "items": [rect]}])
    shown = {
        **next(o for o in first["changed"] if o["type"] == "shape"),
        "name": "bar",
    }  # 落地后按显示名引用
    canvas2 = _canvas()
    canvas2["objects"] = [*canvas2["objects"], shown]
    two = ve.propose_memory(canvas2, [{"op": "add", "items": [arrow]}])
    assert two["ok"], two
    tip = lambda r: next(o for o in r["changed"] if o["type"] == "arrow")  # noqa: E731
    a1, a2 = tip(one), tip(two)
    assert (a1["x"], a1["y"], a1["w"], a1["h"]) == pytest.approx(
        (a2["x"], a2["y"], a2["w"], a2["h"]), abs=1e-6
    )
    # 旋转 90° 后 20×4 变成 4×20：e 点在中心右边 2 mm（不是未旋转时的 10 mm）
    cx = shown["x"] + shown["w"] / 2
    assert a1["x"] + a1["w"] >= cx + 2 - 1e-6 and a1["x"] <= cx + 2 + 6 + 1e-6
