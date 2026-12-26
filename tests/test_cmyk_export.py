"""投稿核对保存为 CMYK（ADR 0256）。

判据都落在**成品**上：打开转换后的文件查还剩不剩 RGB、文字与字体变没变、像素是什么；端点走完整的导出作业，
回执里的 `color_space` 与磁盘上那个文件对得上。转不了的那些写法，交付的必须是逐字节原样的 RGB。
"""

from __future__ import annotations

import hashlib
import io
import time
import zlib
from pathlib import Path

import pikepdf
import pytest
from PIL import Image

from tavotto import app as m, tiffwrite
from tavotto.engine import cmykexport, exportjob, submissioncheck
from tavotto.rendercore import cmyk, pdfsemantic

N = pikepdf.Name
D = pikepdf.Dictionary
A = pikepdf.Array


def test_the_shipped_profile_is_the_recorded_one_with_its_license():
    data = cmyk.ICC_PATH.read_bytes()
    assert hashlib.sha256(data).hexdigest() == (
        "b424c77f40c3423c925536f8ae08634985ccd0fe80eb253d5d229197ded7e886"
    )
    assert data[12:20] == b"prtrCMYK"
    text = (cmyk.ICC_PATH.parent / "LICENSE-ZLIB-bICC.txt").read_text(encoding="utf-8")
    assert "basICColor GmbH" in text and "redistribute" in text


# ---------------------------------------------------------------------------
# 手写 PDF：每一种带颜色的写法各一处
# ---------------------------------------------------------------------------
def _stream(pdf, data: bytes, **keys):
    return pdf.make_indirect(pikepdf.Stream(pdf, data, **keys))


def _jpeg() -> bytes:
    out = io.BytesIO()
    Image.new("RGB", (8, 8), (200, 30, 40)).save(out, "JPEG", quality=95)
    return out.getvalue()


def _mesh_data() -> bytes:
    out = b""
    for flag, x, y, rgb in (
        (0, 0, 0, (255, 0, 0)),
        (0, 65535, 0, (0, 255, 0)),
        (0, 0, 65535, (128, 128, 128)),
    ):
        out += bytes([flag]) + x.to_bytes(2, "big") + y.to_bytes(2, "big") + bytes(rgb)
    return out


