"""中文 + mathtext 的图导出 PDF 后不含 Type 3 字体（体验报告 v3.1 E1）。

后端这一环本来就是对的：导出 PDF 时 `figsession.export_font_context` 把 `pdf.fonttype` 钉成 42，
不论脚本自己设的是 3 还是默认值，也不论面板是 runtime 图还是带 `figure.frame = "savefig"` 的磁盘 PDF 原件。
报告里的 Type 3 来自前端：位图先被换成同脚本的矢量主文件、换来的 PDF 恰是脚本默认存出的 Type 3，
却被「这张图的位图那一遍试过了」挡掉了 PDF 原件那一遍（`ExportDialog.test.tsx` 的 E1 用例）。
这里钉住后端这一半：重画之后交出去的 PDF 里没有 Type 3，中文与公式的字都在文字层里。
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pymupdf
import pytest

from tavotto import app as m
from tavotto.engine import exportjob, figcapture, pool, project_watch
from tavotto.rendercore import fonts

BODY = """    fig, ax = plt.subplots(figsize=(3, 2))
    ax.plot([0, 1, 2], [0, 1, 0], color="black")
    ax.set_xlabel("时间 (h)  $\\\\alpha$")
    ax.set_ylabel("浓度 $C_{0}/\\\\mu M$")
    ax.set_title("动力学 $\\\\alpha\\\\ \\\\mu$ $y=e^{-kt}$")
    fig.tight_layout()
    fig.savefig("F.pdf")
