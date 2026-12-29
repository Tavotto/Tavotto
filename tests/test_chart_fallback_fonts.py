"""图表的中文回退字体（``fallback_fontfamilies``）：名字归一、导出挑脸、前端预览的同一批脸。"""

import ctypes
import json
import re
from pathlib import Path

import pytest

from tavotto.rendercore.svgfonts import cjk_substitute

_ROOT = Path(__file__).resolve().parents[1]


def fonts_in(path) -> set[str]:
    import pypdfium2 as pdfium
    import pypdfium2.raw as raw

    document = pdfium.PdfDocument(str(path))
    names = set()
    for obj in document[0].get_objects(filter=[raw.FPDF_PAGEOBJ_TEXT], max_depth=5):
        buffer = ctypes.create_string_buffer(256)
        raw.FPDFFont_GetBaseFontName(raw.FPDFTextObj_GetFont(obj.raw), buffer, len(buffer))
        names.add(buffer.value.decode().split("+")[-1])
    document.close()
    return names


@pytest.mark.parametrize(
    ("name", "face"),
    [
        ("SimSun", "Noto Serif SC"),
        ("ABCDEF+NSimSun,Bold", "Noto Serif SC"),
        ("宋体", "Noto Serif SC"),
        ("Microsoft YaHei", "Noto Sans SC"),
        ("GHIJKL+NotoSerifSC-Regular", "Noto Serif SC"),
        ("SimHei-Bold", "Noto Sans SC"),
        ("KaiTi", None),
        ("Arial", None),
    ],
)
def test_font_names_are_normalised_before_they_are_mapped(name, face):
    assert cjk_substitute(name) == face


@pytest.mark.parametrize(
    ("chain", "weight", "face"),
    [
        ("'Arial', 'Noto Serif SC', 'DejaVu Sans'", "normal", "NotoSerifSC-Regular"),
        ("'Arial', 'Noto Serif SC', 'DejaVu Sans'", "bold", "NotoSerifSC-Bold"),
        # 没有点名回退族的旧链：尾巴里的中文字体不算，照旧随正文族
        ("'Arial', 'DejaVu Sans', 'Noto Serif SC'", "normal", "NotoSansSC-Regular"),
        ("'SimHei', 'Noto Serif SC', 'DejaVu Sans'", "normal", "NotoSansSC-Regular"),
        ("'Arial', 'Noto Serif SC'", "normal", "NotoSansSC-Regular"),
    ],
)
def test_the_exporter_follows_only_an_explicit_fallback(chain, weight, face, tmp_path):
    from tavotto.rendercore import facade
    from tavotto.rendercore.pdfwriter import write_pdf
    from tavotto.rendercore.svgir import svg_to_ir

    svg = (
        '<svg xmlns="http://www.w3.org/2000/svg" width="100pt" height="40pt" viewBox="0 0 100 40">'
        f'<text x="5" y="20" style="font-size: 12px; font-weight: {weight}; font-family: {chain}">'
        "A中文</text></svg>"
    ).encode()
    provider, files = facade.provider(), {}
    page, _ = svg_to_ir(svg, 100, 40, provider, files=files)
    write_pdf(page, tmp_path / "one.pdf", provider, files=files)
    assert {f for f in fonts_in(tmp_path / "one.pdf") if "SC" in f} == {face}


def test_the_preview_asks_for_the_approved_faces():
    listed = json.loads(
        (_ROOT / "src/tavotto/rendercore/fonts_allowlist.json").read_text(encoding="utf-8")
    )["faces"]
    approved = {
        ("Noto Serif SC" if f["family"] == "cjk-serif" else "Noto Sans SC", bool(f["bold"])): f[
            "sha256"
        ]
        for f in listed.values()
        if f["family"] in ("cjk", "cjk-serif")
    }
    source = (_ROOT / "web/src/lib/chartFallbackFonts.ts").read_text(encoding="utf-8")
    asked = {
        (family, weight == "700"): sha
        for family, weight, sha in re.findall(r"\['([^']+)', '(\d+)', '([0-9a-f]{64})'\]", source)
    }
    assert asked == approved