def _rich_pdf(path: Path) -> Path:
    pdf = pikepdf.new()
    pdf.add_blank_page(page_size=(200, 200))
    page = pdf.pages[0]
    srgb = _srgb_profile()
    icc = _stream(pdf, srgb, N=3)
    font = D(Type=N.Font, Subtype=N.Type1, BaseFont=N.Helvetica)
    image = _stream(
        pdf,
        zlib.compress(bytes([255, 0, 0, 90, 90, 90])),
        Type=N.XObject,
        Subtype=N.Image,
        Width=2,
        Height=1,
        BitsPerComponent=8,
        ColorSpace=N.DeviceRGB,
        Filter=N.FlateDecode,
    )
    image.SMask = _stream(
        pdf,
        bytes([255, 128]),
        Type=N.XObject,
        Subtype=N.Image,
        Width=2,
        Height=1,
        BitsPerComponent=8,
        ColorSpace=N.DeviceGray,
    )
    jpeg = _stream(
        pdf,
        _jpeg(),
        Type=N.XObject,
        Subtype=N.Image,
        Width=8,
        Height=8,
        BitsPerComponent=8,
        ColorSpace=A([N.ICCBased, icc]),
        Filter=N.DCTDecode,
    )
    indexed = _stream(
        pdf,
        bytes([0, 1]),
        Type=N.XObject,
        Subtype=N.Image,
        Width=2,
        Height=1,
        BitsPerComponent=8,
        ColorSpace=A([N.Indexed, N.DeviceRGB, 1, pikepdf.String(bytes([255, 0, 0, 0, 0, 0]))]),
    )
    form = _stream(
        pdf,
        b"0.2 0.4 0.6 rg 0 0 10 10 re f /CS0 cs 1 0 0 sc 0 0 5 5 re f",
        Type=N.XObject,
        Subtype=N.Form,
        BBox=[0, 0, 10, 10],
        Resources=D(ColorSpace=D(CS0=A([N.ICCBased, icc]))),
        Group=D(S=N.Transparency, CS=N.DeviceRGB),
    )
    coloured = _stream(
        pdf,
        b"0 0.5 0 RG 0 0 m 4 4 l S",
        Type=N.Pattern,
        PatternType=1,
        PaintType=1,
        TilingType=1,
        BBox=[0, 0, 4, 4],
        XStep=4,
        YStep=4,
        Resources=D(),
    )
    plain = _stream(
        pdf,
        b"0 0 2 2 re f",
        Type=N.Pattern,
        PatternType=1,
        PaintType=2,
        TilingType=1,
        BBox=[0, 0, 4, 4],
        XStep=4,
        YStep=4,
        Resources=D(),
    )
    exp = D(FunctionType=2, Domain=[0, 1], N=1, C0=[1, 0, 0], C1=[0, 0, 1])
    stitched = D(
        FunctionType=3,
        Domain=[0, 1],
        Bounds=[0.5],
        Encode=[0, 1, 0, 1],
        Functions=[exp, D(FunctionType=2, Domain=[0, 1], N=1, C0=[0, 1, 0], C1=[0, 1, 0])],
    )
    axial = D(ShadingType=2, ColorSpace=N.DeviceRGB, Coords=[0, 0, 100, 0], Function=stitched)
    mesh = _stream(
        pdf,
        _mesh_data(),
        ShadingType=4,
        ColorSpace=N.DeviceRGB,
        BitsPerFlag=8,
        BitsPerCoordinate=16,
        BitsPerComponent=8,
        Decode=[0, 200, 0, 200, 0, 1, 0, 1, 0, 1],
    )
    page.obj.Resources = D(
        Font=D(F1=pdf.make_indirect(font)),
        XObject=D(Im0=image, Im1=jpeg, Im2=indexed, Fm0=form),
        ColorSpace=D(
            Cal=A([N.CalRGB, D(WhitePoint=[0.9505, 1, 1.089], Gamma=[2.2, 2.2, 2.2])]),
            Under=A([N.Pattern, N.DeviceRGB]),
        ),
        Pattern=D(P0=coloured, P1=plain, P2=D(PatternType=2, Shading=axial)),
        Shading=D(Sh0=mesh),
        ExtGState=D(G0=D(ca=0.5, BM=N.Normal)),
    )
    page.obj.Group = D(S=N.Transparency, CS=N.DeviceRGB)
    page.obj.Annots = A(
        [pdf.make_indirect(D(Type=N.Annot, Subtype=N.Link, Rect=[0, 0, 1, 1], C=[1, 0, 0]))]
    )
    page.obj.Contents = _stream(
        pdf,
        b"q /G0 gs 1 0 0 rg 0 0 0 RG 10 10 20 20 re B Q "
        b"0.5 g 0 0 0 1 k 40 40 5 5 re f "
        b"/DeviceRGB CS 0 1 0 SC 0 0 m 9 9 l S "
        b"/Cal cs 0.5 0.2 0.1 scn 0 0 4 4 re f "
        b"/Pattern cs /P0 scn 0 0 30 30 re f "
        b"/Under cs 0.9 0.1 0.1 /P1 scn 0 0 30 30 re f "
        b"/Pattern cs /P2 scn 0 0 30 30 re f /Sh0 sh "
        b"BI /W 2 /H 1 /CS /RGB /BPC 8 ID \x00\xff\x00\x10\x10\x10 EI "
        b"q 20 0 0 10 0 0 cm /Im0 Do Q /Im1 Do /Im2 Do /Fm0 Do "
        b"BT /F1 12 Tf 0 0 1 rg 50 100 Td (Figure text) Tj ET",
    )
    pdf.save(path, compress_streams=False)
    return path


