"""由 `hx_refs.REFS` 画参考图 PNG（本地真组件 + `hx_render`）。用法：

    TAVOTTO_FONTS_DIR=<批准字体目录> EVAL_PRO_SRC=<pro 源码> python scripts/eval/harness/hx_build_refs.py [--out DIR] [--only ID] [--sheet 合图.png]

PNG 不画示意图框（参考图是「论文里的一张小图」的样子），只画图元与标签；长边 1000 px。
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import hx_common as C  # noqa: E402
import hx_refs  # noqa: E402
import hx_render  # noqa: E402

for _stream in (
    sys.stdout,
    sys.stderr,
):  # Windows 上被捕获 / 重定向时钉成 UTF-8（tests/test_windows_regressions.py）
    if hasattr(_stream, "reconfigure"):
        _stream.reconfigure(encoding="utf-8", errors="replace")

FRAME_PREFIX = ("示意图框",)


def build_objects(r: dict) -> list[dict]:
    res = C.propose(C.base_canvas(with_tag=False), r["items"])
    if not res.get("ok"):
        raise SystemExit(f"{r['id']}: 标准答案落不了地：{res.get('code')} {res.get('errors')}")
    return res["objects"]


def bbox(objs: list[dict]) -> tuple[float, float, float, float]:
    xs0 = [o["x"] for o in objs]
    ys0 = [o["y"] for o in objs]
    xs1 = [o["x"] + o["w"] for o in objs]
    ys1 = [o["y"] + o["h"] for o in objs]
    return min(xs0), min(ys0), max(xs1), max(ys1)


def crop_for(objs: list[dict], page: dict, pad: float = 4.0) -> tuple[float, float, float, float]:
    """裁到内容外接框（不含示意图框）加边距，参考图才不会一大片空白。"""
    inner = [o for o in objs if not str(o.get("name") or "").startswith(FRAME_PREFIX)]
    x0, y0, x1, y1 = bbox(inner)
    x0, y0 = max(0.0, x0 - pad), max(0.0, y0 - pad)
    x1, y1 = min(float(page["w"]), x1 + pad), min(float(page["h"]), y1 + pad)
    return x0, y0, x1 - x0, y1 - y0


def render_ref(r: dict, out: Path | None) -> tuple:
    objs = build_objects(r)
    crop = crop_for(objs, hx_refs.PAGE)
    arr = hx_render.render_png(objs, hx_refs.PAGE, out, crop=crop, hide_names=FRAME_PREFIX)
    return arr, crop, objs


#: 自绘（我们自己画的）随仓库许可、不另作许可承诺（维护者 2026-11-30）；第三方素材只收白名单里的许可（ADR 0223 §6.1，沿用 0222 的口径）
OWN_LICENSE = "repo-license"
THIRD_PARTY_LICENSES = ("CC0-1.0", "PD")
RENDERER = "hx_render.py（matplotlib Agg，Noto Sans SC Regular，长边 1000 px）"
SVG_RENDERER = "rsvg-convert -w 1000（开发机工具；字体用系统中文字体，字节不保证跨机器一致）"


def write_provenance(r: dict, png: Path) -> Path:
    foreign = r["style"] == "foreign"
    inputs = (
        {"svg_sha256": C.sha256_file(HERE / r["svg"]), "renderer": SVG_RENDERER}
        if foreign
        else {
            "items_sha256": C.items_sha256(r["items"]),
            "pro_commit": C.pro_commit(),
            "renderer": RENDERER,
        }
    )
    prov = {
        "id": r["id"],
        "file": png.name,
        "sha256": C.sha256_file(png),
        "style": r["style"],
        **({"style_note": r["style_note"]} if foreign else {}),
        "source": "self-drawn",
        "author": "Tavotto 项目自绘（"
        + ("手写 SVG，不用内置图元" if foreign else "用内置图元组合渲染")
        + "）",
        "license": OWN_LICENSE,
        "acquired": "2026-11-30",
        "generator": "scripts/eval/harness/"
        + ("hx_foreign_svgs.py + hx_build_refs.py" if foreign else "hx_build_refs.py"),
        "generator_inputs": inputs,
        "notes": (
            "PNG 是 foreign/<id>.svg 的光栅化；SVG 入库。"
            if foreign
            else "PNG 只是渲染产物，入库的是它和条目批；几何由高级版组件现场重新生成。字节不保证跨机器逐位一致（字体 / freetype），评测比的是同一次运行里重画的参考。"
        ),
    }
    p = png.with_name(png.stem + ".provenance.json")
    p.write_text(json.dumps(prov, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    return p


def render_foreign(r: dict, out: Path):
    import subprocess

    import numpy as np
    from PIL import Image

    subprocess.run(["rsvg-convert", "-w", "1000", str(HERE / r["svg"]), "-o", str(out)], check=True)
    return np.asarray(Image.open(out).convert("RGB")).copy()


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=str(HERE / "refs"))
    ap.add_argument("--only")
    ap.add_argument("--sheet")
    a = ap.parse_args()
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    tiles = []
    for r in hx_refs.REFS:
        if a.only and not r["id"].startswith(a.only):
            continue
        if r["style"] == "foreign":
            arr = render_foreign(r, out / f"{r['id']}.png")
            print(f"{r['id']}  foreign svg")
        else:
            arr, crop, objs = render_ref(r, out / f"{r['id']}.png")
            print(f"{r['id']}  {len(objs)} 对象  crop={[round(v, 1) for v in crop]}")
        write_provenance(r, out / f"{r['id']}.png")
        tiles.append((r, arr))
    if a.sheet:
        import matplotlib.pyplot as plt

        cols = 3
        rows = (len(tiles) + cols - 1) // cols
        fig, axs = plt.subplots(rows, cols, figsize=(cols * 6, rows * 4.2), dpi=70)
        for ax in axs.flat:
            ax.axis("off")
        for ax, (r, arr) in zip(axs.flat, tiles):
            ax.imshow(arr)
            ax.set_title(f"{r['id']} [{r['tier']}]", fontsize=9)
        fig.tight_layout()
        fig.savefig(a.sheet)
    return 0


if __name__ == "__main__":
    sys.exit(main())
