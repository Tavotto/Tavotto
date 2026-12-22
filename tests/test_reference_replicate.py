"""参考图复刻（ADR 0223 第 4 期，§四）：接收各格式 / 超限 / EXIF 与位置去除 / SVG 不执行 / 不落盘 / 结构清单随回包 / 诚实说明 / 免费与高级版口径。

引擎层（`engine/referenceimage.py`）与插件工具层（`tavotto_reference_*` + 对照图版 `tavotto_layout_render`）都在这里；
工具层用真 stdio 之外最近的一层 `server.call_tool`，排版文件手写，字体要批准字体目录（`TAVOTTO_FONTS_DIR`）。"""

from __future__ import annotations

import base64
import builtins
import copy
import io
import os
import sys
from pathlib import Path

import pytest

from tavotto.engine import atomicio, drawingsession as ds, referenceimage as ri, vectoredit as ve

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "codex-plugin" / "mcp"))

PAGE = {"w": 120, "h": 80}
PNG_MAGIC = b"\x89PNG\r\n\x1a\n"


def _need_fonts():
    return pytest.mark.skipif(
        not os.environ.get("TAVOTTO_FONTS_DIR"), reason="要批准字体目录（TAVOTTO_FONTS_DIR）"
    )


needs_fonts = _need_fonts()


# ------------------------------------------------------------------ 造图


def _png_bytes(size=(120, 60), color=(200, 30, 30), mode="RGB") -> bytes:
    from PIL import Image

    buf = io.BytesIO()
    Image.new(mode, size, color).save(buf, "PNG")
    return buf.getvalue()


def _jpeg_with_gps(orientation=6) -> bytes:
    """100×50 的 JPEG，带方向、相机型号、GPS 与 ICC：摆正后应是 50×100，且这些元数据一个都不许留下。"""
    from PIL import Image

    im = Image.new("RGB", (100, 50), (200, 30, 30))
    ex = Image.Exif()
    ex[0x0112] = orientation
    ex[0x010F] = "SecretCam"
    g = ex.get_ifd(0x8825)
    g[1], g[2], g[3], g[4] = "N", (40.0, 26.0, 46.0), "E", (79.0, 58.0, 56.0)
    buf = io.BytesIO()
    im.save(buf, "JPEG", exif=ex, icc_profile=b"ICCPROFILE-SECRET")
    return buf.getvalue()


def _webp_bytes() -> bytes:
    from PIL import Image

    buf = io.BytesIO()
    Image.new("RGB", (80, 40), (20, 120, 200)).save(buf, "WEBP")
    return buf.getvalue()


SVG_OK = (
    b'<svg xmlns="http://www.w3.org/2000/svg" width="200" height="100" viewBox="0 0 200 100">'
    b'<rect x="0" y="0" width="200" height="100" fill="#ff0000"/></svg>'
)


def _pdf(path: Path) -> Path:
    import pikepdf

    pdf = pikepdf.new()
    pdf.add_blank_page(page_size=(200, 100))
    pdf.add_blank_page(page_size=(50, 50))
    pdf.save(str(path))
    return path


def _decode(png: bytes):
    from PIL import Image

    im = Image.open(io.BytesIO(png))
    im.load()
    return im


# ------------------------------------------------------------------ 接收：各格式


def test_formats_are_recognised_by_content_not_by_suffix(tmp_path):
    p = tmp_path / "参考.txt"  # 后缀是骗人的
    p.write_bytes(_png_bytes())
    got = ri.intake(p)
    assert got["source_kind"] == "png" and got["png"].startswith(PNG_MAGIC)
    p.write_bytes(b"GIF89a\x01\x00\x01\x00")
    with pytest.raises(ri.ReferenceImageError) as e:
        ri.intake(p)
    assert e.value.code == "reference_unsupported"
    p.write_bytes(b"")
    with pytest.raises(ri.ReferenceImageError) as e:
        ri.intake(p)
    assert e.value.code == "reference_unreadable"


@pytest.mark.parametrize("kind", ["png", "jpeg", "webp"])
def test_raster_formats_are_accepted_and_come_out_as_a_clean_png(tmp_path, kind):
    data = {"png": _png_bytes((300, 150)), "jpeg": _jpeg_with_gps(1), "webp": _webp_bytes()}[kind]
    p = tmp_path / f"r.{kind}"
    p.write_bytes(data)
    got = ri.intake(p)
    assert got["source_kind"] == kind and got["png"].startswith(PNG_MAGIC)
    assert _decode(got["png"]).size == (got["width"], got["height"])


def test_a_transparent_png_is_flattened_onto_white(tmp_path):
    from PIL import Image

    im = Image.new("RGBA", (40, 40), (0, 0, 0, 0))
    buf = io.BytesIO()
    im.save(buf, "PNG")
    p = tmp_path / "t.png"
    p.write_bytes(buf.getvalue())
    out = _decode(ri.intake(p)["png"]).convert("RGB")
    assert out.getpixel((5, 5)) == (255, 255, 255)


def test_a_large_image_is_scaled_down_to_the_long_edge(tmp_path):
    p = tmp_path / "big.png"
    p.write_bytes(_png_bytes((3000, 1500)))
    got = ri.intake(p)
    assert max(got["width"], got["height"]) == ri.REF_LONG_EDGE and got["downscaled"] is True
    assert got["height"] * 2 == got["width"]


def test_svg_is_rendered_as_a_picture(tmp_path):
    p = tmp_path / "r.svg"
    p.write_bytes(SVG_OK)
    got = ri.intake(p)
    assert got["source_kind"] == "svg" and got["width"] == ri.REF_LONG_EDGE
    assert got["height"] == ri.REF_LONG_EDGE // 2
    assert _decode(got["png"]).convert("RGB").getpixel((50, 50)) == (255, 0, 0)


def test_pdf_takes_only_the_first_page(tmp_path):
    got = ri.intake(_pdf(tmp_path / "r.pdf"))
    assert got["source_kind"] == "pdf" and got["png"].startswith(PNG_MAGIC)
    assert got["width"] > got["height"]  # 第一页 200×100（第二页是方的）


# ------------------------------------------------------------------ 超限


def test_over_the_byte_limit_is_refused_with_a_human_sentence_before_decoding(tmp_path):
    p = tmp_path / "huge.png"
    p.write_bytes(PNG_MAGIC + b"\0" * (ri.MAX_BYTES + 1))
    with pytest.raises(ri.ReferenceImageError) as e:
        ri.intake(p)
    assert e.value.code == "reference_too_large" and "10 MB" in str(e.value)
    assert "缩小" in str(e.value)
    # 上限可调（缺省 10 MB），边界上的那一字节
    ok = tmp_path / "ok.png"
    ok.write_bytes(_png_bytes())
    n = ok.stat().st_size
    assert ri.intake(ok, max_bytes=n)["png"]
    with pytest.raises(ri.ReferenceImageError):
        ri.intake(ok, max_bytes=n - 1)


def test_too_many_pixels_is_refused(tmp_path, monkeypatch):
    # 预算按本机内存算、随机器变（`hostmemory`）：本用例只看「超预算就拒」，把它钉回 6400 万
    monkeypatch.setattr(ri, "MAX_PIXELS", 64_000_000)
    p = tmp_path / "px.png"
    p.write_bytes(_png_bytes((9000, 9000), color=(255, 255, 255)))  # 压缩后很小，像素 8100 万
    assert p.stat().st_size < ri.MAX_BYTES
    with pytest.raises(ri.ReferenceImageError) as e:
        ri.intake(p)
    assert e.value.code == "reference_too_large"


def test_pillow_bomb_gate_is_raised_to_the_budget_for_intake(tmp_path, monkeypatch):
    # 14000×14000 = 1.96 亿像素：超过 Pillow 默认闸（约 1.79 亿）但在放宽后的预算内，不该被 Pillow 先拒
    from PIL import Image

    from tavotto.rendercore import raster

    monkeypatch.setattr(raster, "SOURCE_MAX_PIXELS", 400_000_000)
    monkeypatch.setattr(ri, "MAX_PIXELS", 400_000_000)
    p = tmp_path / "big.png"
    p.write_bytes(_png_bytes((14000, 14000), color=(255, 255, 255)))
    before = Image.MAX_IMAGE_PIXELS
    assert ri.intake(p)["png"].startswith(PNG_MAGIC)
    assert Image.MAX_IMAGE_PIXELS == before  # 闸用完还原


def test_a_corrupt_image_is_unreadable_not_a_crash(tmp_path):
    p = tmp_path / "bad.png"
    p.write_bytes(PNG_MAGIC + b"garbage")
    with pytest.raises(ri.ReferenceImageError) as e:
        ri.intake(p)
    assert e.value.code == "reference_unreadable"


# ------------------------------------------------------------------ EXIF / 位置去除


def test_exif_gps_and_icc_are_removed_and_the_orientation_is_applied(tmp_path):
    raw = _jpeg_with_gps(6)
    assert b"SecretCam" in raw and b"ICCPROFILE-SECRET" in raw  # 造图自检：原图里确实有
    p = tmp_path / "phone.jpg"
    p.write_bytes(raw)
    got = ri.intake(p)
    assert got["exif_removed"] is True and got["gps_removed"] is True
    assert (got["width"], got["height"]) == (50, 100)  # 方向 6 = 顺时针转 90°：摆正后变竖
    png = got["png"]
    for secret in (b"SecretCam", b"ICCPROFILE-SECRET", b"Exif", b"GPS"):
        assert secret not in png, secret
    im = _decode(png)
    assert not im.getexif() and "exif" not in im.info and "icc_profile" not in im.info
    assert set(im.info) <= {"dpi", "gamma", "srgb"}  # 没有文字块、没有位置、没有相机信息