def _srgb_profile() -> bytes:
    from PIL import ImageCms

    return ImageCms.ImageCmsProfile(ImageCms.createProfile("sRGB")).tobytes()


def _ops(target) -> list[tuple[str, list]]:
    return [
        (str(i.operator), list(i.operands))
        for i in pikepdf.parse_content_stream(target)
        if not isinstance(i, pikepdf.ContentStreamInlineImage)
    ]


def test_every_colour_construct_is_converted_and_text_is_untouched(tmp_path):
    src, dst = _rich_pdf(tmp_path / "in.pdf"), tmp_path / "out.pdf"
    before = src.read_bytes()
    cmyk.convert_pdf(src, dst)
    assert src.read_bytes() == before
    assert cmyk.measure(dst, "pdf") == "cmyk" and cmyk.measure(src, "pdf") == "rgb"
    with pikepdf.open(dst) as pdf:
        assert cmyk.residual_rgb(pdf) == []
        page = pdf.pages[0]
        ops = _ops(page)
        names = [op for op, _ in ops]
        assert "rg" not in names and "RG" not in names
        assert [b"Figure text"] == [bytes(o[0]) for op, o in ops if op == "Tj"]
        # 中性色只用黑版：黑描边 = 0 0 0 1；原来的灰与 CMYK 原样
        assert [0, 0, 0, 1] in [[float(v) for v in o] for op, o in ops if op == "K"]
        assert ("g", [0.5]) in [(op, [float(v) for v in o]) for op, o in ops if op == "g"]
        red = [float(v) for v in next(o for op, o in ops if op == "k")]
        assert red[0] < 0.1 and red[1] > 0.8 and red[2] > 0.8
        res = page.resources
        assert res.ColorSpace.Cal == N.DeviceCMYK
        assert list(res.ColorSpace.Under) == [N.Pattern, N.DeviceCMYK]
        im0 = res.XObject.Im0
        assert im0.ColorSpace == N.DeviceCMYK and im0.SMask.ColorSpace == N.DeviceGray
        px = im0.read_bytes()
        assert len(px) == 8 and px[1] > 200  # 红像素
        assert px[4:7] == b"\x00\x00\x00" and px[7] > 255 - 90  # 灰只用黑版，且不比原来浅
        assert res.XObject.Im1.ColorSpace == N.DeviceCMYK
        assert res.XObject.Im2.ColorSpace[1] == N.DeviceCMYK
        assert len(bytes(res.XObject.Im2.ColorSpace[3])) == 8
        inline = res.XObject["/TvInline1"]
        assert inline.ColorSpace == N.DeviceCMYK and len(inline.read_bytes()) == 8
        assert res.XObject.Fm0.Group.CS == N.DeviceCMYK and page.obj.Group.CS == N.DeviceCMYK
        mesh = res.Shading.Sh0
        assert mesh.ColorSpace == N.DeviceCMYK and len(mesh.Decode) == 12
        assert len(mesh.read_bytes()) == 3 * (1 + 4 + 4)
        assert mesh.read_bytes()[-4:-1] == b"\x00\x00\x00"  # 灰顶点只用黑版
        fn = res.Pattern.P2.Shading.Function
        # 拼接结构与分段点保留（硬色阶不糊），两段都换成四分量采样函数
        assert int(fn.FunctionType) == 3 and [float(v) for v in fn.Bounds] == [0.5]
        assert [int(f.FunctionType) for f in fn.Functions] == [0, 0]
        assert len(fn.Functions[0].Range) == 8
        assert len(page.obj.Annots[0].C) == 4
        intent = pdf.Root.OutputIntents[0]
        assert str(intent.OutputConditionIdentifier) == "FOGRA39"
        assert intent.DestOutputProfile.read_bytes() == cmyk.ICC_PATH.read_bytes()


