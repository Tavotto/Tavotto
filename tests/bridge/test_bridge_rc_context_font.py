"""#2396 的 native 入口：rc_context 里设的字体族，native 导出（用户自己的解释器）与用户原生 savefig 一致。

safe worker 与单元层见 `tests/test_rc_context_font_family.py`。判据的主语同那边：导出 PDF 里嵌入的字体名。
"""

from __future__ import annotations

from pathlib import Path

import pymupdf
import pytest

from support.bridgekit import write


def _pdf_fonts(path: Path) -> set[str]:
    with pymupdf.open(path) as doc:
        return {f[3].split("+")[-1] for page in doc for f in page.get_fonts()}


NATIVE_SCRIPT = """\
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt

with plt.rc_context({"font.family": "serif", "font.serif": ["STIXGeneral"]}):
    fig, ax = plt.subplots(figsize=(3.0, 2.0))
    ax.plot([0, 1, 2, 3], [1, 3, 2, 4], label="line")
    ax.set_xlabel("Time (s)")
    ax.set_title("Title ABC")
    ax.legend()
    fig.savefig("Fig1.pdf")
plt.show()
"""


@pytest.mark.usefixtures("clean_env")
def test_native_bridge_export_uses_the_script_font(tmp_path, bridge_session):
    proj = tmp_path / "proj"
    write(proj / "paper.py", NATIVE_SCRIPT)
    with bridge_session(proj / "paper.py", cwd=str(proj)) as sess:
        sess.wait_event("barrier")
        build = sess.ensure_built()
        (stem,) = build["stems"]
        out = tmp_path / "native.pdf"
        sess.export(stem, [], str(out))
        fonts = _pdf_fonts(out)
        sess.resume()
        sess.wait_event("barrier")  # 脚本跑完那次
        sess.resume()
        sess.wait_event("exit")
    assert any(f.startswith("STIXGeneral") for f in fonts), fonts
    assert not any("DejaVuSerif" in f for f in fonts), f"退成了默认衬线：{fonts}"
    # 用户自己的原生 savefig 是透传的，磁盘上那份就是终端语义
    assert fonts == _pdf_fonts(proj / "Fig1.pdf")


NATIVE_TIGHT = """\
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt

with plt.rc_context({"font.family": "serif", "font.serif": ["STIXGeneral"]}):
    fig, ax = plt.subplots(figsize=(3.0, 2.0))
    ax.plot([0, 1, 2, 3], [1, 3, 2, 4])
    ax.set_title("A long title that sticks out beyond the axes on both sides ABCDEFG")
    fig.savefig("Fig1.pdf", bbox_inches="tight", pad_inches=0.02)
plt.show()
"""


@pytest.mark.usefixtures("clean_env")
def test_native_tight_frame_is_measured_with_the_script_font(tmp_path, bridge_session):
    """图幅（ADR 0098）要真渲染一遍来量 tight 框：钉要早于它。描述符 `size_mm` == 用户原生存出的那份 PDF 的页面。"""
    proj = tmp_path / "proj"
    write(proj / "paper.py", NATIVE_TIGHT)
    with bridge_session(proj / "paper.py", cwd=str(proj)) as sess:
        sess.wait_event("barrier")
        build = sess.ensure_built()
        (desc,) = build["descriptors"]
        with pymupdf.open(proj / "Fig1.pdf") as doc:
            r = doc[0].rect
            page = [round(r.width / 72 * 25.4, 2), round(r.height / 72 * 25.4, 2)]
        sess.resume()
        sess.wait_event("barrier")
        sess.resume()
        sess.wait_event("exit")
    assert desc["size_mm"] == pytest.approx(page, abs=0.05)
