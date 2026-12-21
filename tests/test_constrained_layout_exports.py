"""在会重排的原生色条样例中，按各次绘制自己的坐标系核对数据，不把布局差异抹掉。

核对 6×6 矩阵的每个色块、色条与另一子图的折线，并用脚本首次原生保存的结果
检查 PDF、PNG 像素和 SVG 裁切框。预期值取自样例原数组和独立解释器的原生颜色表。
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
from PIL import Image, ImageChops

from support.previewkit import preview_file
from tavotto import pdfbackend
from tavotto.engine import pool

STEM = "ax_constrained_layout"
SOURCE = Path(__file__).parent / "compat/cases/axes_layout/al_layout_engines.py"
IMAGE = "axes_0.images_0"


def _first_saves(python, target):
    """A new Figure for each requested format, at the fixture's real save point."""
    target.mkdir()
    code = """
import runpy
import sys
from pathlib import Path

import matplotlib as mpl
mpl.use("Agg")
from matplotlib import pyplot as plt
from matplotlib.figure import Figure

script, stem = sys.argv[1:]
native = Figure.savefig
main = runpy.run_path(script)["main"]

def save(fig, filename, *args, **kwargs):
    if filename != stem + ".pdf":
        return native(fig, filename, *args, **kwargs)
    if cmap != "viridis":
        fig.get_axes()[0].images[0].set_cmap(cmap)
    preview = fmt == "preview.png"
    path = Path(cmap + "." + fmt)
    assert not path.exists()
    # Match the actual export settings, including TrueType PDF fonts.
    with mpl.rc_context({"pdf.fonttype": 42}):
        return native(fig, path, dpi=640 / fig.get_figwidth() if preview else 300)

Figure.savefig = save
for cmap in ("viridis", "plasma"):
    for fmt in ("pdf", "png", "svg", "preview.png"):
        main()
        plt.close("all")
        assert Path(cmap + "." + fmt).is_file()
"""
    subprocess.run(
        [python, "-I", "-c", code, str(SOURCE.resolve()), STEM],
        cwd=target,
        check=True,
        timeout=120,
    )


def _same_pixels(actual, expected):
    with Image.open(actual) as left, Image.open(expected) as right:
        assert left.size == right.size
        delta = ImageChops.difference(left.convert("RGBA"), right.convert("RGBA"))
        assert delta.getextrema() == ((0, 0),) * 4


def _clips(path):
    # SVG for PDF sources measures text with PDF metrics. Layout itself must
    # still use the original SVG renderer's geometry (ADR 0098).
    clips = ET.parse(path).findall(".//{*}clipPath/{*}rect")
    assert len(clips) >= 2
    return [tuple(r.attrib[k] for k in ("x", "y", "width", "height")) for r in clips]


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


@pytest.fixture(scope="module")
def worker_python():
    try:
        return pool.find_worker_python()
    except pool.WorkerError:
        pytest.skip("matplotlib worker unavailable")


def test_constrained_image_and_series_survive_edit_export_and_undo(tmp_path, worker_python):
    colors = _palettes(worker_python, tmp_path)
    target = tmp_path / "first"
    _first_saves(worker_python, target)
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
            if i == 0:
                initial = manifest["elements"]
            elif i == 2:
                assert manifest["elements"] == initial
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
            _same_pixels(worker.render_png(STEM, 640), target / (cmap + ".preview.png"))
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
            reference = target / (cmap + ".page.png")
            pdfbackend.render_preview_png(target / (cmap + ".pdf"), 1400, reference)
            _same_pixels(page, reference)
            _same_pixels(image, target / (cmap + ".png"))
            assert _clips(svg) == _clips(target / (cmap + ".svg"))
            for raster in (image, page):
                with Image.open(raster) as im:
                    _grid(im, colors[cmap]["grid"], items[IMAGE]["bbox"])
        assert script.read_bytes() == SOURCE.read_bytes()
    finally:
        pool.discard(worker)


def test_moved_colorbar_and_subplot_survive_resize_replay_and_undo(tmp_path, worker_python):
    script = tmp_path / SOURCE.name
    script.write_bytes(SOURCE.read_bytes())
    bar = [0.41, 0.15, 0.028, 0.71]
    panel = [0.62, 0.15, 0.31, 0.70]
    changes = [
        {"gid": "axes_2", "prop": "position", "value": bar},
        {"gid": "axes_1", "prop": "position", "value": panel},
        {"gid": "figure", "prop": "size_mm", "value": [139.7, 80.0]},
        {"gid": "axes_2.colorbar", "prop": "extend", "value": "both"},
    ]

    def render(worker, patches):
        reply = worker.override(STEM, patches)
        assert not reply["warnings"] and not reply.get("unrestored")
        return reply["manifest"]["elements"]

    worker = pool.one_shot(script.name, str(tmp_path), "main")
    try:
        worker.ensure_built()
        initial = json.loads(preview_file(worker.out_dir, STEM, ".json").read_bytes())
        for end in range(1, len(changes) + 1):
            edited = render(worker, changes[:end])
        axis = next(e for e in edited if e["gid"] == "axes_1")
        position = next(p["value"] for p in axis["editable"] if p["prop"] == "position")
        assert position == pytest.approx(panel, abs=1e-12)
        svg = tmp_path / "moved.svg"
        worker.export(STEM, changes, str(svg), fmt="svg", dpi=300)
        # The inner strip shrinks to leave room for both tips. The full outline
        # in the exported SVG must occupy the rectangle the user requested.
        root = ET.parse(svg).getroot()
        _, _, width, height = map(float, root.attrib["viewBox"].split())
        paths = root.findall(".//{*}g[@id='axes_2']/{*}g/{*}path")
        (outline,) = [p.get("d").split() for p in paths if p.get("d", "").count("L") == 6]
        assert outline[0] == "M" and outline[-1].lower() == "z"
        xs = [float(x) / width for x in outline[1:-1:3]]
        ys = [1 - float(y) / height for y in outline[2:-1:3]]
        assert [min(xs), min(ys), max(xs) - min(xs), max(ys) - min(ys)] == pytest.approx(
            bar, abs=1e-8
        )
        assert render(worker, []) == initial["elements"]
    finally:
        pool.discard(worker)

    fresh = pool.one_shot(script.name, str(tmp_path), "main")
    try:
        fresh.ensure_built()
        assert render(fresh, changes) == edited
    finally:
        pool.discard(fresh)


