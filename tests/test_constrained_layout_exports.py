"""在会重排的原生色条样例中，按各次绘制自己的坐标系核对数据，不把布局差异抹掉。

CompatBench 仍保留完整画面的 fidelity 缺口。这里单独核 6×6 矩阵的每个色块、色条与
另一子图的折线。预期值取自样例原数组和独立解释器的原生颜色表，不取上一帧的像素。
"""

from __future__ import annotations

import base64
import io
import json
import re
import subprocess
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest
from PIL import Image

from support.previewkit import preview_file
from tavotto import pdfbackend
from tavotto.engine import pool

STEM = "ax_constrained_layout"
SOURCE = Path(__file__).parent / "compat/cases/axes_layout/al_layout_engines.py"
IMAGE = "axes_0.images_0"


def _palettes(python, cwd):
    # imshow 的整型转换向下取整，色条由 QuadMesh 绘制，端点四舍五入。
    code = """
import json
from matplotlib import colormaps

def colors(cmap):
    return {
        "grid": cmap([i / 35 for i in range(36)], bytes=True).tolist(),
        "ends": (255 * cmap([0., 1.])).round().astype(int).tolist(),
    }
print(json.dumps({k: colors(colormaps[k]) for k in ("viridis", "plasma")}))
"""
    return json.loads(subprocess.check_output([python, "-I", "-c", code], cwd=cwd))


def _grid(im, expected, box=(0, 0, 1, 1)):
    x, y, w, h = box
    assert len(expected) == 36 and w > 0 and h > 0
    frame = im.convert("RGBA")
    for i, pixel in enumerate(expected):
        row, col = divmod(i, 6)
        u = int((x + (col + 0.5) * w / 6) * im.width)
        v = int((y + (row + 0.5) * h / 6) * im.height)
        assert 0 <= u < im.width and 0 <= v < im.height
        assert frame.getpixel((u, v)) == tuple(pixel), (row, col)


def _svg_data(path, palette):
    root = ET.parse(path).getroot()
    nodes = [e for e in root.iter() if e.get("id")]
    ids = {e.get("id"): e for e in nodes}
    assert len(ids) == len(nodes)

    # 内嵌 PNG 的行序与最终 SVG 相反。检查变换本身，再按显示方向取色。
    def bitmap(node):
        assert node.attrib["transform"] == f"scale(1 -1) translate(0 -{node.attrib['height']})"
        data = node.attrib["{http://www.w3.org/1999/xlink}href"]
        assert data.startswith("data:image/png;base64,")
        with Image.open(io.BytesIO(base64.b64decode(data.split(",", 1)[1]))) as im:
            return im.convert("RGBA").transpose(Image.Transpose.FLIP_TOP_BOTTOM)

    _grid(bitmap(ids[IMAGE]), palette["grid"])
    (stripe,) = ids["axes_2"].iterfind(".//{*}image")
    bar = bitmap(stripe)
    for v, pixel in zip((bar.height - 1, 0), palette["ends"], strict=True):
        assert bar.getpixel((bar.width // 2, v)) == tuple(pixel)

    # 折线由 [1, 3, 2] 与默认 5% 留白确定。直接解码实际路径和当前 SVG 的裁剪框。
    (line,) = ids["axes_1.lines_0"].iterfind("{*}path")
    clip = re.fullmatch(r"url\(#(.+)\)", line.attrib["clip-path"])
    assert clip
    (rect,) = ids[clip[1]].iterfind("{*}rect")
    x, y, w, h = (float(rect.attrib[k]) for k in ("x", "y", "width", "height"))
    assert w > 0 and h > 0
    op, x0, y0, op1, x1, y1, op2, x2, y2 = line.attrib["d"].split()
    assert (op, op1, op2) == ("M", "L", "L")
    # 矩形和路径分别四舍五入到小数点后六位，误差按两端的舍入上界算。
    for i, (u, v) in enumerate(((x0, y0), (x1, y1), (x2, y2))):
        assert float(u) == pytest.approx(x + w * (i + 0.1) / 2.2, abs=2e-6)
        assert float(v) == pytest.approx(y + h * (3.1 - (1, 3, 2)[i]) / 2.2, abs=2e-6)


def test_constrained_image_and_series_survive_edit_export_and_undo(tmp_path):
    try:
        python = pool.find_worker_python()
    except pool.WorkerError:
        pytest.skip("matplotlib worker unavailable")
    colors = _palettes(python, tmp_path)
    script = tmp_path / SOURCE.name
    script.write_bytes(SOURCE.read_bytes())
    worker = pool.one_shot(script.name, str(tmp_path), "main")
    try:
        worker.ensure_built()
        edits = [{"gid": IMAGE, "prop": "cmap", "value": "plasma"}]
        for i, (patches, cmap) in enumerate((([], "viridis"), (edits, "plasma"), ([], "viridis"))):
            if i == 0:
                # 必须用首次发布的产物，再调一次 override 会遮掉首帧问题。
                manifest = json.loads(preview_file(worker.out_dir, STEM, ".json").read_bytes())
            else:
                reply = worker.override(STEM, patches)
                assert not reply["warnings"] and not reply.get("unrestored")
                manifest = reply["manifest"]
            items = {e["gid"]: e for e in manifest["elements"]}
            attrs = {
                gid: {p["prop"]: p["value"] for p in items[gid]["editable"]}
                for gid in ("axes_0", "axes_1", IMAGE, "axes_2.colorbar")
            }
            assert attrs["axes_0"]["xlim"] == [-0.5, 5.5]
            assert attrs["axes_0"]["ylim"] == [5.5, -0.5]
            assert attrs["axes_1"]["xlim"] == [-0.1, 2.1]
            assert attrs["axes_1"]["ylim"] == [0.9, 3.1]
            for gid in (IMAGE, "axes_2.colorbar"):
                values = attrs[gid]
                assert (values["cmap"], values["vmin"], values["vmax"]) == (cmap, 0, 35)
            _svg_data(worker.svg_path(STEM), colors[cmap])
            pdf = tmp_path / f"output-{i}.pdf"
            pair = pdf.with_suffix(".svg")
            out = worker.export(STEM, patches, str(pdf), dpi=300, svg_path=str(pair))
            assert out["svg_pairing"] == "single_draw"
            _svg_data(pair, colors[cmap])
            svg = tmp_path / f"independent-{i}.svg"
            worker.export(STEM, patches, str(svg), fmt="svg", dpi=300)
            _svg_data(svg, colors[cmap])
            image = pdf.with_suffix(".png")
            worker.export(STEM, patches, str(image), fmt="png", dpi=300)
            page = tmp_path / f"page-{i}.png"
            pdfbackend.render_preview_png(pdf, 1400, page)
            for raster in (image, page):
                with Image.open(raster) as im:
                    _grid(im, colors[cmap]["grid"], items[IMAGE]["bbox"])
        assert script.read_bytes() == SOURCE.read_bytes()
    finally:
        pool.discard(worker)