def test_a_picture_without_metadata_reports_nothing_removed(tmp_path):
    p = tmp_path / "plain.png"
    p.write_bytes(_png_bytes())
    got = ri.intake(p)
    assert got["exif_removed"] is False and got["gps_removed"] is False


# ------------------------------------------------------------------ SVG 只当图片看、不执行


@pytest.mark.parametrize(
    "bad",
    [
        b'<svg xmlns="http://www.w3.org/2000/svg" width="10" height="10"><script>alert(1)</script></svg>',
        b'<svg xmlns="http://www.w3.org/2000/svg" width="10" height="10" onload="alert(1)"><rect width="5" height="5"/></svg>',
        b'<svg xmlns="http://www.w3.org/2000/svg" width="10" height="10"><foreignObject width="5" height="5"><div xmlns="http://www.w3.org/1999/xhtml">x</div></foreignObject></svg>',
        b'<svg xmlns="http://www.w3.org/2000/svg" xmlns:xlink="http://www.w3.org/1999/xlink" width="10" height="10"><image xlink:href="http://example.invalid/a.png" width="5" height="5"/></svg>',
        b'<?xml version="1.0"?><!DOCTYPE svg [<!ENTITY x SYSTEM "file:///etc/passwd">]><svg xmlns="http://www.w3.org/2000/svg" width="10" height="10"><text>&x;</text></svg>',
    ],
)
def test_an_svg_with_script_events_foreign_content_external_links_or_entities_is_refused(
    tmp_path, bad
):
    p = tmp_path / "evil.svg"
    p.write_bytes(bad)
    with pytest.raises(ri.ReferenceImageError) as e:
        ri.intake(p)
    assert e.value.code == "reference_svg_unsafe"
    assert "passwd" not in str(e.value) and "alert" not in str(e.value)  # 不回显输入内容


def test_svg_import_goes_through_the_restricted_parser(tmp_path, monkeypatch):
    """接收 SVG 一定先过受限解析（ADR 0189 的 `svgcheck.parse_svg`，与导入同一个，tolerant）；它拒了就根本不进渲染。"""
    from tavotto.rendercore import facade, svgcheck

    called = {"parse": 0}
    real = svgcheck.parse_svg

    def spy(data, **kw):
        called["parse"] += 1
        assert kw.get("tolerant") is True
        return real(data, **kw)

    monkeypatch.setattr(svgcheck, "parse_svg", spy)
    monkeypatch.setattr(facade, "host", lambda: (_ for _ in ()).throw(AssertionError("不该渲染")))
    p = tmp_path / "evil.svg"
    p.write_bytes(b'<svg xmlns="http://www.w3.org/2000/svg" width="1" height="1"><script/></svg>')
    with pytest.raises(ri.ReferenceImageError):
        ri.intake(p)
    assert called["parse"] == 1


INKSCAPE_SVG = b"""<?xml version="1.0" encoding="UTF-8" standalone="no"?>
<!-- Created with Inkscape -->
<svg xmlns="http://www.w3.org/2000/svg" xmlns:inkscape="http://www.inkscape.org/namespaces/inkscape"
 xmlns:sodipodi="http://sodipodi.sourceforge.net/DTD/sodipodi-0.dtd" width="200mm" height="100mm" viewBox="0 0 200 100">
<sodipodi:namedview id="nv" inkscape:zoom="1"/><metadata><x/></metadata>
<g inkscape:label="Layer 1" inkscape:groupmode="layer"><rect x="0" y="0" width="200" height="100" style="fill:#00f;-inkscape-stroke:none"/></g></svg>"""

GRADIENT_SVG = b"""<svg xmlns="http://www.w3.org/2000/svg" width="100" height="100" viewBox="0 0 100 100">
<defs><linearGradient id="g"><stop offset="0" stop-color="#ff0000"/><stop offset="0.5" stop-color="#00ff00"/><stop offset="1" stop-color="#0000ff"/></linearGradient></defs>
<rect width="100" height="100" fill="url(#g)"/></svg>"""


def test_editor_exported_svgs_are_accepted_as_pictures(tmp_path):
    """Inkscape / Illustrator 导出的 SVG 带私有命名空间与 metadata：和导入一样放过这些（安全规则一条不放），不能被当成「不安全」拒掉。"""
    p = tmp_path / "ink.svg"
    p.write_bytes(INKSCAPE_SVG)
    got = ri.intake(p)
    assert _decode(got["png"]).convert("RGB").getpixel((50, 50)) == (0, 0, 255)


def test_a_gradient_svg_is_flattened_to_a_solid_and_says_so(tmp_path):
    p = tmp_path / "g.svg"
    p.write_bytes(GRADIENT_SVG)
    got = ri.intake(p)
    assert got["gradient_flattened"] is True
    assert _decode(got["png"]).convert("RGB").getpixel((50, 50)) == (0, 255, 0)  # 中间色标
    plain = tmp_path / "plain.svg"
    plain.write_bytes(SVG_OK)
    assert ri.intake(plain)["gradient_flattened"] is False


def test_all_ten_foreign_style_eval_svgs_are_accepted():
    foreign = Path(__file__).resolve().parents[1] / "scripts" / "eval" / "harness" / "foreign"
    files = sorted(foreign.glob("*.svg"))
    assert len(files) == 10
    for f in files:
        assert ri.intake(f)["png"].startswith(PNG_MAGIC), f.name


def test_the_pixel_budget_matches_the_render_stack_constant():
    from tavotto.rendercore import raster

    assert ri.MAX_PIXELS == raster.SOURCE_MAX_PIXELS


# ------------------------------------------------------------------ 不落盘


class _WriteSpy:
    """记下被测代码期间所有「以写模式打开」的路径（`open` / `os.open`）。"""

    def __init__(self, monkeypatch):
        self.paths: list[str] = []
        import io as _io

        real_open, real_osopen = builtins.open, os.open

        def spy_open(file, mode="r", *a, **k):
            if isinstance(file, (str, bytes, os.PathLike)) and any(c in mode for c in "wax+"):
                self.paths.append(os.fsdecode(file))
            return real_open(file, mode, *a, **k)

        def spy_osopen(path, flags, *a, **k):
            if flags & (os.O_WRONLY | os.O_RDWR | os.O_CREAT):
                self.paths.append(os.fsdecode(path))
            return real_osopen(path, flags, *a, **k)

        monkeypatch.setattr(builtins, "open", spy_open)
        monkeypatch.setattr(
            _io, "open", spy_open
        )  # `Path.write_bytes` / `Path.open` 走的是 `io.open`
        monkeypatch.setattr(os, "open", spy_osopen)
        # Python ≤3.10：`Path.open` / `write_bytes` 经 `_NormalAccessor.open`，它在类定义时就绑定了 `io.open`，上面换不到
        import pathlib as _pathlib

        accessor = getattr(_pathlib, "_NormalAccessor", None)
        if accessor is not None and hasattr(accessor, "open"):
            monkeypatch.setattr(accessor, "open", staticmethod(spy_open))


def _tree(root: Path) -> dict[str, int]:
    return {
        str(p.relative_to(root)): p.stat().st_size for p in sorted(root.rglob("*")) if p.is_file()
    }


@pytest.mark.parametrize("kind", ["png", "jpeg", "svg", "pdf"])
def test_intake_writes_nothing_persistent_anywhere(tmp_path, monkeypatch, kind):
    src_dir = tmp_path / "src"
    src_dir.mkdir()
    p = src_dir / f"r.{kind}"
    if kind == "pdf":
        _pdf(p)
    else:
        p.write_bytes({"png": _png_bytes(), "jpeg": _jpeg_with_gps(), "svg": SVG_OK}[kind])
    before = _tree(src_dir)
    import tempfile

    tmp_before = set(os.listdir(tempfile.gettempdir()))
    spy = _WriteSpy(monkeypatch)
    got = ri.intake(p)
    assert got["png"]
    assert _tree(src_dir) == before  # 原文件所在目录零变化（没有缓存、没有副本）
    # 栅格路径一个文件都不写；SVG 只经一份临时 PDF（出来就删，不留在任何持久目录里）
    allowed_tmp = os.path.realpath(tempfile.gettempdir())
    for w in (
        p for p in spy.paths if p != os.devnull
    ):  # 后台线程 / 子进程偶尔以写模式开 /dev/null，不是落盘
        assert os.path.realpath(w).startswith(allowed_tmp), w
        assert not os.path.exists(w), (
            f"临时文件没删：{w}"
        )  # 渲染子进程的交换文件 / 临时 PDF 都是出来就删
    if kind in ("png", "jpeg"):
        assert [p for p in spy.paths if p != os.devnull] == []
    leftover = set(os.listdir(tempfile.gettempdir())) - tmp_before
    assert not [n for n in leftover if n.startswith(("tavotto-refimg-", "render-"))], leftover


# ------------------------------------------------------------------ 结构清单


OUTLINE = {
    "parts": [
        {"name": "细胞膜", "position": "中间一横带", "note": "双层"},
        {"name": "受体", "count": 2, "position": "膜上方", "inside": "细胞膜"},
        {"name": "配体", "position": "受体上方"},
    ],
    "connections": [{"from": "配体", "to": "受体", "kind": "arrow"}],
    "texts": [{"text": "受体", "near": "受体"}],
    "style": {"line": "细线 ~1pt", "palette": ["#935f21", "#004D84"], "gradient": False},
}