def test_a_compressed_inline_image_is_converted(tmp_path):
    src = _rich_pdf(tmp_path / "in.pdf")
    with pikepdf.open(src, allow_overwriting_input=True) as pdf:
        data = zlib.compress(bytes([255, 0, 0, 16, 16, 16]))
        pdf.pages[0].obj.Contents = _stream(
            pdf, b"BI /W 2 /H 1 /CS /RGB /BPC 8 /F /Fl ID " + data + b" EI"
        )
        pdf.save(src)
    cmyk.convert_pdf(src, tmp_path / "out.pdf")
    with pikepdf.open(tmp_path / "out.pdf") as pdf:
        px = pdf.pages[0].resources.XObject["/TvInline1"].read_bytes()
        assert len(px) == 8 and px[1] > 200 and px[4:7] == b"\x00\x00\x00"


def test_canvas_text_attachment_stays_readable(tmp_path):
    src = _rich_pdf(tmp_path / "in.pdf")
    with pikepdf.open(src, allow_overwriting_input=True) as pdf:
        pdfsemantic.attach_canvas_text(pdf, ("panel a",))
        pdf.save(src)
    cmyk.convert_pdf(src, tmp_path / "out.pdf")
    with pikepdf.open(tmp_path / "out.pdf") as pdf:
        assert pdfsemantic.read_canvas_text(pdf) == ("panel a",)


def _lab(pdf, page):
    page.obj.Resources.ColorSpace.L = A([N.Lab, D(WhitePoint=[0.95, 1, 1.09])])


def _screen(pdf, page):
    page.obj.Resources.ExtGState.G0.BM = N.Screen


def _overprint(pdf, page):
    page.obj.Resources.ExtGState.G0.OP = True


def _rgb_luminosity_mask(pdf, page):
    form = _stream(
        pdf,
        b"1 0 0 rg 0 0 9 9 re f",
        Type=N.XObject,
        Subtype=N.Form,
        BBox=[0, 0, 9, 9],
        Group=D(S=N.Transparency, CS=N.DeviceRGB),
    )
    page.obj.Resources.ExtGState.G0.SMask = D(S=N.Luminosity, G=form)


def _spot_over_rgb(pdf, page):
    tint = D(FunctionType=2, Domain=[0, 1], N=1, C0=[1, 1, 1], C1=[1, 0, 0])
    page.obj.Resources.ColorSpace.S = A([N.Separation, N.Spot, N.DeviceRGB, tint])


def _inherited_space(pdf, page):
    page.obj.Resources.XObject.Fm0.write(b"1 0 0 sc 0 0 5 5 re f")


@pytest.mark.parametrize(
    "spoil",
    [_lab, _screen, _overprint, _rgb_luminosity_mask, _spot_over_rgb, _inherited_space],
)
def test_an_unknown_construct_gives_up_on_the_whole_file(tmp_path, spoil):
    src = _rich_pdf(tmp_path / "in.pdf")
    with pikepdf.open(src, allow_overwriting_input=True) as pdf:
        spoil(pdf, pdf.pages[0])
        pdf.save(src)
    original = src.read_bytes()
    with pytest.raises(cmyk.Unconvertible):
        cmyk.convert_pdf(src, tmp_path / "out.pdf")
    item = exportjob.Produced(format="pdf", tmp_path=src)
    job = exportjob.ExportJob(id="j", request=None, export_dir=tmp_path)
    (done,) = cmykexport.apply(job, [item])
    assert done.tmp_path == src and src.read_bytes() == original
    assert done.color_space == "rgb"


def test_a_cancelled_job_is_not_reported_as_unconvertible(tmp_path):
    src = _rich_pdf(tmp_path / "in.pdf")
    job = exportjob.ExportJob(id="j", request=None, export_dir=tmp_path)
    job._cancel.set()
    with pytest.raises(exportjob.Cancelled):
        cmykexport.apply(job, [exportjob.Produced(format="pdf", tmp_path=src)])


