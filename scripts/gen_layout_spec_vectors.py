#!/usr/bin/env python3
"""生成 / 校对 `tests/golden/layout_spec_vectors.json` 里每条向量的 `expected`。

整页预检的画布 spec 有两个拼法：Python 的 `engine/layoutexport.canvas_spec`（给 MCP 的整页预检）与
TypeScript 的 `web/src/lib/preflight.ts buildSpec`（给画布与导出对话框）。同一份向量两边各跑一遍：

    python scripts/gen_layout_spec_vectors.py            # 校对（有分歧就非零退出）
    python scripts/gen_layout_spec_vectors.py --write    # 按 Python 侧重新生成（之后必须读 diff、并让 vitest 也绿）

只比**几何与事实类字段**（页面、每张子图的 id / 名字 / 矩形 / 缩放 / 整图矩形 / 变换 / 隐藏、文字的字号 / 族 / 矩形、
对象的类型 / 矩形 / 描边宽度）；manifest、素材状态等来自运行时的字段不在内。"""

from __future__ import annotations

import json
import sys
from pathlib import Path

# Windows 上 stdout / stderr 被重定向成管道时会退回系统区域编码，打印中文就会 UnicodeEncodeError。
for _stream in (sys.stdout, sys.stderr):
    if hasattr(_stream, "reconfigure"):
        _stream.reconfigure(encoding="utf-8", errors="replace")

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from tavotto.engine import layoutexport as lx  # noqa: E402

OUT = ROOT / "tests" / "golden" / "layout_spec_vectors.json"
PANEL_KEYS = (
    "id",
    "name",
    "kind",
    "rect_mm",
    "scale",
    "px_w",
    "raster_kind",
    "figure_rect_mm",
    "transformed",
    "hidden",
)
TEXT_KEYS = ("id", "text", "size_pt", "bold", "font_family", "rect_mm", "hidden")
OBJECT_KEYS = ("id", "type", "rect_mm", "hidden", "stroke_pt")


def _pick(d: dict, keys: tuple[str, ...]) -> dict:
    return {k: d[k] for k in keys if d.get(k) is not None}


def project(spec: dict) -> dict:
    """spec → 向量里比的那一部分（缺席 / null 同义，两侧一致地丢掉）。"""
    return {
        "page": spec["page"],
        "panels": [_pick(p, PANEL_KEYS) for p in spec["panels"]],
        "texts": [_pick(t, TEXT_KEYS) for t in spec["texts"]],
        "objects": [_pick(o, OBJECT_KEYS) for o in spec["objects"]],
    }


def python_spec(doc: dict) -> dict:
    canvas = {"id": "c", "page": doc["page"], "objects": doc["objects"]}
    plans = [
        lx.PanelPlan(
            o["id"],
            o["fileId"],
            o.get("name") or o["fileId"],
            "static",
            kind=o["fileKind"] if o["fileKind"] == "raster" else "pdf",
        )
        for o in doc["objects"]
        if o.get("type") == "panel"
    ]
    return lx.canvas_spec(canvas, plans, {})


def main(argv: list[str]) -> int:
    data = json.loads(OUT.read_text(encoding="utf-8"))
    bad = 0
    for v in data["vectors"]:
        got = project(python_spec(v["doc"]))
        if "--write" in argv:
            v["expected"] = got
        elif v.get("expected") != got:
            bad += 1
            print("分歧:", v["name"])
    if "--write" in argv:
        OUT.write_text(json.dumps(data, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
