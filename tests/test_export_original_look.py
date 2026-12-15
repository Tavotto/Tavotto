"""ADR 0028 §6（2026-12-13）：原图导出套用画布上的裁剪 / 旋转 / 翻转 / 透明度——所见即所得。

`original.crop / rotation / flip_h / flip_v / opacity` 原样落进合成路径的面板节点（`plan._panel_node`），顺序只在
`rendercore.placement.place`。判别用例：同一张图按原图导出，与「页面 = 图在页面上的框、面板铺满」的整版导出
逐像素相同（两条路是同一条 RenderCore 合成，几何只有一份）。全缺省 = 请求与输出与从前逐字节相同。
"""

from __future__ import annotations

from pathlib import Path

import pymupdf
import pytest

from tavotto import app as m
from tavotto.engine import epsoverlay, exportjob, exportreq

PX_W, PX_H = 120, 80
DPI = 300.0
W_MM, H_MM = PX_W * 25.4 / DPI, PX_H * 25.4 / DPI


@pytest.fixture
def env(tmp_path, monkeypatch):
    """不对称的 120 × 80 位图（300 dpi）：左上 40 × 20 红、右下 40 × 20 蓝，其余白——旋转 / 翻转错了一眼看得出。"""
    figs = tmp_path / "figs"
    figs.mkdir()
    pix = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, PX_W, PX_H), False)
    pix.set_rect(pix.irect, (255, 255, 255))
    pix.set_rect(pymupdf.IRect(0, 0, 40, 20), (255, 0, 0))
    pix.set_rect(pymupdf.IRect(80, 60, 120, 80), (0, 0, 255))
    pix.set_dpi(int(DPI), int(DPI))
    pix.save(figs / "r1.png")
    monkeypatch.setattr(m, "EXPORT_DIR", tmp_path / "exports")
    m.open_project(str(figs))
    exportjob.reset_for_tests()
    m.app.config["TESTING"] = True
    return m.app.test_client(), figs


def _original(formats, **look):
    return {
        "scope": "original",
        "filename": "R",
        "formats": formats,
        "original": {
            "figure_id": "r1.png",
            "w_mm": W_MM,
            "h_mm": H_MM,
            "px_w": PX_W,
            "px_h": PX_H,
            "source_kind": "raster",
            **look,
        },
    }


def _canvas(formats, box, ppi, **look):
    w, h = box
    panel = {"type": "panel", "id": "r1.png", "x_mm": 0, "y_mm": 0, "w_mm": w, "h_mm": h, **look}
    return {
        "scope": "canvas",
        "filename": "C",
        "formats": formats,
        "ppi": ppi,
        "canvas": {"page_w_mm": w, "page_h_mm": h, "objects": [panel]},
    }


def _post(client, spec):
    resp = client.post("/api/export", json=spec)
    return resp.status_code, resp.get_json()


def _out(body, fmt):
    return next(o for o in body["outputs"] if o["format"] == fmt)


def _path(body, fmt) -> Path:
    return Path(body["export_dir"]) / _out(body, fmt)["name"]


def _pixels(path: Path) -> tuple[int, int, bytes]:
    pix = pymupdf.Pixmap(str(path))
    if pix.alpha:
        pix = pymupdf.Pixmap(pix, 0)
    return pix.width, pix.height, bytes(pix.samples)


# ------------------------------- 请求 --------------------------------------


def test_absent_look_parses_to_the_same_request_and_identity():
    base = {"figure_id": "r1.png", "w_mm": 10, "h_mm": 5}
    a = exportreq._original_source(base)
    assert not a.has_look and a.look_fields() == {}
    neutral = {
        "crop": {"x": 0, "y": 0, "w": 1, "h": 1},
        "rotation": 0,
        "flip_h": False,
        "opacity": 1,
    }
    assert exportreq._original_source({**base, **neutral}) == a
    mk = lambda extra: exportreq.normalize(  # noqa: E731
        {"scope": "original", "filename": "F", "formats": ["pdf"], "original": {**base, **extra}}
    )
    ref = exportreq.render_plan_ref(mk({}), [])
    assert exportreq.render_plan_ref(mk(neutral), []) == ref
    for extra in (
        {"crop": {"x": 0.1, "y": 0, "w": 0.5, "h": 1}},
        {"rotation": 90},
        {"flip_v": True},
        {"opacity": 0.5},
    ):
        assert exportreq.render_plan_ref(mk(extra), []) != ref, extra


