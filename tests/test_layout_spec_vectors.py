"""整页预检的画布 spec 同源向量（`engine/layoutexport.canvas_spec` ↔ `web/src/lib/preflight.ts buildSpec`）。

`tests/golden/layout_spec_vectors.json` 的 `expected` 由 `scripts/gen_layout_spec_vectors.py --write` 按 Python 侧生成，
vitest（`web/src/lib/preflight.layoutSpec.test.ts`）读同一份。这里钉两件事：向量与 Python 现状一致；
向量真的覆盖了会分叉的几个口径（旋转包围盒、字体族回落、描边、裁剪 / 旋转 / 隐藏的面板）。"""

from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

import gen_layout_spec_vectors as gen  # noqa: E402

VECTORS = json.loads(gen.OUT.read_text(encoding="utf-8"))["vectors"]


def test_vectors_match_the_python_side():
    for v in VECTORS:
        assert gen.project(gen.python_spec(v["doc"])) == v["expected"], v["name"]


def test_vectors_cover_the_divergence_prone_cases():
    by = {v["name"]: v["expected"] for v in VECTORS}
    texts = {t["id"]: t for t in by["texts-rotation-family-hidden"]["texts"]}
    assert texts["t2"]["rect_mm"][2] < 40  # 旋转 30° 之后占的是包围盒，不是原框
    assert texts["t3"]["font_family"] == "serif"  # 不认识的族回落到画布默认
    assert by["texts-rotation-family-hidden"]["page"]["margin_mm"] == 5
    strokes = {o["id"]: o.get("stroke_pt") for o in by["canvas-strokes"]["objects"]}
    assert strokes["a1"] == 0.1 and strokes["s2"] == 0.25 and strokes["p1"] == 0.2
    assert strokes["s1"] is None and strokes["p2"] is None and strokes["s3"] is None
    panels = {p["id"]: p for p in by["panels-crop-rotation-scale"]["panels"]}
    assert (
        panels["pb"]["figure_rect_mm"] == [92.0, -2.0, 80.0, 60.0] and panels["pb"]["px_w"] == 1200
    )
    assert panels["pc"]["transformed"] is True and panels["pc"]["scale"] == 1.25
    assert panels["pd"]["hidden"] is True


def test_user_confirmed_raster_kind_is_carried_into_the_spec():
    """`preflight.ts rasterKindFact`：`rasterKind` 在闭集内 → `{status, basis: "user"}`；闭集外 / 缺席 → 不写这个键。"""
    by = {
        p["id"]: p
        for p in next(v for v in VECTORS if v["name"].startswith("raster-kind"))["expected"][
            "panels"
        ]
    }
    assert by["r1"]["raster_kind"] == {"status": "line_art", "basis": "user"}
    assert by["r2"]["raster_kind"] == {"status": "combination", "basis": "user"}
    assert by["r3"]["raster_kind"] == {"status": "photo", "basis": "user"}
    assert "raster_kind" not in by["r4"] and "raster_kind" not in by["r5"]
    assert by["r1"]["kind"] == "raster"