def test_a_good_outline_is_normalised_and_a_bad_one_is_named_problem_by_problem():
    clean, problems = ri.validate_outline(OUTLINE)
    assert problems == [] and [p["name"] for p in clean["parts"]] == ["细胞膜", "受体", "配体"]
    assert clean["parts"][2]["count"] == 1 and clean["style"]["palette"] == ["#935F21", "#004D84"]
    bad = copy.deepcopy(OUTLINE)
    bad["parts"].append({"name": "受体"})  # 重名
    bad["connections"].append({"from": "配体", "to": "不存在"})
    bad["texts"].append({"text": "x", "near": "也不存在"})
    bad["parts"][1]["count"] = 0
    bad["parts"][0]["inside"] = "细胞膜"  # 包含自己
    bad["style"]["palette"] = ["red"]
    bad["extra"] = 1
    clean, problems = ri.validate_outline(bad)
    assert clean == {}
    text = "；".join(problems)
    for needle in (
        "重名",
        "connections[1]",
        "texts[1].near",
        "count",
        "inside",
        "palette",
        "extra",
    ):
        assert needle in text, needle
    assert ri.validate_outline("x")[1] and ri.validate_outline({"parts": []})[1]
    too_many = {"parts": [{"name": f"p{i}"} for i in range(ri.MAX_PARTS + 1)]}
    assert ri.validate_outline(too_many)[0] == {}


# ------------------------------------------------------------------ 对照图