def test_merge_page_identity_carries_the_look():
    page = {"figure_id": "r1.png", "w_mm": 10, "h_mm": 5}
    mk = lambda extra: exportreq.normalize(  # noqa: E731
        {
            "scope": "original",
            "filename": "F",
            "formats": ["pdf"],
            "merge_pdf": {"pages": [{**page, **extra}]},
        }
    )
    assert exportreq.render_plan_ref(mk({"rotation": 90}), []) != exportreq.render_plan_ref(
        mk({}), []
    )


def test_merge_identity_and_output_include_the_mask_on_a_later_page(env):
    """同一张翻转的照片在两页上，只有第二页裁掉右半边。"""
    client, _ = env
    base = _original(["pdf"], flip_h=True)
    page = base.pop("original")
    mask = {
        "type": "path",
        "x_mm": 0,
        "y_mm": 0,
        "w_mm": W_MM / 2,
        "h_mm": H_MM,
        "subpaths": [
            {"closed": True, "nodes": [{"p": [0, 0]}, {"p": [1, 0]}, {"p": [1, 1]}, {"p": [0, 1]}]}
        ],
    }
    plain = {**base, "merge_pdf": {"pages": [page, page]}}
    clipped = {**base, "merge_pdf": {"pages": [page, {**page, "clip": [mask]}]}}

    def plan(request):
        return exportreq.render_plan_ref(exportreq.normalize(request), [])["plan_identity"]

    assert plan(plain) != plan(clipped)
    status, body = _post(client, clipped)
    assert status == 200, body
    with pymupdf.open(_path(body, "pdf")) as pdf:
        first, second = [p.get_pixmap(dpi=int(DPI), alpha=False) for p in pdf]
        assert first.pixel(100, 10) == (255, 0, 0)
        assert second.pixel(100, 10) == (255, 255, 255)
        assert first.pixel(20, 70) == second.pixel(20, 70) == (0, 0, 255)
        # 白纸上看不出蒙版外是否被填白。把第二页叠到别的图上时，这里也要留空。
        assert pdf[1].get_pixmap(dpi=int(DPI), alpha=True).pixel(100, 10)[3] == 0


def test_page_is_the_cropped_rotated_box_plus_pad():
    src = exportreq._original_source(
        {
            "figure_id": "r1.png",
            "w_mm": 10,
            "h_mm": 6,
            "crop": {"x": 0.5, "y": 0, "w": 0.5, "h": 0.5},
            "rotation": 270,
            "pad_mm": [1, 0, 1, 0],
        }
    )
    assert src.box_mm == pytest.approx((3.0, 5.0))
    assert src.page_mm == pytest.approx((5.0, 5.0))


@pytest.mark.parametrize(
    "look",
    [
        {"crop": {"x": 0.6, "y": 0, "w": 0.5, "h": 1}},  # 越界（与 ir._crop 同一判据）
        {"crop": {"x": 0, "y": 0, "w": 0, "h": 1}},
        {"crop": [0, 0, 1, 1]},
        {"crop": {"x": "a", "y": 0, "w": 1, "h": 1}},
        {"rotation": 45},
        {"rotation": True},
        {"flip_h": "yes"},
        {"opacity": 1.5},
        {"opacity": float("nan")},
    ],
)
def test_bad_look_is_a_structured_request_error(look):
    with pytest.raises(exportreq.ExportRequestError) as e:
        exportreq._original_source({"figure_id": "r1.png", "w_mm": 10, "h_mm": 5, **look})
    assert e.value.code == "bad_look"
    assert "bad_look" in exportreq.ERROR_CODES


def test_look_needs_the_figure_size():
    with pytest.raises(exportreq.ExportRequestError) as e:
        exportreq._original_source({"figure_id": "r1.png", "rotation": 90})
    assert e.value.code == "bad_look"


