"""PDF 原件「用脚本重画」的缺字闸所依赖的事实（体验报告 v3.1 2A）。

原件在作者机器上用中文字体存成 Type 3（字形全对，缩略图正常）；换到引擎环境缺中文字体时，同一个脚本按
`figure.frame = "savefig"` 重画，manifest 会报 `glyphs_missing`——前端据此保留原件、不提交重画
（`prepareScriptedPdfOriginalsForRedraw`）。环境里有中文回退字体时重画则不报缺字。
"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest

from tavotto.engine import artifactinspect, pool
from tavotto.rendercore import fonts

try:
    WORKER_PY = pool.find_worker_python()
except pool.WorkerError:
    WORKER_PY = None

pytestmark = pytest.mark.skipif(WORKER_PY is None, reason="找不到装有 matplotlib 的解释器")

# Windows Lab 把校验过的批准字体放在工作树外。和渲染进程遵守同一份排他目录设置。
NOTO = fonts.fonts_dir().resolve() / "noto" / "NotoSansSC-Regular.otf"
SCRIPT = f"""\
import os
import matplotlib.pyplot as plt
from matplotlib import font_manager as fm

def main():
    if os.environ.get("TV_ORIGINAL_AUTHOR"):
        fm.fontManager.addfont({str(NOTO)!r})
        plt.rcParams.update({{"font.family": "Noto Sans SC"}})
    fig, ax = plt.subplots(figsize=(3, 2))
    ax.plot([0, 1], [0, 1])
    ax.set_xlabel("时间 (h)")
    ax.set_ylabel("浓度")
    fig.savefig("Gate.pdf")
"""


@pytest.fixture
def library(tmp_path):
    (tmp_path / "gate.py").write_text(SCRIPT, encoding="utf-8")
    # 作者机器上存出来的原件：默认 pdf.fonttype = 3，中文字体齐全
    subprocess.run(
        [sys.executable, "-c", "import gate; gate.main()"],
        cwd=tmp_path,
        check=True,
        env={**os.environ, "MPLBACKEND": "Agg", "TV_ORIGINAL_AUTHOR": "1"},
    )
    return tmp_path


def _redraw_manifest(figs: Path) -> dict:
    w = pool.one_shot("gate.py", str(figs), "main")
    try:
        w.ensure_built()
        return w.override("Gate", [{"gid": "figure", "prop": "frame", "value": "savefig"}])[
            "manifest"
        ]
    finally:
        pool.discard(w)


def test_the_original_is_type3_without_missing_glyphs(library):
    facts = artifactinspect.original_font_facts(library / "Gate.pdf")
    assert facts == {
        "readable": True,
        "type3": True,
        "missing_glyphs": False,
        "not_embedded": False,
    }


def test_redraw_without_any_cjk_face_reports_missing_glyphs(library, monkeypatch):
    monkeypatch.setenv("TAVOTTO_CJK_FALLBACK", "0")
    gone = [g for e in _redraw_manifest(library)["elements"] for g in e.get("glyphs_missing", [])]
    assert set(gone) >= {"时", "间", "浓", "度"}, gone


def test_redraw_with_the_cjk_fallback_chain_reports_none(library, monkeypatch):
    monkeypatch.delenv("TAVOTTO_CJK_FALLBACK", raising=False)
    elements = _redraw_manifest(library)["elements"]
    assert not [e for e in elements if e.get("glyphs_missing")]