"""
# Windows Lab 把校验过的批准字体放在工作树外。和渲染进程遵守同一份排他目录设置。
NOTO = fonts.fonts_dir().resolve() / "noto" / "NotoSansSC-Regular.otf"

VARIANTS = {
    # 脚本不设字体策略：matplotlib 默认 pdf.fonttype = 3
    "default": "import matplotlib.pyplot as plt\n\ndef main():\n" + BODY,
    "type3": (
        "import matplotlib.pyplot as plt\n"
        "plt.rcParams.update({'pdf.fonttype': 3})\n\ndef main():\n" + BODY
    ),
    # 随包 CFF 字体（.otf）+ STIX 公式字体
    "noto_stix": (
        "import matplotlib.pyplot as plt\nfrom matplotlib import font_manager as fm\n"
        f"fm.fontManager.addfont({str(NOTO)!r})\n"
        "plt.rcParams.update({'font.family': 'Noto Sans SC', 'mathtext.fontset': 'stix'})\n\n"
        "def main():\n" + BODY
    ),
}
FRAME = [{"gid": "figure", "prop": "frame", "value": "savefig"}]


def pdf_font_types(path: Path) -> set[str]:
    with pymupdf.open(path) as doc:
        return {font[2] for page in doc for font in page.get_fonts()}


@pytest.fixture
def project(tmp_path, monkeypatch):
    m.reset_projects()
    m.app.config["TESTING"] = True
    monkeypatch.setenv("TAVOTTO_WORKER_PYTHON", sys.executable)
    monkeypatch.setenv("TAVOTTO_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("MPLCONFIGDIR", str(tmp_path / "mpl"))
    monkeypatch.setattr(m, "EXPORT_DIR", tmp_path / "exports")
    root = tmp_path / "project"
    root.mkdir()
    (root / "tavotto_registry.json").write_text(
        json.dumps(
            {
                "version": 1,
                "scripts": {
                    "plot.py": {"entry": "main", "cost": "light", "notes": "", "stems": ["F"]}
                },
            }
        ),
        encoding="utf-8",
    )
    yield root
    pool.shutdown_all(figures_dir=str(root), wait=True)
    m.reset_projects()
    project_watch.stop()
    exportjob.reset_for_tests()
    from tavotto.rendercore import renderhost

    renderhost.shutdown_shared()


@pytest.mark.parametrize("variant", sorted(VARIANTS))
@pytest.mark.parametrize("scope", ["original", "canvas"])
@pytest.mark.parametrize("disk", [False, True], ids=["runtime", "disk-redraw"])
def test_exported_pdf_of_a_cjk_mathtext_figure_has_no_type3(project, variant, scope, disk):
    root = project
    (root / "plot.py").write_text(VARIANTS[variant], encoding="utf-8")
    m.open_project(str(root))
    exportjob.reset_for_tests()
    client = m.app.test_client()
    if disk:
        subprocess.run(
            [sys.executable, "-c", "import plot; plot.main()"],
            cwd=root,
            check=True,
            env={**os.environ, "MPLBACKEND": "Agg"},
        )
        source, overrides = "F.pdf", FRAME
        # 磁盘上那份原件本身就是 Type 3（正是要被重画的那一份）
        assert "Type3" in pdf_font_types(root / "F.pdf")
        m.open_project(str(root))
    else:
        r = client.post("/api/registry/probe", json={"script": "plot.py"})
        assert r.status_code == 200, r.get_json()
        source, overrides = figcapture.runtime_asset_id("plot.py", "F"), []
    spec = {
        "scope": scope,
        "filename": "result",
        "formats": ["pdf"],
        "ppi": 100,
        "background": "white",
        "overwrite": "replace",
    }
    if scope == "original":
        spec["original"] = {"figure_id": source, "overrides": overrides, "source_kind": "vector"}
    else:
        spec["canvas"] = {
            "page_w_mm": 120,
            "page_h_mm": 90,
            "objects": [
                {
                    "type": "panel",
                    "id": source,
                    "x_mm": 5,
                    "y_mm": 5,
                    "w_mm": 76.2,
                    "h_mm": 50.8,
                    "overrides": overrides,
                }
            ],
        }
    body = client.post("/api/export", json=spec).get_json()
    assert body["status"] == "done", body
    pdf = Path(body["export_dir"]) / body["outputs"][0]["name"]
    types = pdf_font_types(pdf)
    assert types, "导出的 PDF 里一个字体都没有"
    assert "Type3" not in types, types
    # 文字层完整：公式里的 α、μ（Type 3 路径上 U+00FF 之外的字会掉出文字层）与中文都取得到
    with pymupdf.open(pdf) as doc:
        text = doc[0].get_text()
    assert "α" in text and ("μ" in text or "µ" in text) and "动力学" in text, text


@pytest.mark.parametrize("scope", ["original", "canvas"])
def test_a_script_that_opts_out_of_embedding_still_exports_embedded_fonts(project, scope):
    """`pdf.use14corefonts`：不接管时导出的是不嵌入的 Helvetica，α 与负号写成「?」。"""
    (project / "plot.py").write_text(
        "import matplotlib.pyplot as plt\n"
        "plt.rcParams.update({'pdf.use14corefonts': True, 'ps.useafm': True})\n\ndef main():\n"
        "    fig, ax = plt.subplots(figsize=(3, 2))\n    ax.plot([-1, 0, 1])\n"
        "    ax.set_title('α Conversion')\n    fig.savefig('F.pdf')\n",
        encoding="utf-8",
    )
    m.open_project(str(project))
    exportjob.reset_for_tests()
    client = m.app.test_client()
    r = client.post("/api/registry/probe", json={"script": "plot.py"})
    assert r.status_code == 200, r.get_json()
    figure = figcapture.runtime_asset_id("plot.py", "F")
    spec = {
        "scope": scope,
        "filename": "result",
        "formats": ["pdf"],
        "ppi": 100,
        "background": "white",
        "overwrite": "replace",
    }
    if scope == "original":
        spec["original"] = {"figure_id": figure, "overrides": [], "source_kind": "vector"}
    else:
        box = {"x_mm": 5, "y_mm": 5, "w_mm": 76.2, "h_mm": 50.8}
        spec["canvas"] = {
            "page_w_mm": 120,
            "page_h_mm": 90,
            "objects": [{"type": "panel", "id": figure, "overrides": [], **box}],
        }
    body = client.post("/api/export", json=spec).get_json()
    assert body["status"] == "done", body
    with pymupdf.open(Path(body["export_dir"]) / body["outputs"][0]["name"]) as doc:
        text = doc[0].get_text()
        embedded = [bool(doc.extract_font(f[0])[3]) for f in doc[0].get_fonts()]
    assert embedded and all(embedded)
    assert "α Conversion" in text and "?" not in text, text


def test_an_unembedded_original_on_disk_exports_embedded_after_the_redraw(project):
    """磁盘上的原件是 `pdf.use14corefonts` 存的：照抄是「?」，按字体事实重画后与画布一致。"""
    from tavotto.engine import artifactinspect

    (project / "plot.py").write_text(
        "import matplotlib.pyplot as plt\n"
        "plt.rcParams.update({'pdf.use14corefonts': True})\n\ndef main():\n"
        "    fig, ax = plt.subplots(figsize=(3, 2))\n    ax.plot([-1, 0, 1])\n"
        "    ax.set_title('α Conversion')\n    fig.savefig('F.pdf')\n",
        encoding="utf-8",
    )
    subprocess.run(
        [sys.executable, "-c", "import plot; plot.main()"],
        cwd=project,
        check=True,
        env={**os.environ, "MPLBACKEND": "Agg"},
    )
    assert artifactinspect.original_font_facts(project / "F.pdf")["not_embedded"] is True
    m.open_project(str(project))
    client = m.app.test_client()
    assert client.post("/api/registry/probe", json={"script": "plot.py"}).status_code == 200
    seen = {}
    for name, overrides in (("copied", []), ("redrawn", FRAME)):
        exportjob.reset_for_tests()
        spec = {
            "scope": "original",
            "filename": name,
            "formats": ["pdf"],
            "ppi": 100,
            "background": "white",
            "overwrite": "replace",
            "original": {"figure_id": "F.pdf", "overrides": overrides, "source_kind": "vector"},
        }
        body = client.post("/api/export", json=spec).get_json()
        assert body["status"] == "done", body
        out = Path(body["export_dir"]) / body["outputs"][0]["name"]
        with pymupdf.open(out) as doc:
            seen[name] = doc[0].get_text()
            embedded = [bool(doc.extract_font(f[0])[3]) for f in doc[0].get_fonts()]
        assert embedded and all(embedded) is (name == "redrawn"), (name, embedded)
    assert "α Conversion" not in seen["copied"]  # 尺子有效：照抄的那份确实坏了
    assert "α Conversion" in seen["redrawn"] and "?" not in seen["redrawn"], seen