def test_the_sheet_puts_reference_and_render_side_by_side_in_equal_frames():
    ref = _png_bytes((400, 100), (255, 0, 0))  # 很宽
    ren = _png_bytes((100, 400), (0, 0, 255))  # 很高
    sheet = ri.compose_sheet(ref, ren, cell=300)
    im = _decode(sheet["png"]).convert("RGB")
    assert (im.width, im.height) == (sheet["width"], sheet["height"])
    assert im.width == 300 * 2 + ri.SHEET_GAP
    left = im.getpixel((150, im.height // 2))
    right = im.getpixel((300 + ri.SHEET_GAP + 150, im.height // 2))
    assert left == (255, 0, 0) and right == (0, 0, 255)  # 左参考、右渲染
    # 两边的框一样大：宽的那张居中、上下留白；高的那张撑满高度
    assert im.getpixel((150, 2)) == (255, 255, 255)
    assert im.getpixel((300 + ri.SHEET_GAP + 150, 2)) == (0, 0, 255)


# ------------------------------------------------------------------ 交付说明 / 免费与高级版口径


def _cov(**status):
    return [{"part": k, **v} for k, v in status.items()]


def test_finish_requires_every_part_to_be_accounted_for_and_names_the_missing():
    outline, _ = ri.validate_outline(OUTLINE)
    with pytest.raises(ri.ReferenceImageError) as e:
        ri.finish(
            outline,
            [{"part": "细胞膜", "status": "replicated"}],
            written=True,
            licensed=False,
            used_pro=False,
        )
    assert e.value.code == "reference_coverage_invalid"
    assert (
        "受体" in str(e.value)
        and "配体" in str(e.value)
        and e.value.detail["missing"]
        == [
            "受体",
            "配体",
        ]
    )


def test_approximated_or_missing_parts_need_a_reason_and_unknown_or_duplicate_parts_are_refused():
    outline, _ = ri.validate_outline(OUTLINE)
    base = [
        {"part": "细胞膜", "status": "replicated"},
        {"part": "受体", "status": "approximated"},  # 没写原因
        {"part": "配体", "status": "replicated"},
    ]
    with pytest.raises(ri.ReferenceImageError) as e:
        ri.finish(outline, base, written=True, licensed=True, used_pro=False)
    assert "原因" in str(e.value)
    base[1]["note"] = "参考图里是 Y 形，这里用矩形加圆近似"
    base.append({"part": "不存在", "status": "replicated"})
    base.append({"part": "配体", "status": "replicated"})
    with pytest.raises(ri.ReferenceImageError) as e:
        ri.finish(outline, base, written=True, licensed=True, used_pro=False)
    assert "不在结构清单里" in str(e.value) and "不止一次" in str(e.value)
    with pytest.raises(ri.ReferenceImageError):
        ri.finish(outline, "x", written=True, licensed=True, used_pro=False)


def test_the_honesty_note_lists_what_was_not_replicated_and_never_drops_it():
    outline, _ = ri.validate_outline(OUTLINE)
    out = ri.finish(
        outline,
        [
            {"part": "细胞膜", "status": "replicated"},
            {"part": "受体", "status": "approximated", "note": "参考图是 Y 形，用矩形近似"},
            {"part": "配体", "status": "missing", "note": "太小，没画"},
        ],
        written=True,
        licensed=False,
        used_pro=False,
        style_gaps=["渐变没有复刻，已用纯色"],
    )
    assert [c["part"] for c in out["not_replicated"]] == ["受体", "配体"]
    assert out["replicated"] == 1 and out["total"] == 3
    note = out["honesty_note"]
    for needle in ("受体", "只能近似", "Y 形", "配体", "没有画", "渐变没有复刻", "不保证逐像素"):
        assert needle in note, needle
    full = ri.finish(
        outline,
        [{"part": n["name"], "status": "replicated"} for n in outline["parts"]],
        written=True,
        licensed=True,
        used_pro=False,
    )
    assert full["not_replicated"] == [] and "3 个组成部分都画出来了" in full["honesty_note"]
    assert "warning" not in full
    unwritten = ri.finish(
        outline,
        [{"part": n["name"], "status": "replicated"} for n in outline["parts"]],
        written=False,
        licensed=True,
        used_pro=False,
    )
    assert "还没有写入" in unwritten["warning"]


def test_edition_wording_follows_the_existing_licence_and_what_was_actually_used():
    free = ri.edition(licensed=False, used_pro=False)
    assert free["licensed"] is False and "示意图框、文字和箭头的近似" in free["scope"]
    pro_idle = ri.edition(licensed=True, used_pro=False)
    assert "只用了免费的" in pro_idle["scope"]
    used = ri.edition(licensed=True, used_pro=True)
    assert used["used_pro_parts"] is True and "Pro功能" in used["scope"]


# ------------------------------------------------------------------ 账本：只在内存、随账本过期、换图作废清单


KEY = ("/p", "组图", "c1")


def test_the_reference_lives_only_in_the_ledger_and_a_new_image_voids_the_outline():
    ds.reset()
    assert ds.reference_view(KEY) is None  # 没有参考图：回包里不出现这个键
    v = ds.set_reference(KEY, {"png": b"x", "width": 10, "height": 5, "source_kind": "png"})
    assert v["has_outline"] is False and "png" not in v and v["reference_id"]
    ds.set_outline(KEY, {"parts": [{"name": "甲", "count": 1}]})
    assert ds.reference_view(KEY)["outline"]["parts"][0]["name"] == "甲"
    again = ds.set_reference(KEY, {"png": b"y", "width": 1, "height": 1, "source_kind": "png"})
    assert again["has_outline"] is False and again["reference_id"] != v["reference_id"]
    ds.reset(KEY)
    assert ds.get_reference(KEY) is None and ds.reference_view(KEY) is None
    with pytest.raises(KeyError):
        ds.set_outline(KEY, {"parts": []})


def test_the_reference_expires_with_the_ledger(monkeypatch):
    ds.reset()
    t = [1000.0]
    monkeypatch.setattr(ds, "_now", lambda: t[0])
    ds.set_reference(KEY, {"png": b"x", "width": 1, "height": 1, "source_kind": "png"})
    t[0] += ds.IDLE_TTL_S + 1
    assert ds.get_reference(KEY) is None
    ds.reset()


# ------------------------------------------------------------------ 插件工具层（端到端）


def A(name, point, off=(0, 0)):
    return {"anchor": {"item": {"name": name, "point": point}}, "offset_mm": list(off)}


def _items(title="复刻", at=(5, 8)):
    return [
        {"kind": "frame", "name": "frm", "title": title, "at_mm": list(at), "size_mm": [50, 30]},
        {
            "kind": "shape",
            "name": "red",
            "shape": "rect",
            "at": A("frm", "nw", (10, 10)),
            "size_mm": [10, 8],
            "attach": "nw",
            "fill": "#FF0000",
            "color": "#FF0000",
            "frame": "frm",
        },
        {
            "kind": "text",
            "name": "t",
            "text": "标",
            "at": A("red", "e", (3, 0)),
            "attach": "w",
            "frame": "frm",
        },
    ]


def _write_layout(root: Path):
    store = root / "tavottofile"
    store.mkdir(exist_ok=True)
    doc = {
        "schema": 3,
        "project": {"id": "p_test0001", "name": "t"},
        "canvases": [
            {
                "id": "c_main0001",
                "name": "图版 1",
                "page": dict(PAGE),
                "objects": [],
                "guides": [],
            }
        ],
        "activeCanvasId": "c_main0001",
        "createdAt": 0,
        "updatedAt": 0,
    }
    atomicio.write_json(store / "组图.json", doc, indent=1)


@pytest.fixture
def project(tmp_path):
    ds.reset()
    _write_layout(tmp_path)
    (tmp_path / "参考图.png").write_bytes(_png_bytes((240, 120), (30, 120, 200)))
    yield tmp_path
    ds.reset()


@pytest.fixture
def tool(project, monkeypatch):
    monkeypatch.setenv("TAVOTTO_MCP_ROOTS", str(project))
    from tavotto_mcp import server

    def call(name, **args):
        return server.call_tool(name, {"project_path": str(project), "layout": "组图", **args})

    return call


def _images(out):
    return [c for c in out["content"] if c.get("type") == "image"]


def _attach(tool, project):
    out = tool("tavotto_reference_attach", path=str(project / "参考图.png"))
    assert "isError" not in out, out
    return out


def test_attach_returns_the_picture_the_budget_untouched_and_the_free_pro_wording(tool, project):
    out = _attach(tool, project)
    assert [c["type"] for c in out["content"]][:2] == ["text", "image"]
    assert base64.b64decode(_images(out)[0]["data"]).startswith(PNG_MAGIC)
    sc = out["structuredContent"]
    assert sc["reference"]["reference_id"] and sc["reference"]["has_outline"] is False
    assert "preview" not in sc and "png" not in sc["reference"]  # 图字节不进结构化内容
    d = sc["drawing"]  # 接收参考图不占方案轮数、不占写入、不占截图
    assert (d["rounds_left"], d["writes_left"], d["renders_left"]) == (
        ds.ROUNDS_MAX,
        ds.WRITES_MAX,
        ds.RENDERS_MAX,
    )
    assert sc["edition"]["licensed"] is False and "示意图框、文字和箭头" in sc["edition"]["scope"]
    assert "不写进文档、项目目录或数据目录" in out["content"][0]["text"]
    assert sc["metadata_removed"] == {"exif": False, "gps": False}


def test_attach_refuses_big_unsupported_unsafe_and_out_of_scope_files_with_named_codes(
    tool, project, tmp_path_factory
):
    big = project / "big.png"
    big.write_bytes(PNG_MAGIC + b"\0" * (ri.MAX_BYTES + 1))
    out = tool("tavotto_reference_attach", path=str(big))
    assert out["isError"] and out["structuredContent"]["code"] == "reference_too_large"
    assert "10 MB" in out["structuredContent"]["error"]
    txt = project / "a.png"
    txt.write_bytes(b"hello")
    assert tool("tavotto_reference_attach", path=str(txt))["structuredContent"]["code"] == (
        "reference_unsupported"
    )
    evil = project / "e.svg"
    evil.write_bytes(
        b'<svg xmlns="http://www.w3.org/2000/svg" width="1" height="1"><script/></svg>'
    )
    assert tool("tavotto_reference_attach", path=str(evil))["structuredContent"]["code"] == (
        "reference_svg_unsafe"
    )
    assert tool("tavotto_reference_attach", path=str(project / "没有.png"))["isError"]
    outside = tmp_path_factory.mktemp("outside") / "x.png"
    outside.write_bytes(_png_bytes())
    refused = tool("tavotto_reference_attach", path=str(outside))
    assert refused["isError"]  # 授权范围外一律拒（与其它工具同一个守卫）
    # 全部失败过之后，这幅图没有留下参考图
    assert ds.get_reference(next(iter(ds._ledgers), ("", "", ""))) is None  # noqa: SLF001


def test_attach_by_content_works_for_files_outside_the_authorised_roots(tool, project):
    import base64 as b64

    out = tool("tavotto_reference_attach", data_base64=b64.b64encode(_jpeg_with_gps(6)).decode())
    assert "isError" not in out, out
    sc = out["structuredContent"]
    assert (sc["reference"]["width"], sc["reference"]["height"]) == (50, 100)  # 同样摆正
    assert sc["metadata_removed"] == {"exif": True, "gps": True}
    assert _images(out) and ds.get_reference(next(iter(ds._ledgers)))["png"].startswith(PNG_MAGIC)  # noqa: SLF001


def test_attach_by_content_has_the_same_limits_and_refusals(tool):
    import base64 as b64

    over = tool("tavotto_reference_attach", data_base64="A" * (ri.MAX_BYTES * 4 // 3 + 2000))
    assert over["structuredContent"]["code"] == "reference_too_large"
    big = tool(
        "tavotto_reference_attach",
        data_base64=b64.b64encode(PNG_MAGIC + b"\0" * (ri.MAX_BYTES + 1)).decode(),
    )
    assert big["structuredContent"]["code"] == "reference_too_large"
    assert tool("tavotto_reference_attach", data_base64="!!!not base64")["isError"]
    evil = b'<svg xmlns="http://www.w3.org/2000/svg" width="1" height="1"><script/></svg>'
    got = tool("tavotto_reference_attach", data_base64=b64.b64encode(evil).decode())
    assert got["structuredContent"]["code"] == "reference_svg_unsafe"
    junk = tool("tavotto_reference_attach", data_base64=b64.b64encode(b"hello").decode())
    assert junk["structuredContent"]["code"] == "reference_unsupported"
    both = tool("tavotto_reference_attach", path="x.png", data_base64="AAAA")
    assert both["structuredContent"]["code"] == "bad_arguments"
    assert tool("tavotto_reference_attach")["structuredContent"]["code"] == "bad_arguments"


def test_a_pdf_given_as_content_is_rendered_and_leaves_no_temp_behind(tmp_path):
    import tempfile

    pdf = _pdf(tmp_path / "r.pdf").read_bytes()
    before = set(os.listdir(tempfile.gettempdir()))
    got = ri.intake_bytes(pdf)
    assert got["source_kind"] == "pdf" and got["width"] > got["height"]
    assert not [
        n
        for n in set(os.listdir(tempfile.gettempdir())) - before
        if n.startswith(("tavotto-refimg-", "render-"))
    ]


def test_a_path_outside_the_roots_is_refused_and_the_reply_points_at_the_content_route(
    tool, tmp_path_factory
):
    outside = tmp_path_factory.mktemp("elsewhere") / "x.png"
    outside.write_bytes(_png_bytes())
    out = tool("tavotto_reference_attach", path=str(outside))
    sc = out["structuredContent"]
    assert out["isError"] and sc["code"] in ("path_out_of_scope", "path_denied")
    nxt = sc["next"]
    assert nxt["tool"] == "tavotto_reference_attach" and "data_base64" in nxt["args"]
    assert "不要让用户挪文件" in nxt["why"]


def test_sweep_removes_only_our_own_stale_temp_leftovers(monkeypatch, tmp_path):
    import time

    monkeypatch.setattr("tempfile.gettempdir", lambda: str(tmp_path))
    old = time.time() - ri.STALE_AFTER_S - 60
    stale_dir = tmp_path / "tavotto-refimg-abc"
    stale_dir.mkdir()
    (stale_dir / "ref.pdf").write_bytes(b"x")
    stale_rgba = tmp_path / "render-xyz.rgba"
    stale_rgba.write_bytes(b"x")
    stale_part = tmp_path / "render-xyz.rgba.part"
    stale_part.write_bytes(b"x")
    fresh = tmp_path / "render-fresh.rgba"
    fresh.write_bytes(b"x")
    other = tmp_path / "somebody-elses.rgba"
    other.write_bytes(b"x")
    other_dir = tmp_path / "tavotto-annotate-1"
    other_dir.mkdir()
    for p in (stale_dir, stale_rgba, stale_part, other, other_dir):
        os.utime(p, (old, old))
    assert ri.sweep_stale() == 3
    assert not stale_dir.exists() and not stale_rgba.exists() and not stale_part.exists()
    assert fresh.exists() and other.exists() and other_dir.exists()


def test_outline_needs_an_attached_reference_and_is_validated(tool, project):
    early = tool("tavotto_reference_outline", outline=OUTLINE)
    assert early["isError"] and early["structuredContent"]["code"] == "reference_not_attached"
    nxt = early["structuredContent"]["next"]
    assert nxt["tool"] == "tavotto_reference_attach" and nxt["args"]["layout"] == "组图"
    _attach(tool, project)
    bad = tool("tavotto_reference_outline", outline={"parts": [{"name": "甲"}, {"name": "甲"}]})
    assert bad["isError"] and bad["structuredContent"]["code"] == "reference_outline_invalid"
    assert "重名" in bad["structuredContent"]["error"]
    ok = tool("tavotto_reference_outline", outline=OUTLINE)
    assert "isError" not in ok and ok["structuredContent"]["reference"]["has_outline"] is True


def test_finish_before_an_outline_is_refused(tool, project):
    out = tool("tavotto_reference_finish", coverage=[])
    assert out["isError"] and out["structuredContent"]["code"] == "reference_not_attached"
    _attach(tool, project)
    out = tool("tavotto_reference_finish", coverage=[])
    assert out["isError"] and out["structuredContent"]["code"] == "reference_not_attached"


def _plan_apply(tool, title="复刻", at=(5, 8)):
    scene = tool("tavotto_layout_scene")["structuredContent"]
    ops = [{"op": "add", "items": _items(title, at)}]
    plan = tool("tavotto_layout_edit_plan", ops=ops, base_revision=scene["base_revision"])
    assert "isError" not in plan, plan
    sc = plan["structuredContent"]
    done = tool(
        "tavotto_layout_edit_apply",
        ops=ops,
        base_revision=scene["base_revision"],
        echo_digest=sc["echo_digest"],
    )
    return plan, done


@needs_fonts
def test_the_outline_rides_along_on_every_plan_apply_and_render_reply_and_render_gives_a_sheet(
    tool, project
):
    _attach(tool, project)
    tool("tavotto_reference_outline", outline=OUTLINE)
    plan, done = _plan_apply(tool)
    for res in (plan, done):
        ref = res["structuredContent"]["reference"]
        assert [p["name"] for p in ref["outline"]["parts"]] == ["细胞膜", "受体", "配体"]
        assert "结构清单 3 个组成部分" in res["content"][0]["text"]
    rend = tool("tavotto_layout_render")
    assert "isError" not in rend
    sc = rend["structuredContent"]
    assert sc["reference"]["outline"]["parts"] and sc["reference_sheet"]["cell"] > 0
    assert "对照图" in rend["content"][0]["text"] and "左边是参考图" in rend["content"][0]["text"]
    sheet = _decode(base64.b64decode(_images(rend)[0]["data"])).convert("RGB")
    assert (sheet.width, sheet.height) == (
        sc["reference_sheet"]["width"],
        sc["reference_sheet"]["height"],
    )
    cell = sc["reference_sheet"]["cell"]
    assert sheet.getpixel((cell // 2, sheet.height // 2)) == (30, 120, 200)  # 左半是参考图
    assert sheet.width == cell * 2 + ri.SHEET_GAP
    assert sc["drawing"]["renders_left"] == ds.RENDERS_MAX - 1  # 对照图仍只占一张截图额度
    plain = tool("tavotto_layout_render", with_reference=False)
    assert "reference_sheet" not in plain["structuredContent"]
    assert _decode(base64.b64decode(_images(plain)[0]["data"])).width <= 1010


def test_without_a_reference_every_reply_is_unchanged(tool):
    plan, done = _plan_apply(tool)
    assert (
        "reference" not in plan["structuredContent"]
        and "reference" not in done["structuredContent"]
    )
    assert "参考图" not in plan["content"][0]["text"]


def test_a_reference_without_an_outline_is_nagged_in_the_reply_text(tool, project):
    _attach(tool, project)
    plan, _done = _plan_apply(tool)
    assert "还没写结构清单" in plan["content"][0]["text"]


@needs_fonts
def test_finish_reports_the_outline_the_honest_note_and_the_free_wording(tool, project):
    _attach(tool, project)
    tool("tavotto_reference_outline", outline=OUTLINE)
    _plan_apply(tool)
    cov = [
        {"part": "细胞膜", "status": "replicated"},
        {"part": "受体", "status": "approximated", "note": "Y 形用矩形近似"},
        {"part": "配体", "status": "missing", "note": "图里太小"},
    ]
    bad = tool("tavotto_reference_finish", coverage=cov[:1])
    assert bad["isError"] and bad["structuredContent"]["code"] == "reference_coverage_invalid"
    assert "受体" in bad["structuredContent"]["error"]
    out = tool("tavotto_reference_finish", coverage=cov, style_gaps=["渐变没有复刻，已用纯色"])
    assert "isError" not in out, out
    sc = out["structuredContent"]
    assert sc["written"] is True and "warning" not in sc
    assert [c["part"] for c in sc["not_replicated"]] == ["受体", "配体"]
    assert sc["outline"]["parts"][0]["name"] == "细胞膜"
    assert sc["edition"]["licensed"] is False and sc["edition"]["used_pro_parts"] is False
    text = out["content"][0]["text"]
    assert "Y 形用矩形近似" in text and "渐变没有复刻" in text


def test_replacing_the_reference_voids_the_old_outline(tool, project):
    _attach(tool, project)
    tool("tavotto_reference_outline", outline=OUTLINE)
    again = _attach(tool, project)
    assert again["structuredContent"]["reference"]["has_outline"] is False


@needs_fonts
def test_the_whole_flow_leaves_no_copy_of_the_picture_or_the_outline_on_disk(
    tool, project, tmp_path_factory, monkeypatch
):
    """attach → outline → plan → apply → render → finish 走完：项目目录与数据目录里除了排版 JSON 与撤销备份没有新文件，
    且没有任何文件（含排版 JSON、撤销备份）含参考图的字节或清单里的名字。"""
    data_dir = tmp_path_factory.mktemp("datadir")
    monkeypatch.setenv("TAVOTTO_DATA_DIR", str(data_dir))
    monkeypatch.setenv("TAVOTTO_MCP_ROOTS", str(project))
    ref_file = project / "参考图.png"
    original = ref_file.read_bytes()
    before = _tree(project)
    _attach(tool, project)
    clean = ds.get_reference(next(iter(ds._ledgers)))["png"]  # noqa: SLF001
    secret = "参考独有名称XYZ"
    tool("tavotto_reference_outline", outline={"parts": [{"name": secret}]})
    _plan_apply(tool)
    assert "isError" not in tool("tavotto_layout_render")
    out = tool("tavotto_reference_finish", coverage=[{"part": secret, "status": "replicated"}])
    assert "isError" not in out
    after = _tree(project)
    new = set(after) - set(before)
    assert all(n.startswith("tavottofile") for n in new), new  # 只有排版 / 撤销备份相关
    assert all(n.startswith(("state/agent-undo/", "state/doclocks/")) for n in _tree(data_dir)), (
        _tree(data_dir)
    )  # 只有已有的撤销备份与锁
    needles = (original, clean, secret.encode(), PNG_MAGIC + clean[8:64])
    for root in (project, data_dir):
        for f in root.rglob("*"):
            if f.is_file() and f != ref_file:
                blob = f.read_bytes()
                for n in needles:
                    assert n not in blob, (f, n[:12])


def test_the_write_spy_really_sees_pathlib_writes(tmp_path, monkeypatch):
    """反证：间谍必须抓得到 `Path.write_bytes`（它走 `io.open`），否则上面的「不落盘」测试是空的。"""
    spy = _WriteSpy(monkeypatch)
    (tmp_path / "x.bin").write_bytes(b"x")
    with (tmp_path / "y.txt").open("w") as fh:
        fh.write("y")
    assert [Path(p).name for p in spy.paths] == ["x.bin", "y.txt"]


# ------------------------------------------------------------------ 免费 / 高级版：沿用现有判定


def test_paid_items_are_detected_with_the_same_constant_the_engine_gate_uses():
    from tavotto.engine import mechanism
    from tavotto_mcp import bridge

    assert set(mechanism.PAID_KINDS) == {"glyph", "graph"}
    glyph_ops = [{"op": "add", "items": [{"kind": "frame"}, {"kind": "glyph", "name": "g"}]}]
    recipe_ops = [{"op": "add", "items": [{"kind": "glyph", "name": "g", "recipe": {}}]}]
    assert bridge._uses_paid(glyph_ops) and bridge._uses_paid(recipe_ops)  # noqa: SLF001
    assert bridge._uses_paid([{"kind": "glyph"}])  # noqa: SLF001 — 标注那条路（items 直接是列表）
    assert not bridge._uses_paid(_items())  # noqa: SLF001
    assert not bridge._uses_paid([{"op": "move", "ids": ["a"]}])  # noqa: SLF001


@needs_fonts
def test_a_free_account_asking_for_a_glyph_gets_the_existing_pro_required_not_a_new_rule(
    tool, project, monkeypatch
):
    from tavotto.engine import mechanism

    monkeypatch.setattr(mechanism, "licensed", lambda: False)
    _attach(tool, project)
    scene = tool("tavotto_layout_scene")["structuredContent"]
    items = _items() + [
        {
            "kind": "glyph",
            "name": "g",
            "glyph": "membrane",
            "at_mm": [10, 30],
            "frame": "frm",
            "params": {},
        }
    ]
    plan = tool(
        "tavotto_layout_edit_plan",
        ops=[{"op": "add", "items": items}],
        base_revision=scene["base_revision"],
    )
    sc = plan["structuredContent"]
    assert sc["code"] == "pro_required" and sc["feature"] == "mechanism-diagram"
    assert ds.used_pro(next(iter(ds._ledgers))) is False  # noqa: SLF001 — 失败的方案没写入，不记高级版用量


def test_a_write_with_a_paid_item_is_recorded_by_the_bridge_and_reaches_the_finish_edition(
    tool, project, monkeypatch
):
    """桥的接线：apply 写入成功时按条目里有没有 glyph / graph 记 `used_pro`（不直接调账本）。"""
    from tavotto.engine import mechanism

    monkeypatch.setattr(mechanism, "licensed", lambda: True)
    _attach(tool, project)
    tool("tavotto_reference_outline", outline={"parts": [{"name": "膜"}]})
    scene = tool("tavotto_layout_scene")["structuredContent"]
    ops = [{"op": "add", "items": _items() + [{"kind": "glyph", "name": "g", "glyph": "membrane"}]}]
    monkeypatch.setattr(
        ve,
        "commit",
        lambda *a, **k: {"written": True, "undo_token": "tok1", "revision": "r2", "changed": []},
    )
    done = tool(
        "tavotto_layout_edit_apply",
        ops=ops,
        base_revision=scene["base_revision"],
        echo_digest="x",
    )
    assert "isError" not in done, done
    assert ds.used_pro(next(iter(ds._ledgers))) is True  # noqa: SLF001
    out = tool("tavotto_reference_finish", coverage=[{"part": "膜", "status": "replicated"}])
    sc = out["structuredContent"]
    assert sc["edition"]["licensed"] is True and sc["edition"]["used_pro_parts"] is True
    assert "Pro功能" in sc["edition"]["scope"]


def test_a_free_only_write_is_not_counted_as_pro(tool, project, monkeypatch):
    _attach(tool, project)
    scene = tool("tavotto_layout_scene")["structuredContent"]
    monkeypatch.setattr(
        ve,
        "commit",
        lambda *a, **k: {"written": True, "undo_token": "tok1", "revision": "r2", "changed": []},
    )
    tool(
        "tavotto_layout_edit_apply",
        ops=[{"op": "add", "items": _items()}],
        base_revision=scene["base_revision"],
        echo_digest="x",
    )
    assert ds.used_pro(next(iter(ds._ledgers))) is False  # noqa: SLF001


# ------------------------------------------------------------------ 样式映射（接 3a / 3b 样式变量）


KEEP_OUTLINE = {
    "parts": [{"name": "膜"}, {"name": "受体"}],
    "style": {
        "keep_reference_palette": True,
        "palette": ["#112233", "#445566", "#778899"],
        "palette_map": [
            {"role": "accent", "fill": "#112233", "line": "#445566"},
            {"role": "arrow", "line": "#112233"},
        ],
        "line_weight": "thin",
        "corner_size": "small",
    },
}


def test_palette_map_and_token_hints_are_validated_by_shape():
    clean, problems = ri.validate_outline(KEEP_OUTLINE)
    assert problems == [] and clean["style"]["palette_map"][0] == {
        "role": "accent",
        "fill": "#112233",
        "line": "#445566",
    }
    bad = copy.deepcopy(KEEP_OUTLINE)
    bad["style"]["palette_map"] = [
        {"role": "不存在", "fill": "#112233"},
        {"role": "accent"},  # 一项都没给
        {"role": "organelle", "fill": "red"},
        {"role": "arrow", "fill": "#112233"},  # 箭头没有 fill
        {"role": "text", "line": "#112233", "extra": 1},
        {"role": "container", "stroke": 99},
    ]
    bad["style"]["line_weight"] = "huge"
    bad["style"]["corner_size"] = "round"
    _, problems = ri.validate_outline(bad)
    text = "；".join(problems)
    for needle in (
        "不是已知角色",
        "至少给",
        "#RRGGBB",
        "没有 fill",
        "只许 role",
        "线宽",
        "line_weight",
        "corner_size",
    ):
        assert needle in text, needle
    dup = copy.deepcopy(KEEP_OUTLINE)
    dup["style"]["palette_map"].append({"role": "accent", "fill": "#ABCDEF"})
    assert "重复" in "；".join(ri.validate_outline(dup)[1])
    # palette 里不再接受 `#RRGGBB` 后面拖着别的字符
    junk = {"parts": [{"name": "a"}], "style": {"palette": ["#112233zzz"]}}
    assert ri.validate_outline(junk)[1]


def test_the_default_plan_leaves_every_token_alone_and_only_hints_which_token_to_use():
    outline, _ = ri.validate_outline(
        {
            "parts": [{"name": "a"}],
            "style": {"line_weight": "bold", "corner_size": "medium", "palette": ["#112233"]},
        }
    )
    plan = ri.style_plan(outline)
    assert plan["palette"] == "canvas" and plan["frame_tokens"] is None
    assert plan["item_hints"] == {
        "strokePt": "stroke.bold"
    }  # 圆角还没有 token 绑定：只记录、不发提示
    assert "radius" not in str(plan["item_hints"]) and outline["style"]["corner_size"] == "medium"
    assert "不要写死颜色" in plan["how"] and "跟当前画布" in plan["how"]
    assert ri.style_plan(ri.validate_outline({"parts": [{"name": "a"}]})[0])["item_hints"] == {}


def test_keeping_the_reference_palette_becomes_a_frame_level_override_with_unmatched_named():
    outline, _ = ri.validate_outline(KEEP_OUTLINE)
    plan = ri.style_plan(outline)
    assert plan["palette"] == "reference"
    assert plan["frame_tokens"] == {
        "values": {
            "roles.accent.fill": "#112233",
            "roles.accent.line": "#445566",
            "arrow.line": "#112233",
        }
    }
    assert plan["unmatched_colors"] == ["#778899"]  # 列了却没对上任何角色
    # 每个值都过样式变量自己的校验（框条目的 tokens 会被引擎严格再核一次）
    from tavotto.engine import styletokens

    styletokens.check_overrides(plan["frame_tokens"])
    no_map = ri.validate_outline(
        {"parts": [{"name": "a"}], "style": {"keep_reference_palette": True}}
    )[0]
    assert (
        ri.style_plan(no_map)["frame_tokens"] is None
        and "palette_map" in ri.style_plan(no_map)["warning"]
    )
    not_keep = copy.deepcopy(KEEP_OUTLINE)
    not_keep["style"]["keep_reference_palette"] = False
    p2 = ri.style_plan(ri.validate_outline(not_keep)[0])
    assert p2["frame_tokens"] is None and "keep_reference_palette" in p2["warning"]


def _outline_without_keep(**style):
    out = copy.deepcopy(KEEP_OUTLINE)
    del out["style"]["keep_reference_palette"]
    out["style"].update(style)
    return out


def test_palette_map_without_keep_flag_keeps_the_reference_palette_by_default():
    """用户 2026-12-04 定：复刻外来风格的参考图，缺省照搬参考图配色。清单给了 palette_map 而没写 keep_reference_palette 就按 true。"""
    outline, problems = ri.validate_outline(_outline_without_keep())
    assert not problems and "keep_reference_palette" not in outline["style"]
    plan = ri.style_plan(outline)
    assert plan["palette"] == "reference" and plan["frame_tokens"]["values"] == {
        "roles.accent.fill": "#112233",
        "roles.accent.line": "#445566",
        "arrow.line": "#112233",
    }  # 仍落成框级覆盖（现有机制不变），用户在样式面板一键换回统一配色
    assert "warning" not in plan


def test_only_an_explicit_false_goes_back_to_the_canvas_style_variables():
    out = _outline_without_keep()
    out["style"]["keep_reference_palette"] = False
    plan = ri.style_plan(ri.validate_outline(out)[0])
    assert plan["palette"] == "canvas" and plan["frame_tokens"] is None
    assert "keep_reference_palette" in plan["warning"]


def test_palette_without_map_cannot_be_mapped_and_says_how_to_keep_it():
    out = _outline_without_keep()
    del out["style"]["palette_map"]
    plan = ri.style_plan(ri.validate_outline(out)[0])
    assert plan["palette"] == "canvas" and plan["frame_tokens"] is None
    assert "palette_map" in plan["warning"] and "照搬" in plan["warning"]


def test_no_style_clues_at_all_stays_on_the_canvas_without_a_warning():
    plan = ri.style_plan(ri.validate_outline({"parts": [{"name": "a"}]})[0])
    assert plan["palette"] == "canvas" and "warning" not in plan


def test_style_report_note_for_canvas_palette_tells_how_to_switch():
    out = _outline_without_keep()
    del out["style"]["palette_map"]
    rep = ri.style_report(ri.validate_outline(out)[0], {"objects": []}, [])
    assert rep["palette_used"] == "canvas" and "palette_map" in rep["note"]


def test_guide_and_tool_description_say_default_keep_and_the_example_does_not_teach_false():
    doc = (
        Path(__file__).resolve().parents[1]
        / "codex-plugin/skills/tavotto-figure/references/reference-replicate.md"
    ).read_text(encoding="utf-8")
    assert "缺省照搬参考图配色" in doc and "keep_reference_palette: false" in doc
    example = doc[doc.index('"style": {"line"') : doc.index("}}", doc.index('"style": {"line"'))]
    assert (
        "keep_reference_palette" not in example and "palette_map" in example
    )  # 示例照抄也不会写 false
    from tavotto_mcp import server

    outline_tool = next(
        t for t in server._reference_tools() if t["name"] == "tavotto_reference_outline"
    )
    assert "缺省照搬" in outline_tool["description"]


def _role_items(frame_tokens=None, title="复刻"):
    items = _items(title)
    del items[1:]  # 只留框
    if frame_tokens:
        items[0]["tokens"] = frame_tokens
    items += [
        {
            "kind": "shape",
            "name": "inside",
            "shape": "rect",
            "role": "accent",
            "at": A("frm", "nw", (4, 4)),
            "size_mm": [6, 6],
            "attach": "nw",
            "frame": "frm",
        },
        {
            "kind": "shape",
            "name": "beyond",
            "shape": "rect",
            "role": "accent",
            "at": A("frm", "e", (5, 0)),
            "size_mm": [6, 6],
            "attach": "w",
        },
    ]
    return items


def _fills(project):
    """落地后对象的名字由引擎按「角色 + 身份」生成：框里那个按 x 最靠左认、框外那个最靠右。"""
    from tavotto.engine import layoutannotate as la

    objs = la.open_layout(project, "组图").doc["canvases"][0]["objects"]
    shapes = [
        o
        for o in objs
        if o.get("type") == "shape" and not str(o.get("name") or "").startswith("示意图框")
    ]
    shapes.sort(key=lambda o: o["x"])
    assert len(shapes) == 2, [o.get("name") for o in shapes]
    return {"inside": shapes[0], "beyond": shapes[1]}


def _add(tool, items):
    scene = tool("tavotto_layout_scene")["structuredContent"]
    ops = [{"op": "add", "items": items}]
    plan = tool("tavotto_layout_edit_plan", ops=ops, base_revision=scene["base_revision"])
    assert "isError" not in plan and plan["structuredContent"]["ok"], plan
    done = tool(
        "tavotto_layout_edit_apply",
        ops=ops,
        base_revision=scene["base_revision"],
        echo_digest=plan["structuredContent"]["echo_digest"],
    )
    assert done["structuredContent"]["written"]
    return done


def _canvas_tokens(tool, tokens):
    scene = tool("tavotto_layout_scene")["structuredContent"]
    ops = [{"op": "set_tokens", "tokens": tokens}]
    plan = tool("tavotto_layout_edit_plan", ops=ops, base_revision=scene["base_revision"])
    tool(
        "tavotto_layout_edit_apply",
        ops=ops,
        base_revision=scene["base_revision"],
        echo_digest=plan["structuredContent"]["echo_digest"],
    )


@needs_fonts
def test_default_replication_writes_roles_so_the_result_follows_the_canvas_tokens(tool, project):
    _attach(tool, project)
    out = tool(
        "tavotto_reference_outline",
        outline={"parts": [{"name": "膜"}], "style": {"line_weight": "thin"}},
    )
    assert out["structuredContent"]["style_plan"]["palette"] == "canvas"
    _add(tool, _role_items())
    f = _fills(project)
    assert f["inside"]["fill"] == f["beyond"]["fill"] == "#DA7452"  # 缺省调色板的 accent
    assert f["inside"]["styleRefs"]["fill"]["ref"] == "roles.accent.fill"  # 记的是引用，不是写死
    _canvas_tokens(tool, {"roles.accent.fill": "#ABCDEF"})
    f = _fills(project)
    assert f["inside"]["fill"] == f["beyond"]["fill"] == "#ABCDEF"  # 改画布变量，复刻产物全跟着变
    fin = tool("tavotto_reference_finish", coverage=[{"part": "膜", "status": "replicated"}])
    st = fin["structuredContent"]["style"]
    assert st["palette_used"] == "canvas" and st["frame_override_applied"] is False
    assert "按当前画布的样式变量" in fin["structuredContent"]["honesty_note"]


@needs_fonts
def test_kept_palette_lives_in_the_frame_override_only_and_canvas_changes_do_not_move_it(
    tool, project
):
    _attach(tool, project)
    out = tool("tavotto_reference_outline", outline=KEEP_OUTLINE)
    ft = out["structuredContent"]["style_plan"]["frame_tokens"]
    assert (
        ft["values"]["roles.accent.fill"] == "#112233"
        and "style_plan.frame_tokens" in out["content"][0]["text"]
    )
    _add(tool, _role_items(frame_tokens=ft))
    f = _fills(project)
    assert f["inside"]["fill"] == "#112233" and f["inside"]["color"] == "#445566"  # 框里：参考配色
    assert f["beyond"]["fill"] == "#DA7452"  # 框外不受影响
    assert f["inside"]["styleRefs"]["fill"]["ref"] == "roles.accent.fill"  # 仍是角色引用，没写死
    _canvas_tokens(tool, {"roles.accent.fill": "#ABCDEF"})
    f = _fills(project)
    assert f["inside"]["fill"] == "#112233"  # 保留配色的框不跟着画布变
    assert f["beyond"]["fill"] == "#ABCDEF"  # 框外照常跟画布
    fin = tool(
        "tavotto_reference_finish",
        coverage=[{"part": "膜", "status": "replicated"}, {"part": "受体", "status": "replicated"}],
    )
    sc = fin["structuredContent"]
    assert sc["style"] == {
        "palette_requested": "reference",
        "palette_used": "reference",
        "frame_override_applied": True,
        "unmatched_colors": ["#778899"],
        "note": sc["style"]["note"],
    }
    assert "参考图提取的一套" in sc["honesty_note"] and "#778899" in sc["honesty_note"]


@needs_fonts
def test_asking_to_keep_the_palette_but_not_writing_the_override_is_reported_honestly(
    tool, project
):
    _attach(tool, project)
    tool("tavotto_reference_outline", outline=KEEP_OUTLINE)
    _add(tool, _role_items())  # 没把 frame_tokens 写进框
    fin = tool(
        "tavotto_reference_finish",
        coverage=[{"part": "膜", "status": "replicated"}, {"part": "受体", "status": "replicated"}],
    )
    sc = fin["structuredContent"]
    assert (
        sc["style"]["palette_requested"] == "reference" and sc["style"]["palette_used"] == "canvas"
    )
    assert sc["style"]["frame_override_applied"] is False
    assert "实际用的是画布的样式变量" in sc["honesty_note"]


def _finish_all(tool):
    return tool(
        "tavotto_reference_finish",
        coverage=[{"part": "膜", "status": "replicated"}, {"part": "受体", "status": "replicated"}],
    )["structuredContent"]


@needs_fonts
def test_another_frame_with_the_same_tokens_does_not_count_as_this_replications_frame(
    tool, project
):
    """Codex P2：别的框恰好有同样的 token 值，不能让「保留配色」被误报成已落地。"""
    decoy = _role_items(
        frame_tokens={
            "values": ri.style_plan(ri.validate_outline(KEEP_OUTLINE)[0])["frame_tokens"]["values"]
        },
        title="别人的框",
    )
    _add(tool, decoy)  # 挂参考图之前写的、带同样值的框
    _attach(tool, project)
    tool("tavotto_reference_outline", outline=KEEP_OUTLINE)
    # 参考图挂上之后什么都没写：找不到这次复刻的框，不能声称用了参考配色
    sc = _finish_all(tool)["style"]
    assert sc["palette_used"] == "unverified" and sc["frame_override_applied"] is None
    assert "不能说已经保留" in sc["note"]
    # 之后写了自己的框、却没带覆盖：只看自己的框 → 没落地（决不因为 decoy 而报 reference）
    scene = tool("tavotto_layout_scene")["structuredContent"]
    own = _role_items(title="我的框")
    for it in own:
        if it.get("name") in ("inside", "beyond"):
            it["name"] = it["name"] + "2"
    own[0]["at_mm"] = [5, 45]
    own[0]["name"] = "frm"
    ops = [{"op": "add", "items": own}]
    plan = tool("tavotto_layout_edit_plan", ops=ops, base_revision=scene["base_revision"])
    assert plan["structuredContent"]["ok"], plan["structuredContent"]
    tool(
        "tavotto_layout_edit_apply",
        ops=ops,
        base_revision=scene["base_revision"],
        echo_digest=plan["structuredContent"]["echo_digest"],
    )
    sc = _finish_all(tool)["style"]
    assert sc["palette_used"] == "canvas" and sc["frame_override_applied"] is False


@needs_fonts
def test_set_tokens_on_an_older_frame_after_attaching_counts_as_this_replications_frame(
    tool, project
):
    _add(tool, _role_items(title="早先的框"))  # 挂参考图之前就有的框
    _attach(tool, project)
    out = tool("tavotto_reference_outline", outline=KEEP_OUTLINE)
    values = out["structuredContent"]["style_plan"]["frame_tokens"]["values"]
    scene = tool("tavotto_layout_scene")["structuredContent"]
    ops = [{"op": "set_tokens", "frame": "示意图框 · 早先的框", "tokens": values}]
    plan = tool("tavotto_layout_edit_plan", ops=ops, base_revision=scene["base_revision"])
    assert plan["structuredContent"]["ok"], plan["structuredContent"]
    tool(
        "tavotto_layout_edit_apply",
        ops=ops,
        base_revision=scene["base_revision"],
        echo_digest=plan["structuredContent"]["echo_digest"],
    )
    sc = _finish_all(tool)["style"]
    assert sc["palette_used"] == "reference" and sc["frame_override_applied"] is True


@needs_fonts
def test_a_kept_palette_frame_reported_in_added_by_the_annotate_path_is_counted(
    tool, project, monkeypatch
):
    """Codex P2：标注写入（`tavotto_layout_annotate_apply`）回的是 `added`、没有 `changed`——这条路径回报的新对象也要进账本，交付说明才核得到。
    （标注路径本身不收 `frame` 条目，所以这里用已有的带框级配色的框 + 假的 `commit` 回包，验的是桥对回包形状的接线。）"""
    from tavotto.engine import layoutannotate as la

    # 一个已经带框级参考配色的框（挂参考图之前写好；它本身不算这次复刻的）
    values = ri.style_plan(ri.validate_outline(KEEP_OUTLINE)[0])["frame_tokens"]
    _add(tool, _role_items(frame_tokens=values, title="已有"))
    frame_id = next(
        o["id"]
        for o in la.open_layout(project, "组图").doc["canvases"][0]["objects"]
        if o.get("styleTokens")
    )
    _attach(tool, project)
    tool("tavotto_reference_outline", outline=KEEP_OUTLINE)
    scene = tool("tavotto_layout_scene")["structuredContent"]
    monkeypatch.setattr(
        la,
        "commit",
        lambda *a, **k: {
            "written": True,
            "undo_token": "tokA",
            "revision": "r9",
            "added": [frame_id],
        },
    )
    done = tool(
        "tavotto_layout_annotate_apply",
        items=[{"kind": "text", "name": "t", "text": "x"}],
        base_revision=scene["base_revision"],
        echo_digest="x",
    )
    assert "isError" not in done, done
    assert "changed" not in done["structuredContent"]
    sc = _finish_all(tool)["style"]
    assert sc["palette_used"] == "reference" and sc["frame_override_applied"] is True


def test_note_touched_takes_both_added_and_changed_ids_in_any_shape(monkeypatch):
    from tavotto_mcp import bridge

    got = []
    fake = type("D", (), {"note_touched": staticmethod(lambda k, ids: got.append(ids))})
    bridge._note_touched(fake, "k", {"added": ["a1"], "changed": ["c1", {"id": "c2"}]})  # noqa: SLF001
    assert sorted(got[0]) == ["a1", "c1", "c2"]
    got.clear()
    bridge._note_touched(fake, "k", {"added": None})  # noqa: SLF001
    assert got == [[]]
    bridge._note_touched(object(), "k", {"added": ["x"]})  # noqa: SLF001 — 旧引擎没有这个函数：不动、不抛


def test_touched_ids_are_only_recorded_while_a_reference_is_attached_and_reset_with_a_new_one():
    key = ("/p", "组图", "touch")
    ds.reset()
    ds.note_touched(key, ["a"])  # 没有参考图：不记
    assert ds.touched_ids(key) == []
    ds.set_reference(key, {"png": b"x", "width": 1, "height": 1, "source_kind": "png"})
    ds.note_touched(key, ["a", 5, "b"])
    assert ds.touched_ids(key) == ["a", "b"]
    ds.set_reference(key, {"png": b"y", "width": 1, "height": 1, "source_kind": "png"})
    assert ds.touched_ids(key) == []  # 换参考图 = 新一单活
    ds.reset()


def test_an_old_engine_without_style_mapping_keeps_the_clues_in_the_outline_only(
    tool, project, monkeypatch
):
    """旧引擎：没有 `style_plan` / `style_report`，`validate_outline` 也不认三个新键——桥去掉它们、清单照记、不报错，交付没有 style 键。"""
    real = ri.validate_outline

    def old_validate(raw):
        st = (raw or {}).get("style") or {}
        if set(st) & {"palette_map", "line_weight", "corner_size"}:
            return {}, ["style 未知字段"]
        return real(raw)

    monkeypatch.delattr(ri, "style_plan")
    monkeypatch.delattr(ri, "style_report")
    monkeypatch.setattr(ri, "validate_outline", old_validate)
    _attach(tool, project)
    out = tool("tavotto_reference_outline", outline=KEEP_OUTLINE)
    assert "isError" not in out, out
    sc = out["structuredContent"]
    assert sc["style_plan"] == {"palette": "canvas", "frame_tokens": None, "recorded_only": True}
    assert sc["reference"]["outline"]["style"]["keep_reference_palette"] is True
    assert "palette_map" not in sc["reference"]["outline"]["style"]
    fin = tool(
        "tavotto_reference_finish",
        coverage=[{"part": "膜", "status": "replicated"}, {"part": "受体", "status": "replicated"}],
    )
    assert "isError" not in fin and "style" not in fin["structuredContent"]


def test_without_the_strip_an_old_engine_would_reject_the_new_style_keys(
    tool, project, monkeypatch
):
    """反证：旧引擎的校验确实会拒新键（上一条的假引擎有牙齿）。"""
    real = ri.validate_outline
    monkeypatch.setattr(
        ri,
        "validate_outline",
        lambda raw: (
            ({}, ["style 未知字段"])
            if "palette_map" in ((raw or {}).get("style") or {})
            else real(raw)
        ),
    )
    monkeypatch.setattr(ri, "style_plan", ri.style_plan, raising=True)  # 新引擎：不剥，直接给旧校验
    _attach(tool, project)
    out = tool("tavotto_reference_outline", outline=KEEP_OUTLINE)
    assert out["isError"] and out["structuredContent"]["code"] == "reference_outline_invalid"


# ------------------------------------------------------------------ 新插件 + 旧引擎（能力探测）


def _old_record_write(key, undo_token, revision_after=None, revision_before=None):
    """父提交那版 `drawingsession.record_write` 的签名：没有 `used_pro`。"""
    return _REAL_RECORD_WRITE(key, undo_token, revision_after, revision_before)


_REAL_RECORD_WRITE = ds.record_write


def _paid_apply(tool, monkeypatch):
    scene = tool("tavotto_layout_scene")["structuredContent"]
    ops = [{"op": "add", "items": _items() + [{"kind": "glyph", "name": "g", "glyph": "membrane"}]}]
    monkeypatch.setattr(
        ve,
        "commit",
        lambda *a, **k: {"written": True, "undo_token": "tokOLD", "revision": "r2", "changed": []},
    )
    return tool(
        "tavotto_layout_edit_apply", ops=ops, base_revision=scene["base_revision"], echo_digest="x"
    )


def test_an_old_engine_record_write_without_used_pro_still_records_a_paid_write(tool, monkeypatch):
    monkeypatch.setattr(ds, "record_write", _old_record_write)
    done = _paid_apply(tool, monkeypatch)
    assert "isError" not in done, done  # 不能「文件已写、额度已扣，结果却报失败」
    key = next(iter(ds._ledgers))  # noqa: SLF001
    assert [c["undo_token"] for c in ds.undo_chain(key)] == ["tokOLD"]  # 撤销令牌进了链
    assert done["structuredContent"]["drawing"]["writes_left"] == ds.WRITES_MAX - 1


def test_without_the_probe_the_old_signature_would_blow_up_after_the_write(tool, monkeypatch):
    """反证：把探测换成「照传」，旧签名上就是写盘后抛错（这条用例证明上一条的假引擎有牙齿）。"""
    from tavotto_mcp import bridge

    monkeypatch.setattr(ds, "record_write", _old_record_write)
    monkeypatch.setattr(bridge, "_pro_kw", lambda _ds, payload: {"used_pro": True})
    with pytest.raises(TypeError, match="used_pro"):
        _paid_apply(tool, monkeypatch)


def test_the_probe_passes_used_pro_when_the_engine_knows_it(tool, monkeypatch):
    from tavotto_mcp import bridge

    assert bridge._pro_kw(ds, [{"kind": "glyph"}]) == {"used_pro": True}  # noqa: SLF001
    assert bridge._pro_kw(ds, [{"kind": "text"}]) == {}  # noqa: SLF001
    monkeypatch.setattr(ds, "record_write", _old_record_write)
    assert bridge._pro_kw(ds, [{"kind": "glyph"}]) == {}  # noqa: SLF001
    assert bridge._pro_kw(None, [{"kind": "glyph"}]) == {}  # noqa: SLF001


@pytest.mark.parametrize(
    "module,attr",
    [
        ("drawingsession", "set_reference"),
        ("drawingsession", "used_pro"),
        ("referenceimage", "intake_bytes"),
        ("referenceimage", "sweep_stale"),
    ],
)
def test_an_engine_missing_any_reference_api_hides_the_tools_and_leaves_the_old_flow_alone(
    tool, monkeypatch, module, attr
):
    from tavotto_mcp import bridge, server

    mod = {"drawingsession": ds, "referenceimage": ri}[module]
    monkeypatch.delattr(mod, attr)
    assert bridge.reference_available() is False
    names = {t["name"] for t in server._tools()}  # noqa: SLF001
    assert "tavotto_layout_render" in names and "tavotto_reference_attach" not in names
    out = tool("tavotto_reference_attach", data_base64="AAAA")
    assert out["isError"] and out["structuredContent"]["code"] == "reference_unavailable"
    # 旧流程照常：plan / apply 不带 reference 键、不报错
    plan, done = _plan_apply(tool)
    assert (
        "reference" not in plan["structuredContent"]
        and "reference" not in done["structuredContent"]
    )


# ------------------------------------------------------------------ 工具说明与隐私


def test_tool_descriptions_state_the_privacy_facts_the_limits_and_no_tracing(tool):
    from tavotto_mcp import server

    tools = {t["name"]: t for t in server._tools()}  # noqa: SLF001
    att = tools["tavotto_reference_attach"]["description"]
    for needle in (
        "10 MB",
        "EXIF",
        "不写进文档、项目目录或数据目录",
        "只放在会话内存里",
        "data_base64",
        "不执行",
        "发给用户的 AI",
        "不做位图描摹",
    ):
        assert needle in att, needle
    assert "honesty_note" in tools["tavotto_reference_finish"]["description"]
    doc = (
        Path(__file__).resolve().parents[1]
        / "codex-plugin/skills/tavotto-figure/references/reference-replicate.md"
    ).read_text(encoding="utf-8")
    assert (
        "示意图框 + 文字 + 箭头" in doc and "connections" in doc and "keep_reference_palette" in doc
    )
    assert "with_reference" in tools["tavotto_layout_render"]["inputSchema"]["properties"]


def test_the_approved_privacy_sentences_live_in_the_policy_not_the_connect_ai_dialog():
    """批准原文（ADR 0223 §4.3 / §十 第 1 条）不再放在「连接 AI」弹窗里（维护者 2026-12-11 要求移除），
    改由 docs/privacy.md 承载：英文原文逐字在隐私页；弹窗资源里不再有 `connectAi.outbound`。"""
    import json

    root = Path(__file__).resolve().parents[1]
    locales = root / "web" / "src" / "i18n" / "locales"
    for loc in ("zh-CN", "en-US"):
        dlg = json.loads((locales / loc / "dialogs.json").read_text(encoding="utf-8"))
        assert "outbound" not in dlg["settings"]["connectAi"]
    policy = (root / "docs" / "privacy.md").read_text(encoding="utf-8")
    assert (
        "While drawing, a screenshot of this part of the canvas after each round is sent to the AI you connected, so it can look and revise. The screenshot is used only in this session; Tavotto does not save or upload it anywhere else."
        in policy
    )
    assert (
        "\u201cReference replication\u201d sends the reference image you pick, what you ask for, and a screenshot of this part of the canvas after each round to the AI you connected, so it can look at the image and draw to match. These images are used only in this session; Tavotto does not save or upload them anywhere else."
        in policy
    )
    sent = "「参考图复刻」会把你选的参考图、你写的要求，以及每一轮画好后这一块画布的截图发给你连接的 AI，它才能看图对照着画；这些图只在这次会话里使用，Tavotto 不会另外保存或上传。"
    adr = (
        Path(__file__).resolve().parents[1] / "docs" / "adr" / "0223-agent-drawing-harness.md"
    ).read_text(encoding="utf-8")
    assert sent in adr  # 与 ADR 里批准的那一句同字
    assert ve is not None
