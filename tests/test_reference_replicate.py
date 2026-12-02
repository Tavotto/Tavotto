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


def test_too_many_pixels_is_refused(tmp_path):
    p = tmp_path / "px.png"
    p.write_bytes(_png_bytes((9000, 9000), color=(255, 255, 255)))  # 压缩后很小，像素 8100 万
    assert p.stat().st_size < ri.MAX_BYTES
    with pytest.raises(ri.ReferenceImageError) as e:
        ri.intake(p)
    assert e.value.code == "reference_too_large"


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
    for w in spy.paths:
        assert os.path.realpath(w).startswith(allowed_tmp), w
        assert not os.path.exists(w), (
            f"临时文件没删：{w}"
        )  # 渲染子进程的交换文件 / 临时 PDF 都是出来就删
    if kind in ("png", "jpeg"):
        assert spy.paths == []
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
    assert used["used_pro_parts"] is True and "高级版功能" in used["scope"]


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
    assert "高级版功能" in sc["edition"]["scope"]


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


def test_the_approved_privacy_sentence_is_in_the_connect_ai_dialog_resources():
    """连接 AI 页（`dialogs.json` 的 `connectAi.outbound.reference`）：用户批准原文逐字（ADR 0223 §4.3 / §十 第 1 条）。"""
    import json

    root = Path(__file__).resolve().parents[1] / "web" / "src" / "i18n" / "locales"
    zh = json.loads((root / "zh-CN" / "dialogs.json").read_text(encoding="utf-8"))
    sent = "「参考图复刻」会把你选的参考图、你写的要求，以及每一轮画好后这一块画布的截图发给你连接的 AI，它才能看图对照着画；这些图只在这次会话里使用，Tavotto 不会另外保存或上传。"

    def find(node):
        if isinstance(node, dict):
            if node.get("reference") == sent:
                return True
            return any(find(v) for v in node.values())
        return False

    assert find(zh)
    adr = (
        Path(__file__).resolve().parents[1] / "docs" / "adr" / "0223-agent-drawing-harness.md"
    ).read_text(encoding="utf-8")
    assert sent in adr  # 与 ADR 里批准的那一句同字
    assert ve is not None