def test_measure_needs_both_no_rgb_and_an_output_intent(tmp_path):
    pdf = pikepdf.new()
    pdf.add_blank_page()
    pdf.save(tmp_path / "gray.pdf")
    assert cmyk.measure(tmp_path / "gray.pdf", "pdf") == "rgb"
    (tmp_path / "broken.pdf").write_bytes(b"%PDF-nope")
    assert cmyk.measure(tmp_path / "broken.pdf", "pdf") == "rgb"


# ---------------------------------------------------------------------------
# TIFF
# ---------------------------------------------------------------------------
def test_tiff_composites_on_white_keeps_dpi_and_embeds_the_profile(tmp_path):
    rgba = bytes([255, 0, 0, 255]) + bytes([80, 80, 80, 255]) + bytes([255, 0, 0, 0])
    src, dst = tmp_path / "in.tiff", tmp_path / "out.tiff"
    tiffwrite.write_tiff(src, 3, 2, rgba * 2, 4, dpi=600, dpi_y=300)
    cmyk.convert_tiff(src, dst)
    assert cmyk.measure(dst, "tiff") == "cmyk" and cmyk.measure(src, "tiff") == "rgb"
    with Image.open(dst) as im:
        assert im.mode == "CMYK" and im.size == (3, 2)
        assert im.info["compression"] == "tiff_adobe_deflate"
        assert tuple(round(v) for v in im.info["dpi"]) == (600, 300)
        assert im.info["icc_profile"] == cmyk.ICC_PATH.read_bytes()
        red, gray, clear = (im.getpixel((x, 1)) for x in range(3))
    assert red[1] > 200 and red[2] > 200
    assert gray[:3] == (0, 0, 0) and gray[3] > 175
    assert clear == (0, 0, 0, 0)


# ---------------------------------------------------------------------------
# 端点：整条导出作业
# ---------------------------------------------------------------------------
@pytest.fixture
def env(tmp_path, monkeypatch):
    figs = tmp_path / "figs"
    figs.mkdir()
    Image.new("RGB", (60, 40), (30, 90, 200)).save(figs / "r1.png")
    _rich_pdf(figs / "rich.pdf")
    lab = _rich_pdf(figs / "lab.pdf")
    with pikepdf.open(lab, allow_overwriting_input=True) as pdf:
        _screen(pdf, pdf.pages[0])
        pdf.save(lab)
    monkeypatch.setattr(m, "EXPORT_DIR", tmp_path / "exports")
    m.open_project(str(figs))
    exportjob.reset_for_tests()
    m.app.config["TESTING"] = True
    monkeypatch.setattr(submissioncheck, "licensed", lambda: True)
    return m.app.test_client(), tmp_path


def _request(fmt: str, figure: str) -> dict:
    return {
        "scope": "canvas",
        "filename": "Figure 1",
        "formats": [fmt],
        "ppi": 150,
        "overwrite": "replace",
        "canvas": {
            "page_w_mm": 60,
            "page_h_mm": 40,
            "objects": [
                {"type": "panel", "id": figure, "x_mm": 0, "y_mm": 0, "w_mm": 40, "h_mm": 40},
                {
                    "type": "text",
                    "x_mm": 40,
                    "y_mm": 2,
                    "w_mm": 20,
                    "h_mm": 8,
                    "text": "Panel a",
                    "size_pt": 9,
                    "color": "#c0392b",
                },
            ],
        },
    }


def _export(client, url: str, body: dict) -> dict:
    started = client.post(url, json=body)
    assert started.status_code == 200, started.get_json()
    for _ in range(600):
        job = client.get(f"/api/export/state?job_id={started.get_json()['job_id']}").get_json()
        if job["status"] not in ("pending", "running"):
            assert job["status"] == "done", job
            return job["outputs"][0]
        time.sleep(0.05)
    raise AssertionError("export job did not finish")


