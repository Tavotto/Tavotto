"""图表预览 SVG 保留 `<text>`：浏览器要拿得到与画布、导出同一套 matplotlib 自带字体。"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from tavotto import app as appmod

pytest.importorskip("matplotlib")

ROOT = Path(__file__).resolve().parents[1]


#: 只有较新的 matplotlib 才带的字体：旧版里缺席时接口回 404，预览用替代字体
NEWER_ONLY = {"cmti10.ttf"}


def _frontend_table() -> list[tuple[str, str, str, bool]]:
    text = (ROOT / "web/src/lib/sourceFontCache.ts").read_text(encoding="utf-8")
    block = text.split("export const FIGURE_FONTS", 1)[1].split("\n]\n", 1)[0]
    rows = re.findall(r"\['([^']+)', '([^']+)', '(400|700)', (true|false)\]", block)
    return [(f"{f}.ttf", family, w, italic == "true") for f, family, w, italic in rows]


def _bundled_dir() -> Path:
    import matplotlib

    return Path(matplotlib.get_data_path()) / "fonts" / "ttf"


def test_frontend_table_matches_the_backend_set_and_the_font_files():
    from matplotlib import font_manager
    from matplotlib.ft2font import FT2Font

    table = _frontend_table()
    assert {row[0] for row in table} == appmod.FIGURE_FONT_FILES
    missing = {row[0] for row in table if not (_bundled_dir() / row[0]).is_file()}
    assert missing <= NEWER_ONLY
    for name, family, weight, italic in table:
        if name in missing:
            continue
        entry = font_manager.ttfFontProperty(FT2Font(str(_bundled_dir() / name)))
        assert (entry.name, str(entry.weight), entry.style != "normal") == (family, weight, italic)


@pytest.mark.parametrize("family", ["Arial", "serif", "monospace", "sans-serif"])
def test_every_bundled_family_a_preview_names_is_registered(family):
    """预览 SVG 里点到的自带字体都在表里：漏一个，浏览器就落到别的字体上。"""
    import io

    import matplotlib
    from matplotlib import font_manager
    from matplotlib.figure import Figure

    bundled = {
        f.name for f in font_manager.fontManager.ttflist if Path(f.fname).parent == _bundled_dir()
    } - {"Last Resort High-Efficiency"}
    registered = {row[1] for row in _frontend_table()}
    named: set[str] = set()
    for fontset in ("dejavusans", "dejavuserif", "cm", "stix", "stixsans"):
        with matplotlib.rc_context({"svg.fonttype": "none", "mathtext.fontset": fontset}):
            fig = Figure()
            fig.text(0.1, 0.8, "H₂O α θ − × 90° s⁻¹", family=[family, "DejaVu Sans"])
            fig.text(
                0.1, 0.4, r"$x^2 \alpha \sum \mathbf{v} \mathtt{t} \mathsf{s} \left(\int\right)$"
            )
            out = io.BytesIO()
            fig.savefig(out, format="svg")
        for chain in re.findall(r"font(?:-family)?: *([^;\"]*'[^;\"]*)", out.getvalue().decode()):
            named.update(n for n in re.findall(r"'([^']+)'", chain) if n in bundled)
    assert named and named <= registered, named - registered


def test_bundled_font_bytes_are_served_by_name_only():
    client = appmod.app.test_client()
    res = client.get("/api/source-fonts/matplotlib/DejaVuSans.ttf")
    assert res.status_code == 200 and res.mimetype == "font/ttf"
    assert res.data[:4] == b"\x00\x01\x00\x00"
    for other in ("LICENSE_DEJAVU", "LastResortHE-Regular.ttf", "..%2FDejaVuSans.ttf"):
        assert client.get(f"/api/source-fonts/matplotlib/{other}").status_code == 404


def test_listed_font_absent_from_disk_is_a_plain_404(monkeypatch, tmp_path):
    monkeypatch.setattr(appmod, "_matplotlib_font_dirs", lambda: [tmp_path])
    res = appmod.app.test_client().get("/api/source-fonts/matplotlib/cmti10.ttf")
    assert res.status_code == 404 and res.get_json() == {"ok": False, "error": "unknown_font"}