# ------------------------------- 导出 --------------------------------------


@pytest.mark.parametrize(
    "look",
    [
        {"crop": {"x": 40 / PX_W, "y": 0, "w": 0.5, "h": 0.75}},
        {"rotation": 90, "flip_h": True},
        {
            "crop": {"x": 40 / PX_W, "y": 20 / PX_H, "w": 80 / PX_W, "h": 60 / PX_H},
            "rotation": 270,
            "flip_v": True,
        },
    ],
)
def test_original_with_look_equals_the_canvas_export_pixel_for_pixel(env, look):
    """所见即所得的判别：原图导出 == 页面恰为这张图的框的整版导出（源像素网格，不重采样）。"""
    client, _ = env
    status, body = _post(client, _original(["png"], **look))
    assert status == 200, body
    src = exportreq._original_source(_original(["png"], **look)["original"])
    status, cbody = _post(client, _canvas(["png"], src.box_mm, DPI, **look))
    assert status == 200, cbody
    a, b = _pixels(_path(body, "png")), _pixels(_path(cbody, "png"))
    assert a[:2] == b[:2]
    assert a == b


@pytest.mark.parametrize("transparent", [False, True])
@pytest.mark.parametrize("banded", [False, True])
def test_original_look_keeps_alpha_in_vectors_and_applies_the_raster_background_once(
    env, monkeypatch, transparent, banded
):
    """裁剪、翻转后再把原图放在别的底色上，透明和半透明区域都应留在原位。"""
    from PIL import Image

    from tavotto.rendercore import facade

    client, figs = env
    source = Image.new("RGBA", (PX_W, PX_H))
    source.paste((255, 0, 128, 128), (PX_W // 2, 0, PX_W, PX_H))
    source.save(figs / "cutout.png", dpi=(DPI, DPI))
    m.open_project(str(figs))
    look = {
        "crop": {"x": 0.1, "y": 0.125, "w": 0.8, "h": 0.75},
        "flip_h": True,
        "rotation": 90,
    }
    req = _original(["pdf", "svg", "png", "tiff"], figure_id="cutout.png", **look)
    if transparent:
        req["background"] = "transparent"
    if banded:
        monkeypatch.setattr(facade.host(), "max_pixels", 60 * 32)
    status, body = _post(client, req)
    assert status == 200 and body["status"] == "done", body
    # 裁后 96 × 60，水平翻转把右侧色块放到左侧，顺时针转后应位于顶部。
    for fmt in ("pdf", "svg"):
        assert _out(body, fmt)["background"] == ("page_transparent" if transparent else "as_source")
        with pymupdf.open(_path(body, fmt)) as doc:
            pix = doc[0].get_pixmap(dpi=int(DPI), alpha=True)
            assert pix.pixel(30, 72)[3] == 0, fmt
            assert pix.pixel(30, 24)[3] == pytest.approx(128, abs=2), fmt
    for fmt in ("png", "tiff"):
        with Image.open(_path(body, fmt)) as image:
            rgba = image.convert("RGBA")
            assert rgba.size == (60, 96)
            assert rgba.getpixel((30, 72))[3] == (0 if transparent else 255)
            top = (255, 0, 128, 128) if transparent else (255, 127, 191, 255)
            assert rgba.getpixel((30, 24)) == pytest.approx(top, abs=2)

    # 整版有自己的页面底色，不能跟着单图的默认策略变化。
    canvas = _canvas(
        ["pdf", "svg"], (60 * 25.4 / DPI, 96 * 25.4 / DPI), DPI, id="cutout.png", **look
    )
    canvas["background"] = "transparent" if transparent else "white"
    status, body = _post(client, canvas)
    assert status == 200 and body["status"] == "done", body
    for fmt in ("pdf", "svg"):
        with pymupdf.open(_path(body, fmt)) as doc:
            pix = doc[0].get_pixmap(dpi=int(DPI), alpha=True)
            assert pix.pixel(30, 72)[3] == (0 if transparent else 255), fmt


def test_crop_keeps_the_source_pixel_grid(env):
    """左边裁掉 40 px（像素对齐的裁剪）：输出 80 × 80 px，第 0 列是源第 40 列（白），右下角仍是蓝块。"""
    client, _ = env
    status, body = _post(
        client, _original(["png"], crop={"x": 40 / PX_W, "y": 0, "w": 80 / PX_W, "h": 1})
    )
    assert status == 200, body
    pix = pymupdf.Pixmap(str(_path(body, "png")))
    assert (pix.width, pix.height) == (80, 80)
    assert pix.pixel(0, 5)[:3] == (255, 255, 255)  # 红块（源 0–39 列）被裁掉
    assert pix.pixel(79, 79)[2] > 200 and pix.pixel(79, 79)[0] < 60  # 蓝块（源 80–119 列）在右下


@pytest.mark.parametrize(
    "orientation,rotation,flip_h,flip_v",
    [(1, 0, True, False), (1, 90, True, True), (6, 270, False, True), (8, 180, True, False)],
)
def test_crop_and_flip_preserve_every_source_pixel(env, orientation, rotation, flip_h, flip_v):
    """直接对照摆正后的源像素。两条导出路径共用的偏移，拿它们互相比发现不了。"""
    from PIL import Image, ImageOps

    client, figs = env
    # 奇数边长、非居中裁剪，红绿两通道分别标识每一列和每一行。
    image = Image.frombytes(
        "RGB", (191, 113), bytes(c for y in range(113) for x in range(191) for c in (x, y, 0))
    )
    if orientation == 1:
        path = figs / "grid.png"
        image.save(path, dpi=(DPI, DPI))
    else:
        path = figs / "camera.jpg"
        exif = Image.Exif()
        exif[274] = orientation
        # 灰度 JPEG 排除不同解码器的色度上采样差异。
        image.convert("L").save(path, quality=95, dpi=(DPI, DPI), exif=exif)
    m.open_project(str(figs))
    with Image.open(path) as saved:
        upright = ImageOps.exif_transpose(saved).convert("RGB")
    w, h = upright.size
    expected = upright.crop((17, 13, w - 10, h - 19))
    if flip_h:
        expected = ImageOps.mirror(expected)
    if flip_v:
        expected = ImageOps.flip(expected)
    expected = expected.rotate(-rotation, expand=True)
    request = _original(
        ["png", "tiff"],
        figure_id=path.name,
        w_mm=w * 25.4 / DPI,
        h_mm=h * 25.4 / DPI,
        px_w=w,
        px_h=h,
        crop={"x": 17 / w, "y": 13 / h, "w": (w - 27) / w, "h": (h - 32) / h},
        rotation=rotation,
        flip_h=flip_h,
        flip_v=flip_v,
    )
    status, body = _post(client, request)
    assert status == 200, body
    for fmt in ("png", "tiff"):
        with Image.open(_path(body, fmt)) as exported:
            assert exported.size == expected.size
            assert exported.convert("RGB").tobytes() == expected.tobytes()


@pytest.mark.parametrize(
    "w,h,box,rotation", [(63, 3987, (0, 0, 57, 3655), 90), (13, 29, (1, 6, 7, 7), 180)]
)
def test_native_crop_grid_survives_rounded_physical_size(env, w, h, box, rotation):
    """毫米保留三位小数。窄边的舍入误差不能放大到长边，也不能让一行裁剪混入相邻行。"""
    from PIL import Image

    client, figs = env
    path = figs / "strip.png"
    image = Image.frombytes(
        "L", (w, h), bytes((127 * x + 59 * y) % 256 for y in range(h) for x in range(w))
    )
    image.save(path, dpi=(1200, 1200))
    m.open_project(str(figs))
    info = next(p for p in client.get("/api/panels").json["panels"] if p["id"] == path.name)
    left, top, right, bottom = box
    req = _original(
        ["png"],
        figure_id=path.name,
        w_mm=info["native_w_mm"],
        h_mm=info["native_h_mm"],
        px_w=w,
        px_h=h,
        crop={"x": left / w, "y": top / h, "w": (right - left) / w, "h": (bottom - top) / h},
        rotation=rotation,
    )
    status, body = _post(client, req)
    assert status == 200, body
    expected = image.crop(box).rotate(-rotation, expand=True)
    with Image.open(_path(body, "png")) as exported:
        assert exported.size == expected.size
        assert exported.convert("L").tobytes() == expected.tobytes()


def test_rotation_swaps_the_page_and_moves_the_corners(env):
    """顺时针 90°：页面 80 × 120 px；源左上的红块转到右上。"""
    client, _ = env
    status, body = _post(client, _original(["png"], rotation=90))
    assert status == 200, body
    pix = pymupdf.Pixmap(str(_path(body, "png")))
    assert (pix.width, pix.height) == (PX_H, PX_W)
    assert pix.pixel(PX_H - 5, 5)[:3] == (255, 0, 0)
    assert pix.pixel(5, 5)[:3] == (255, 255, 255)


@pytest.mark.parametrize(
    ("rotation", "margins"),
    [(0, (-15, 0, 30, 15)), (90, (-15, 0, 30, 15)), (270, (15, 30, 15, 0))],
)
def test_margins_keep_native_pixels_and_never_reveal_the_cropped_edge(env, rotation, margins):
    """量照片本身与留白交界处的每个像素。只核对页面尺寸会放过错列、裁掉的像素漏出来。"""
    from PIL import Image, ImageOps

    client, figs = env
    w, h = 191, 113
    pixels = bytes(c for y in range(h) for x in range(w) for c in (x, y, (127 * x + 59 * y) % 256))
    image = Image.frombytes("RGB", (w, h), pixels)
    image.save(figs / "margin.png", dpi=(300, 300))
    m.open_project(str(figs))
    asset = next(
        p for p in client.get("/api/panels").get_json()["panels"] if p["id"] == "margin.png"
    )
    x, y, right, bottom = (27, 22, 172, 104) if rotation else (0, 0, w, h)
    request = _original(
        ["png", "tiff"],
        figure_id=asset["id"],
        w_mm=asset["native_w_mm"],
        h_mm=asset["native_h_mm"],
        px_w=w,
        px_h=h,
        crop={"x": x / w, "y": y / h, "w": (right - x) / w, "h": (bottom - y) / h},
        flip_h=not rotation,
        rotation=rotation,
        pad_mm=[round(n * 25.4 / 300, 3) for n in margins],
    )
    expected = image.crop((x, y, right, bottom))
    expected = expected.rotate(-rotation, expand=True) if rotation else ImageOps.mirror(expected)
    left, top, right, bottom = margins
    page = Image.new(
        "RGB", (expected.width + left + right, expected.height + top + bottom), "white"
    )
    page.paste(expected, (left, top))
    status, body = _post(client, request)
    assert status == 200, body
    for fmt in ("png", "tiff"):
        with Image.open(_path(body, fmt)) as exported:
            assert exported.size == page.size
            assert exported.convert("RGB").tobytes() == page.tobytes()


@pytest.mark.parametrize(
    "name", ["source.png", "oriented.png", "camera.jpg", "scan.tiff", "rotated.tif"]
)
@pytest.mark.parametrize("fmt", ["png", "tiff"])
def test_unchanged_photo_keeps_the_upright_resolution_when_transcoded(env, name, fmt):
    """同一张照片原样导出或转码，按文件摆正后的两轴核对，不能拿导出框里矢量图的 ppi 检查它。"""
    from PIL import Image, ImageOps

    client, figs = env
    path = figs / name
    image = Image.frombytes("L", (120, 80), bytes((i * 97) % 256 for i in range(120 * 80)))
    rotated = name in ("camera.jpg", "oriented.png", "rotated.tif")
    exif = Image.Exif()
    if rotated:
        exif[274] = 6
    image.save(path, dpi=(300, 150), exif=exif)
    m.open_project(str(figs))
    # 对无损照片直接用写入前的像素作参考。Pillow 对文件映射的灰度 TIFF 和内存流
    # 有不同的自动旋转行为。只有 JPEG 需要重新读回压缩后的像素。
    if name == "camera.jpg":
        with Image.open(path) as saved:
            image = saved.convert("L")
    upright = image.transpose(Image.Transpose.ROTATE_270) if rotated else image
    req = _original(
        [fmt],
        figure_id=name,
        w_mm=H_MM * 2 if rotated else W_MM,
        h_mm=W_MM if rotated else H_MM * 2,
        px_w=upright.width,
        px_h=upright.height,
    )
    req["ppi"] = 600
    status, body = _post(client, req)
    assert status == 200, body
    exported = _path(body, fmt)
    if name.endswith(".png") and fmt == "png":
        assert exported.read_bytes() == path.read_bytes()
    with Image.open(exported) as result:
        displayed = ImageOps.exif_transpose(result)
        assert displayed.size == upright.size
        assert displayed.convert("L").tobytes() == upright.tobytes()
        density = result.info.get("dpi")
        if name == "oriented.png" and fmt == "png":
            density = density[::-1]  # 原件未转码，pHYs 仍对应储存轴
        assert density == pytest.approx((150, 300) if rotated else (300, 150), abs=0.03)
    checks = _out(body, fmt)["manifest"]["checks"]
    assert checks["size"] == "verified" and checks["dpi_tag"] == "verified"


def test_exif_orientation_alone_does_not_declare_a_print_resolution(env):
    """仅有 EXIF 方向的 JPEG。解码器可能补一个 72 dpi，不能把它当成文件自己的声明。"""
    from PIL import Image

    from tavotto.rendercore import inspector

    client, figs = env
    exif = Image.Exif()
    exif[274] = 6
    Image.new("RGB", (80, 120), "blue").save(figs / "upright.jpg", exif=exif)
    m.open_project(str(figs))
    status, body = _post(client, _original(["png", "tiff"], figure_id="upright.jpg"))
    assert status == 200, body
    for fmt, observe in (("png", inspector.observe_png), ("tiff", inspector.observe_tiff)):
        facts = observe(_path(body, fmt))
        assert facts["px"] == [120, 80]
        assert facts["dpi"] is None and facts.get("dpi_y") is None
        assert _out(body, fmt)["manifest"]["checks"]["dpi_tag"] == "unknown"


@pytest.mark.parametrize("banded", [False, True])
@pytest.mark.parametrize("rotation", [0, 90])
def test_different_axis_densities_keep_pixels_and_physical_size(env, monkeypatch, rotation, banded):
    """300 × 150 dpi 的照片裁剪、翻转后，细线不能被先放大再缩小。转向后两轴的密度也要交换。"""
    from PIL import Image, ImageOps

    from tavotto.rendercore import facade

    client, figs = env
    w, h = 300, 150
    image = Image.frombytes(
        "L", (w, h), bytes((127 * x + 59 * y) % 256 for y in range(h) for x in range(w))
    )
    image.save(figs / "wide.png", dpi=(300, 150))
    m.open_project(str(figs))
    req = _original(
        ["png", "tiff"],
        figure_id="wide.png",
        w_mm=25.4,
        h_mm=25.4,
        px_w=w,
        px_h=h,
        crop={"x": 31 / w, "y": 16 / h, "w": 255 / w, "h": 98 / h},
        flip_h=True,
        rotation=rotation,
    )
    expected = ImageOps.mirror(image.crop((31, 16, 286, 114)))
    if rotation:
        # 横向共 2.6 mm → 15 列，左侧 1.3 mm → 8 列。纵向 2.5 mm → 30 行。
        req["original"]["pad_mm"] = [1.3, 2.5, 1.3, 0]
        page = Image.new("L", (98 + 15, 255 + 30), 255)
        page.paste(expected.rotate(-90, expand=True), (8, 30))
        expected = page
    if banded:
        monkeypatch.setattr(facade.host(), "max_pixels", expected.width * 32)
    status, body = _post(client, req)
    assert status == 200, body
    for fmt in ("png", "tiff"):
        output = _out(body, fmt)
        assert output["status"] == "done", output
        assert output["manifest"]["checks"]["dpi_tag"] == "verified"
        with Image.open(_path(body, fmt)) as exported:
            assert exported.size == expected.size
            assert exported.info["dpi"] == pytest.approx(
                (150, 300) if rotation else (300, 150), abs=0.03
            )
            assert exported.convert("L").tobytes() == expected.tobytes()


@pytest.mark.parametrize(("pad", "expected"), [(0.05, (102, 210)), (0.35, (104, 212))])
@pytest.mark.parametrize("rotation", [0, 90])
def test_half_pixel_padding_renders_on_the_native_grid(env, pad, expected, rotation):
    """254 dpi，每毫米 10 个像素。两轴都落在半像素处，页面浮点误差不能让输出多一行或少一行。"""
    from PIL import Image

    client, figs = env
    Image.new("RGB", (101, 209), "red").save(figs / "pad.png", dpi=(254, 254))
    m.open_project(str(figs))
    req = _original(
        ["png", "tiff"],
        figure_id="pad.png",
        w_mm=10.1,
        h_mm=20.9,
        px_w=101,
        px_h=209,
        pad_mm=[0, 0, pad, pad],
        rotation=rotation,
        flip_h=True,
    )
    status, body = _post(client, req)
    assert status == 200, body
    size = expected[::-1] if rotation else expected
    for fmt in req["formats"]:
        assert _out(body, fmt)["status"] == "done", body
        with Image.open(_path(body, fmt)) as file:
            assert file.size == size
            assert file.convert("RGB").getpixel((20, 20)) == (255, 0, 0)


def test_pdf_page_is_the_box(env):
    client, _ = env
    status, body = _post(
        client, _original(["pdf"], crop={"x": 0, "y": 0, "w": 0.5, "h": 1}, rotation=90)
    )
    assert status == 200, body
    with pymupdf.open(_path(body, "pdf")) as d:
        assert d[0].rect.width == pytest.approx(H_MM * 72 / 25.4, abs=0.1)
        assert d[0].rect.height == pytest.approx(W_MM / 2 * 72 / 25.4, abs=0.1)


def test_eps_compose_uses_the_placement_matrix():
    """EPS：内嵌原图经 `placement.place` 的矩阵落位（与 PDF / 位图同一份几何），不另算偏移。"""
    inner = b"%!PS-Adobe-3.0 EPSF-3.0\n%%BoundingBox: 0 0 100 50\n%%HiResBoundingBox: 0 0 100 50\n%%EndComments\n"
    out = epsoverlay.compose(
        inner,
        "",
        50,
        100,
        placement=((0.0, -1.0, 1.0, 0.0, 0.0, 100.0), (0, 0, 100, 50)),
        clip_page=True,
    ).decode("ascii")
    assert "[0 -1 1 0 0 100] concat newpath 0 0 100 50 rectclip" in out


def test_translucent_figure_in_eps_asks_instead_of_dropping_alpha(tmp_path, monkeypatch):
    """PostScript 没有透明：半透明的图与半透明标注同一条（`eps_annotations_unsupported`，导出前由「EPS 按不透明导出」兜住）；
    选了按不透明导出时照常嵌入（经 placement 矩阵）。"""
    inner = tmp_path / "inner.eps"
    inner.write_bytes(
        b"%!PS-Adobe-3.0 EPSF-3.0\n%%BoundingBox: 0 0 100 50\n%%HiResBoundingBox: 0 0 100 50\n%%EndComments\n"
    )
    monkeypatch.setattr(
        m, "_produce_original_eps", lambda *a, **k: exportjob.Produced(format="eps", tmp_path=inner)
    )
    spec = _original(["eps"], opacity=0.5)
    spec["original"]["figure_id"] = "fig.py"
    req = exportreq.normalize(spec)
    got = m._produce_annotated_eps(None, req, tmp_path)
    assert got.error_code == "eps_annotations_unsupported"
    assert got.error_params["operation"] == "group_opacity"
    opaque = exportreq.normalize({**spec, "eps_opaque": True})
    got = m._produce_annotated_eps(None, opaque, tmp_path)
    assert got.error_code is None and got.tmp_path is not None
    assert "] concat newpath" in Path(got.tmp_path).read_text("ascii", errors="replace")