def _submit(env, fmt, figure, folder, **extra):
    client, tmp = env
    body = {"folder": str(tmp / folder), "request": _request(fmt, figure), **extra}
    out = _export(client, "/api/pro/submission-check/export/start", body)
    return out, tmp / folder / out["name"]


@pytest.mark.parametrize("figure", ["r1.png", "rich.pdf"])
@pytest.mark.parametrize("fmt", ["pdf", "tiff"])
def test_submission_save_writes_cmyk_and_says_so(env, fmt, figure):
    out, path = _submit(env, fmt, figure, "cmyk", cmyk=True)
    assert out["color_space"] == "cmyk"
    assert cmyk.measure(path, fmt) == "cmyk"
    assert out["bytes"] == path.stat().st_size
    assert out["manifest"]["sha256"] == hashlib.sha256(path.read_bytes()).hexdigest()
    assert out["manifest"]["verdict"] == "accepted"


def test_png_stays_rgb_and_says_so(env):
    out, path = _submit(env, "png", "r1.png", "cmyk", cmyk=True)
    assert out["color_space"] == "rgb"
    with Image.open(path) as im:
        assert im.mode == "RGB"


@pytest.mark.parametrize("fmt", ["pdf", "tiff"])
def test_an_unconvertible_asset_is_delivered_byte_for_byte_as_rgb(env, fmt):
    plain, plain_path = _submit(env, fmt, "lab.pdf", "plain")
    out, path = _submit(env, fmt, "lab.pdf", "cmyk", cmyk=True)
    if fmt == "pdf":
        assert out["color_space"] == "rgb"
        assert path.read_bytes() == plain_path.read_bytes()
    else:
        # TIFF 是整页栅格出来的：素材的写法转不转得了与它无关
        assert out["color_space"] == "cmyk"


@pytest.mark.parametrize("fmt", ["pdf", "tiff", "png"])
def test_exports_without_cmyk_are_byte_identical_and_never_enter_the_converter(
    env, fmt, monkeypatch
):
    client, tmp = env
    monkeypatch.setattr(cmykexport, "apply", lambda *a, **k: pytest.fail("converter ran"))
    ordinary = _export(
        client, "/api/export/start", {**_request(fmt, "rich.pdf"), "cmyk": True, "color": "cmyk"}
    )
    reference = (m.project_export_dir() / ordinary["name"]).read_bytes()
    for extra in ({}, {"cmyk": False}):
        out, path = _submit(env, fmt, "rich.pdf", f"sub{len(extra)}", **extra)
        assert path.read_bytes() == reference
        assert "color_space" not in out
    assert "color_space" not in ordinary


def test_cmyk_must_be_a_boolean_and_needs_the_license(env, monkeypatch):
    client, tmp = env
    body = {"folder": str(tmp / "x"), "request": _request("pdf", "r1.png"), "cmyk": "yes"}
    url = "/api/pro/submission-check/export/start"
    assert client.post(url, json=body).status_code == 400
    monkeypatch.setattr(submissioncheck, "licensed", lambda: False)
    assert client.post(url, json={**body, "cmyk": True}).get_json()["code"] == "not_licensed"
    assert not (tmp / "x").exists()


def test_the_setup_page_can_ask_for_a_journals_colour_mode(env, monkeypatch):
    from tavotto.engine import journalfacts_remote, journalremote

    client, _ = env
    monkeypatch.setattr(submissioncheck, "_color_memo", {})
    seen = []

    def category(journal_id, **kwargs):
        seen.append(journal_id)
        return "cmyk"

    url = "/api/pro/submission-check/color-mode"
    assert client.post(url, json={"journal_id": "no-such-journal"}).get_json() == {
        "color_mode": None
    }
    assert client.post(url, json={}).status_code == 400
    monkeypatch.setattr(submissioncheck, "color_category", category)
    assert client.post(url, json={"journal_id": "x"}).get_json() == {"color_mode": "cmyk"}
    # 目录没变就不重算（读 v1 要重新校验整份目录，秒级）；两份缓存任一更新都重算
    assert client.post(url, json={"journal_id": "x"}).get_json() == {"color_mode": "cmyk"}
    assert seen == ["x"]
    monkeypatch.setattr(journalfacts_remote, "cached_bundle", lambda jid: (7, {"facts": []}))
    client.post(url, json={"journal_id": "x"})
    assert seen == ["x", "x"]
    index = journalremote.cache_dir() / journalremote.INDEX_NAME
    index.parent.mkdir(parents=True, exist_ok=True)
    index.write_bytes(b"{}")
    client.post(url, json={"journal_id": "x"})
    assert seen == ["x", "x", "x"]


