"""统一 ExportRequest（ADR 0031）：规范化、文件名规则、覆盖策略。

文件名规则是**严格同源对**（`web/src/lib/exportName.ts`）。这里跑 Python 侧，
`web/src/lib/exportName.golden.test.ts` 跑 TS 侧，两边**同一份向量**。
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

from tavotto.engine import exportreq

ROOT = Path(__file__).resolve().parent.parent
GOLDEN = ROOT / "tests" / "golden" / "filename_vectors.json"


# ----------------------------- golden 向量 ----------------------------------
def test_golden_vectors_match_this_implementation():
    """向量文件与本实现一致（vitest 断言 TS 侧也一致，两边同一份输入）。"""
    proc = subprocess.run(
        [sys.executable, str(ROOT / "scripts" / "gen_filename_vectors.py")],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    assert proc.returncode == 0, proc.stdout + proc.stderr


def test_golden_vectors_are_asserted_on_the_typescript_side_too():
    """光有 Python 一侧等于没看护——分叉正是从「只改了一边」开始的。"""
    ts = ROOT / "web" / "src" / "lib" / "exportName.golden.test.ts"
    assert ts.is_file()
    assert "tests/golden/filename_vectors.json" in ts.read_text(encoding="utf-8")


def test_golden_vectors_cover_every_rule():
    """每一条判据都得被向量碰过。碰不到的规则可以两侧分叉而没人发现。"""
    data = json.loads(GOLDEN.read_text(encoding="utf-8"))
    seen = {c["reason"] for c in data["check"] if c["reason"]}
    assert seen == {
        "empty",
        "whitespace_edge",
        "too_long",
        "control_char",
        "illegal_char",
        "trailing_dot",
        "dot_only",
        "reserved_name",
    }


def test_edge_whitespace_is_not_the_language_builtin():
    """判据不许退回 `str.strip()`。

    `str.strip()` 与 JS 的 `String.trim()` 认的字符集**不一样**：U+FEFF 只有
    JS 认，`\\x1c`–`\\x1f` 只有 Python 认。谁用了自己语言的内建函数，
    两侧就会对同一个名字给出不同答案——而那种分叉在单侧用例里永远看不见。
    """
    assert exportreq.check_filename("﻿Fig") == "whitespace_edge"
    assert exportreq.check_filename("Fig﻿") == "whitespace_edge"
    # `\x1c` 是 Python 的 strip() 认、JS 的 trim() 不认的那一类：两侧都必须
    # 把它判成控制字符（而不是一边"首尾空白"、一边"控制字符"）
    assert exportreq.check_filename("Fig\x1c") == "control_char"


# ------------------------------ 规范化 --------------------------------------
def _canvas_spec(**over):
    base = {
        "scope": "canvas",
        "filename": "Fig 1",
        "formats": ["pdf", "png"],
        "ppi": 600,
        "canvas": {"page_w_mm": 80, "page_h_mm": 60, "objects": []},
    }
    base.update(over)
    return base


_PDF_EXTRAS = (
    "pdf_panel_bookmarks",
    "pdf_panel_layers",
    "pdf_annotation_layer",
    "pdf_text_attachment",
)


def test_canvas_pdf_extras_default_to_all_on_when_omitted():
    """维护者 12-05：「全部都默认启用，不加开关」——不传 = 全开；显式 False 才关。"""
    payload = exportreq.normalize(_canvas_spec()).to_payload()
    assert all(payload.get(key) is True for key in _PDF_EXTRAS)
    for key in _PDF_EXTRAS:
        off = exportreq.normalize(_canvas_spec(**{key: False})).to_payload()
        assert key not in off
        assert all(off.get(other) is True for other in _PDF_EXTRAS if other != key)


@pytest.mark.parametrize(
    "overrides",
    [
        {"formats": ["png"]},
        {"scope": "original", "original": {"figure_id": "Fig1.pdf"}},
    ],
)
def test_pdf_extras_stay_off_without_a_canvas_pdf(overrides):
    payload = exportreq.normalize(_canvas_spec(**overrides)).to_payload()
    assert not any(key in payload for key in _PDF_EXTRAS)


@pytest.mark.parametrize(
    "overrides",
    [
        {"formats": ["png"]},
        {"scope": "original", "original": {"figure_id": "Fig1.pdf"}},
        {"pdf_panel_bookmarks": "true"},
    ],
)
def test_pdf_bookmarks_require_a_canvas_pdf_and_a_boolean(overrides):
    spec = _canvas_spec(**{"pdf_panel_bookmarks": True, **overrides})
    with pytest.raises(exportreq.ExportRequestError) as error:
        exportreq.normalize(spec)
    assert error.value.code == "bad_request"


@pytest.mark.parametrize(
    "overrides",
    [
        {"formats": ["png"]},
        {"scope": "original", "original": {"figure_id": "Fig1.pdf"}},
        {"pdf_panel_layers": "true"},
    ],
)
def test_pdf_panel_layers_require_a_canvas_pdf_and_a_boolean(overrides):
    spec = _canvas_spec(**{"pdf_panel_layers": True, **overrides})
    with pytest.raises(exportreq.ExportRequestError, match="PDF panel layers"):
        exportreq.normalize(spec)


def test_pdf_panel_layers_default_on_and_off_only_when_explicit_without_changing_the_visual_plan():
    plain = exportreq.normalize(_canvas_spec(pdf_panel_layers=False))
    layered = exportreq.normalize(_canvas_spec())
    assert "pdf_panel_layers" not in plain.to_payload()
    assert layered.to_payload()["pdf_panel_layers"] is True
    assert (
        exportreq.render_plan_ref(plain, [])["plan_identity"]
        == exportreq.render_plan_ref(layered, [])["plan_identity"]
    )


@pytest.mark.parametrize(
    "overrides",
    [
        {"formats": ["png"]},
        {"scope": "original", "original": {"figure_id": "Fig1.pdf"}},
        {"pdf_annotation_layer": "true"},
    ],
)
def test_pdf_annotation_layer_requires_a_canvas_pdf_and_a_boolean(overrides):
    spec = _canvas_spec(**{"pdf_annotation_layer": True, **overrides})
    with pytest.raises(exportreq.ExportRequestError) as error:
        exportreq.normalize(spec)
    assert error.value.code == "bad_request"


def test_pdf_annotation_layer_default_on_and_off_only_when_explicit_without_changing_the_visual_plan():
    plain = exportreq.normalize(_canvas_spec(pdf_annotation_layer=False))
    layered = exportreq.normalize(_canvas_spec())
    assert "pdf_annotation_layer" not in plain.to_payload()
    assert layered.to_payload()["pdf_annotation_layer"] is True
    assert (
        exportreq.render_plan_ref(plain, [])["plan_identity"]
        == exportreq.render_plan_ref(layered, [])["plan_identity"]
    )


@pytest.mark.parametrize(
    "overrides",
    [
        {"formats": ["svg"]},
        {"scope": "original", "original": {"figure_id": "Fig1.pdf"}},
        {"pdf_text_attachment": 1},
    ],
)
def test_pdf_text_attachment_requires_a_canvas_pdf_and_a_boolean(overrides):
    spec = _canvas_spec(**{"pdf_text_attachment": True, **overrides})
    with pytest.raises(exportreq.ExportRequestError) as error:
        exportreq.normalize(spec)
    assert error.value.code == "bad_request"


def test_pdf_text_attachment_default_on_and_off_only_when_explicit_without_changing_the_visual_plan():
    plain = exportreq.normalize(_canvas_spec(pdf_text_attachment=False))
    with_attachment = exportreq.normalize(_canvas_spec())
    assert "pdf_text_attachment" not in plain.to_payload()
    assert with_attachment.to_payload()["pdf_text_attachment"] is True
    assert (
        exportreq.render_plan_ref(plain, [])["plan_identity"]
        == exportreq.render_plan_ref(with_attachment, [])["plan_identity"]
    )


def test_ppi_is_none_when_no_raster_format():
    """**「这次 PPI 没有意义」与「PPI 是 600」是两个不同的答案。**

    压成一个默认数字的话，界面就会去显示一个不影响任何东西的设置，
    而用户会以为改它有用（T-49 同一个形状）。
    """
    req = exportreq.normalize(_canvas_spec(formats=["pdf"]))
    assert req.ppi is None
    assert req.has_raster is False
    assert exportreq.normalize(_canvas_spec(formats=["png"])).ppi == 600


def test_format_order_is_stable_not_click_order():
    """结果里的 outputs[] 要与界面上的清单逐项对上，而点勾选框的先后不是身份。"""
    assert exportreq.normalize(_canvas_spec(formats=["png", "pdf"])).formats == ("pdf", "png")
    assert exportreq.normalize(_canvas_spec(formats=["pdf", "pdf"])).formats == ("pdf",)
    # 新格式**追加**在老的两个后面：老客户端只勾 pdf+png 时的顺序一个字节不变
    assert exportreq.normalize(_canvas_spec(formats=["tiff", "eps", "png", "pdf"])).formats == (
        "pdf",
        "png",
        "eps",
        "tiff",
    )


def test_tiff_is_raster_and_eps_is_vector_for_the_ppi_rule():
    """「PPI 只在有位图格式时是数字」这句话对新格式同样成立（ADR 0046）。

    `tiff` 单独一个就该让 ppi 变成数字；`eps` 单独一个必须让它是 `None`——
    把 EPS 误归进位图，界面就会为一份矢量文件摆出一个不起作用的分辨率选择。
    """
    assert exportreq.normalize(_canvas_spec(formats=["tiff"])).ppi == 600
    assert exportreq.normalize(_canvas_spec(formats=["eps"])).ppi is None
    assert exportreq.normalize(_canvas_spec(formats=["pdf", "eps"])).ppi is None
    assert exportreq.normalize(_canvas_spec(formats=["eps", "tiff"], ppi=300)).ppi == 300
    req = exportreq.normalize(_canvas_spec(formats=["eps", "tiff"]))
    assert req.has_raster and req.has_vector
    assert exportreq.FORMAT_TIFF in exportreq.RASTER_FORMATS
    assert exportreq.FORMAT_EPS in exportreq.VECTOR_FORMATS
    # 两条入口认同一个格式集合，但各自保持已经发布的输出顺序。
    assert set(exportreq.ENGINE_FORMATS) == set(exportreq.FORMATS)
    assert set(exportreq.FORMATS) == exportreq.RASTER_FORMATS | exportreq.VECTOR_FORMATS


def test_svg_is_appended_without_reordering_existing_formats_or_engine_outputs():
    assert exportreq.FORMATS == ("pdf", "png", "eps", "tiff", "svg")
    spec = _canvas_spec(formats=["svg", "tiff", "eps", "png", "pdf", "svg"])
    assert exportreq.normalize(spec).formats == ("pdf", "png", "eps", "tiff", "svg")
    assert exportreq.ENGINE_FORMATS == ("pdf", "png", "svg", "eps", "tiff")
    assert exportreq.normalize(spec, allowed_formats=exportreq.ENGINE_FORMATS).formats == (
        "pdf",
        "png",
        "svg",
        "eps",
        "tiff",
    )


@pytest.mark.parametrize("scope", ["canvas", "original"])
def test_svg_request_is_vector_and_round_trips_with_no_ppi(scope):
    spec = _canvas_spec(formats=["svg"], filename="Fig 1.SVG", ppi="unused")
    if scope == "original":
        spec.update(scope=scope, original={"figure_id": "Fig 1.pdf"})
        spec.pop("canvas")
    req = exportreq.normalize(spec)
    assert req.formats == ("svg",)
    assert req.has_vector and not req.has_raster
    assert req.ppi is None
    assert req.filename == "Fig 1"
    assert exportreq.output_name(req.filename, "svg") == "Fig 1.svg"
    assert req.to_payload()["ppi"] is None
    assert req.to_payload()["formats"] == ["svg"]
    assert exportreq.normalize(_canvas_spec(formats=["svg", "png"], ppi=300)).ppi == 300


def test_tif_alias_typed_by_the_user_is_stripped_too():
    """我们只产出 `.tiff`，但用户顺手打的 `.tif` / `.eps` 也得吃掉。"""
    assert (
        exportreq.normalize(_canvas_spec(filename="Fig 1.tif", formats=["tiff"])).filename
        == "Fig 1"
    )
    assert (
        exportreq.normalize(_canvas_spec(filename="Fig 1.eps", formats=["pdf"])).filename == "Fig 1"
    )
    assert exportreq.output_name("Fig 1", "tiff") == "Fig 1.tiff"


@pytest.mark.parametrize(
    "spec, code",
    [
        ({"formats": []}, "no_format"),
        ({"formats": ["docx"]}, "unsupported_format"),
        ({"ppi": "x"}, "bad_ppi"),
        ({"ppi": 5}, "ppi_out_of_range"),
        ({"ppi": 99999}, "ppi_out_of_range"),
        ({"filename": "Fig?1"}, "bad_filename"),
        ({"filename": ""}, "bad_filename"),
        ({"scope": "half"}, "bad_scope"),
        ({"overwrite": "maybe"}, "bad_overwrite"),
        ({"background": "plaid"}, "bad_background"),
    ],
)
def test_bad_requests_fail_before_touching_the_disk(spec, code):
    with pytest.raises(exportreq.ExportRequestError) as exc:
        exportreq.normalize(_canvas_spec(**spec))
    assert exc.value.code == code


def test_extension_typed_by_the_user_is_stripped_once():
    assert exportreq.normalize(_canvas_spec(filename="Fig 1.pdf")).filename == "Fig 1"
    # 一次只剥一层：剥到底的话 `data.tar.gz.png` 会变成 `data.tar`
    assert exportreq.normalize(_canvas_spec(filename="v1.2")).filename == "v1.2"


def test_original_scope_has_no_layout_fields_at_all():
    """`scope=original` 里**根本没有** x/y/w/h 与页面尺寸。

    不是"记得别用"——那几个键不在 `OriginalSource` 上。想让画布缩放漏进
    原图导出，得先改这个结构，而改结构会当场撞上这条用例。
    """
    req = exportreq.normalize(
        {
            "scope": "original",
            "filename": "Fig 1",
            "formats": ["pdf"],
            "original": {
                "figure_id": "Fig1.pdf",
                "w_mm": 80,
                "h_mm": 60,
                "ignored": ["scale", "crop"],
                # 混进来的布局字段被规范化层原样丢掉
                "x_mm": 10,
                "w": 40,
                "page_w_mm": 180,
            },
        }
    )
    assert req.canvas is None
    assert req.original is not None
    assert not hasattr(req.original, "x_mm")
    assert not hasattr(req.original, "page_w_mm")
    assert req.original.ignored == ("scale", "crop")


def test_legacy_payload_still_normalizes():
    """老标签页（`stem` + `items[]` + `texts[]`）抬成同一个作业。"""
    req = exportreq.normalize(
        {
            "page_w_mm": 100,
            "page_h_mm": 50,
            "dpi": 300,
            "formats": ["pdf"],
            "stem": "老 布局/名",
            "items": [{"id": "a.pdf", "x_mm": 0, "y_mm": 0, "w_mm": 10, "h_mm": 10}],
            "texts": [{"text": "hi", "x_mm": 0, "y_mm": 0, "w_mm": 10, "h_mm": 5, "size_pt": 9}],
        }
    )
    assert req.legacy_naming is True
    assert req.filename == "老_布局_名"  # 旧路径清洗，不当场报错
    assert req.scope == "canvas"
    assert [o["type"] for o in req.canvas.objects] == ["panel", "text"]
    # 旧路径带时间戳，天生撞不了车，所以默认是 replace 而不是 ask
    assert req.overwrite == "replace"


def test_new_payload_defaults_to_asking_before_overwriting():
    """**静默覆盖用户上一次的成果是不可逆的**，所以默认先问一句。"""
    assert exportreq.normalize(_canvas_spec()).overwrite == "ask"


def test_legacy_overwrite_boolean_is_still_understood():
    """`scripts/smoke_app.py` 至今发的是 `overwrite: true`。"""
    assert exportreq.normalize(_canvas_spec(overwrite=True)).overwrite == "replace"


def test_dedupe_numbering():
    taken = {"Fig 1.pdf", "Fig 1 (2).pdf"}
    assert exportreq.dedupe_name("Fig 1", "pdf", lambda n: n in taken) == "Fig 1 (3).pdf"
    assert exportreq.dedupe_name("Fig 1", "png", lambda n: n in taken) == "Fig 1.png"


@pytest.mark.parametrize("scope", ["original", "canvas"])
def test_saved_figure_reference_is_a_closed_request_field(scope):
    reference = {
        "version": 1,
        "sourceId": "runtime:plot.py#F",
        "patchHash": "sha256:" + "1" * 64,
        "receiptId": "sha256:" + "2" * 64,
        "snapshotId": "3" * 64,
    }
    spec = {"scope": scope, "filename": "saved", "formats": ["svg"]}
    if scope == "original":
        source = {"figure_id": reference["sourceId"], "figure_snapshot": reference}
        spec["original"] = source
    else:
        source = {"type": "panel", "id": reference["sourceId"], "figure_snapshot": reference}
        spec["canvas"] = {"page_w_mm": 100, "page_h_mm": 50, "objects": [source]}
    req = exportreq.normalize(spec)
    assert (
        req.original.figure_snapshot
        if scope == "original"
        else req.canvas.objects[0]["figure_snapshot"]
    ) == reference
    source["figure_snapshot"] = {**reference, "argv": ["private"]}
    with pytest.raises(exportreq.ExportRequestError, match="Invalid Figure snapshot"):
        exportreq.normalize(spec)


def test_svg_outline_text_is_strict_needs_svg_and_absent_is_byte_identical():
    """「文字转为轮廓」（ADR 0144 修订 2026-12-21）：只认严格的 True，只在格式里有 SVG 时生效；
    没选时请求回显与计划身份与从前逐字节相同，选了就是另一份计划。"""
    svg = _canvas_spec(formats=["svg"])
    plain = exportreq.normalize(svg)
    outlined = exportreq.normalize({**svg, "svg_outline_text": True})
    assert plain.svg_outline_text is False and "svg_outline_text" not in plain.to_payload()
    assert outlined.svg_outline_text is True
    assert outlined.to_payload()["svg_outline_text"] is True
    assert exportreq.normalize({**svg, "svg_outline_text": "yes"}).svg_outline_text is False
    assert exportreq.normalize({**svg, "svg_outline_text": 1}).svg_outline_text is False
    # 不导 SVG：这个选项没有对象，按没选处理
    no_svg = exportreq.normalize(_canvas_spec(svg_outline_text=True))
    assert no_svg.svg_outline_text is False and "svg_outline_text" not in no_svg.to_payload()

    def ident(req):
        return exportreq.render_plan_ref(req, [])["plan_identity"]

    assert ident(plain) == ident(exportreq.normalize({**svg, "svg_outline_text": False}))
    assert ident(plain) != ident(outlined)