def test_layout_passes_are_scoped_and_roll_back_on_refusal(tmp_path, worker_python):
    engine_dir = Path(__file__).resolve().parents[1] / "src" / "tavotto" / "engine"
    code = """
import gc
import sys
import warnings
import weakref
from unittest.mock import patch

import matplotlib as mpl
mpl.use("Agg")
from matplotlib.figure import Figure
from matplotlib.layout_engine import ConstrainedLayoutEngine

sys.path.insert(0, sys.argv[1])
from axestraversal import ordered_axes
import pathgeom


def make(engine):
    f = Figure(figsize=(4.6, 2.2), layout=engine)
    a, b = f.subplots(1, 2)
    im = a.imshow([[1, 2], [3, 4]])
    f.colorbar(im, ax=a)
    b.set_title("data")
    return f


def prepare(f, count=1, passthrough=False):
    pathgeom.stabilize_captured_layouts(
        {"item": f}, {"item": [{}] * count}, (id(f),) if passthrough else (),
        ordered_axes=ordered_axes,
    )


def positions(f):
    return [(a.get_position(original=True).bounds, a._position.bounds) for a in ordered_axes(f)[0]]


class Custom(ConstrainedLayoutEngine):
    pass


for case in ("manual", "multiple", "passthrough", "custom", "instance", "inset", "locator"):
    e = Custom() if case == "custom" else ConstrainedLayoutEngine()
    f = make(e)
    if case == "manual":
        f.get_axes()[1].set_position([.52, .22, .31, .58])
    if case == "inset":
        f.add_axes([.21, .1, .05, .11])
    if case == "locator":
        f.get_axes()[-1].set_axes_locator(lambda a, renderer: a.get_position(original=True))
    if case == "instance":
        native = e.execute
        e.execute = lambda f: native(f)
    before = e.execute
    prepare(f, 2 if case == "multiple" else 1, case == "passthrough")
    assert e.execute == before, case

for compressed in (True, False):
    engine = ConstrainedLayoutEngine(compress=compressed)
    fig = make(engine)
    prepare(fig)
    assert engine.execute != ConstrainedLayoutEngine.execute.__get__(engine)
    engine.execute(fig)
    first = positions(fig)
    engine.execute(fig)
    assert positions(fig) == first

e = ConstrainedLayoutEngine()
f = make(e)
other = make(e)
control = make(ConstrainedLayoutEngine())
prepare(f)
e.execute(f)
expected = positions(f)
prepare(f)  # Do not replace the seed with the already-solved layout.
for _ in range(2):
    e.execute(f)
    assert positions(f) == expected
    e.execute(other)
    control.get_layout_engine().execute(control)
    assert positions(other) == positions(control)

# A shared engine must not retain a closed Figure through an Axes in its saved inputs.
def temporary_figure():
    temporary = make(e)
    prepare(temporary)
    e.execute(temporary)
    return weakref.ref(temporary), weakref.ref(temporary.get_axes()[0])

refs = temporary_figure()
gc.collect()
assert all(ref() is None for ref in refs)

# Cannot fit any axes. The attempted pass must leave the old layout intact.
f.set_size_inches(.2, .1)
with warnings.catch_warnings(record=True) as caught:
    warnings.simplefilter("always")
    e.execute(f)
assert any("collapsed" in str(w.message) for w in caught)
assert positions(f) == expected
f.set_size_inches(4.6, 2.2)
with patch.object(f.get_axes()[1], "get_tightbbox", side_effect=RuntimeError("probe")):
    try:
        e.execute(f)
    except RuntimeError as error:
        assert str(error) == "probe"
    else:
        raise AssertionError("error swallowed")
assert positions(f) == expected
e.execute(f)
assert positions(f) == expected
# Explicit moves after capture remain outside the automatic layout.
a = f.get_axes()[1]
a.set_position([.53, .1, .37, .67])
manual = a.get_position(original=True).bounds
e.execute(f)
assert not a.get_in_layout() and a.get_position(original=True).bounds == manual
"""
    subprocess.run(
        [worker_python, "-I", "-c", code, str(engine_dir)], cwd=tmp_path, check=True, timeout=120
    )