def test_a_neutral_uses_black_only_at_the_lightness_of_its_neighbours():
    """恰好 r=g=b 的像素只用黑版，但明度要与差一级的四色像素接得上（不然位图里起斑）。"""
    from PIL import ImageCms

    target = ImageCms.getOpenProfile(str(cmyk.ICC_PATH))
    to_lab = ImageCms.buildTransform(
        target, ImageCms.createProfile("LAB"), "CMYK", "LAB", renderingIntent=1
    )

    def light(colors, rgb):
        out = colors.image(Image.new("RGB", (1, 1), rgb))
        return out.getpixel((0, 0)), ImageCms.applyTransform(out, to_lab).getpixel((0, 0))[0]

    colors = cmyk._Colors()
    assert light(colors, (0, 0, 0))[0] == (0, 0, 0, 255)
    assert light(colors, (255, 255, 255))[0] == (0, 0, 0, 0)
    for level in (96, 128, 160, 200):
        gray, at = light(colors, (level, level, level))
        _, beside = light(colors, (level, level, level + 1))
        assert gray[:3] == (0, 0, 0)
        assert abs(at - beside) <= 4, (level, at, beside)
        assert colors.one([level / 255] * 3)[3] == pytest.approx(gray[3] / 255, abs=1e-3)
    shadows = [light(colors, (v, v, v))[0][3] for v in (0, 12, 24, 48)]
    assert shadows == sorted(shadows, reverse=True) and len(set(shadows)) == 4


# ---------- 源色彩空间不许丢（丢了会按 sRGB 悄悄算错，却照样报「转换成功」） ----------


def _linear_profile() -> bytes:
    """与 sRGB 同原色、但亮度曲线是线性的 RGB 配置文件：数值 128 相当于 sRGB 的 188。"""
    data = bytearray(_srgb_profile())
    at = data.find(b"para")
    assert at > 0
    while at >= 0:
        data[at + 8 : at + 16] = b"\x00\x00\x00\x00" + (1 << 16).to_bytes(4, "big")
        at = data.find(b"para", at + 4)
    return bytes(data)


def _one_page(path: Path, content: bytes, build) -> Path:
    pdf = pikepdf.new()
    pdf.add_blank_page(page_size=(100, 100))
    pdf.pages[0].obj.Resources = build(pdf)
    pdf.pages[0].obj.Contents = _stream(pdf, content)
    pdf.save(path)
    return path


CAL = {"WhitePoint": [0.9505, 1, 1.089], "Gamma": [1, 1, 1]}
#: 列和 = 白点：三分量相等确实是中性色
CAL_MATRIX = [0.4124, 0.2126, 0.0193, 0.3576, 0.7152, 0.1192, 0.1805, 0.0722, 0.9505]


@pytest.mark.parametrize("space", ["icc", "cal"])
def test_an_inline_image_with_its_own_colour_space_is_not_read_as_srgb(tmp_path, space):
    def build(pdf):
        icc = A([N.ICCBased, _stream(pdf, _linear_profile(), N=3)])
        cal = A([N.CalRGB, D(**CAL, Matrix=CAL_MATRIX)])
        return D(ColorSpace=D(CS0=icc if space == "icc" else cal))

    src = _one_page(
        tmp_path / "a.pdf",
        b"q 9 0 0 9 0 0 cm BI /W 1 /H 1 /CS /CS0 /BPC 8 ID \x80\x30\x10 EI Q",
        build,
    )
    with pytest.raises(cmyk.Unconvertible):
        cmyk.convert_pdf(src, tmp_path / "b.pdf")


def test_a_grey_in_another_rgb_profile_uses_that_profiles_tone_curve(tmp_path):
    """r=g=b 走「只用黑版」的捷径时，也要先按源配置文件的曲线换算。矢量与图片两条路都验。"""

    def build(pdf):
        icc = A([N.ICCBased, _stream(pdf, _linear_profile(), N=3)])
        image = _stream(
            pdf,
            bytes([128, 128, 128]),
            Type=N.XObject,
            Subtype=N.Image,
            Width=1,
            Height=1,
            BitsPerComponent=8,
            ColorSpace=icc,
        )
        return D(ColorSpace=D(CS0=icc), XObject=D(Im0=image))

    src = _one_page(
        tmp_path / "a.pdf", b"/CS0 cs 0.50196 0.50196 0.50196 sc 0 0 9 9 re f /Im0 Do", build
    )
    cmyk.convert_pdf(src, tmp_path / "b.pdf")
    colors = cmyk._Colors()
    want = colors.one([188 / 255] * 3)
    assert abs(want[3] - colors.one([128 / 255] * 3)[3]) > 0.15  # 两种读法差得很远，测得出来
    with pikepdf.open(tmp_path / "b.pdf") as out:
        page = out.pages[0]
        [fill] = [args for op, args in _ops(page) if op == "sc"]
        pixel = page.resources.XObject.Im0.read_bytes()
    assert [float(v) for v in fill] == pytest.approx(want, abs=0.012)
    assert [v / 255 for v in pixel] == pytest.approx(want, abs=0.012)


def test_equal_calrgb_components_are_only_neutral_when_its_white_says_so():
    from pikepdf import Dictionary

    neutral = cmyk._cal_to_srgb([0.5] * 3, Dictionary(**CAL, Matrix=CAL_MATRIX))
    assert max(neutral) - min(neutral) < 1e-6
    # 红色分量偏重的矩阵：三分量相等也是有颜色的
    tinted = [v * (1.6 if i < 3 else 0.7) for i, v in enumerate(CAL_MATRIX)]
    colour = cmyk._cal_to_srgb([0.5] * 3, Dictionary(**CAL, Matrix=tinted))
    assert max(colour) - min(colour) > 0.05


@pytest.mark.parametrize("same", [True, False], ids=["same-space", "different-space"])
def test_a_form_without_resources_is_read_by_every_caller(tmp_path, same):
    """没有自带资源表的表单按调用处解释 `/CS0`：两处含义不同就没有唯一答案，整份不转。"""

    def build(pdf):
        shared = pdf.make_indirect(
            _stream(
                pdf, b"/CS0 cs 0.5 0.2 0.1 sc 0 0 5 5 re f", Type=N.XObject, Subtype=N.Form,
                BBox=[0, 0, 5, 5],
            )
        )  # fmt: skip
        icc = A([N.ICCBased, _stream(pdf, _linear_profile(), N=3)])

        def holder(space):
            return _stream(
                pdf, b"/Fm Do", Type=N.XObject, Subtype=N.Form, BBox=[0, 0, 5, 5],
                Resources=D(ColorSpace=D(CS0=space), XObject=D(Fm=shared)),
            )  # fmt: skip

        return D(XObject=D(A=holder(icc), B=holder(icc if same else A([N.DeviceRGB]))))

    src = _one_page(tmp_path / "a.pdf", b"/A Do /B Do", build)
    if same:
        cmyk.convert_pdf(src, tmp_path / "b.pdf")
        assert cmyk.measure(tmp_path / "b.pdf", "pdf") == "cmyk"
    else:
        with pytest.raises(cmyk.Unconvertible):
            cmyk.convert_pdf(src, tmp_path / "b.pdf")
