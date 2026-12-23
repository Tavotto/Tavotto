"""#2396：在 `plt.rc_context({"font.serif": [...]})` 里建图并 savefig，预览 / 导出 / 重放要与终端直接运行一致。

问题：Text 的 FontProperties 存的是通用族名（`serif`），matplotlib 到画的时候才按**当时**的
`rcParams["font.serif"]` 展开；Tavotto 在脚本跑完、rc_context 退出之后才渲染，于是退成默认的 DejaVu Serif。
修法：savefig 被拦的那一刻记下 `font.<通用族>`（`figcapture.snapshot_font_rc`），instrument 之前把与之后
rcParams 不一致的通用族钉成当时解析到的具体字体（`figcapture.pin_generic_font_families`）。

判据的主语：

* 画出来的字体——看导出 PDF 里嵌入的字体名（`pymupdf` 读回），不是 manifest 自报的族名；
* 「== 终端」——同一份脚本在子进程里直接跑（savefig 时还在 rc_context 里）的 PDF 字体集合 / PNG 字节；
* 「没用 rc_context 的脚本一个字节不变」——同一张图钉前钉后的 SVG / PNG 字节。

字体用 matplotlib 自带的 STIXGeneral（任何环境都在）当「脚本指定的非默认衬线」；中文那条要本机装了
中日韩字体（`overrides.cjk_fallback_tail()`），否则 skip（skip 不是绿）。
"""

from __future__ import annotations

import json
import os
import subprocess
import textwrap
from pathlib import Path

import pymupdf
import pytest

from support.pipedrain import StderrDrain
from tavotto.engine import pool

WORKER_PY = pool.find_worker_python()

pytestmark = pytest.mark.skipif(
    WORKER_PY is None, reason="找不到装有 matplotlib 的解释器（TAVOTTO_WORKER_PYTHON）"
)

ROOT = Path(__file__).resolve().parent.parent
ENGINE_DIR = ROOT / "src" / "tavotto" / "engine"

_PRELUDE = """\
import io, json, sys
sys.path.insert(0, sys.argv[1])
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import figcapture

RC = {"font.family": "serif", "font.serif": ["STIXGeneral"]}
"""


def _run(body: str, *args: str) -> dict:
    out = subprocess.run(
        [WORKER_PY, "-c", _PRELUDE + textwrap.dedent(body), str(ENGINE_DIR), *args],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        # PDF 的 /ID 默认按当前时间生成，连存两次字节就不同；固定后逐字节比较才有意义
        env={**os.environ, "SOURCE_DATE_EPOCH": "0"},
    )
    assert out.returncode == 0, out.stderr
    return json.loads(out.stdout.strip().splitlines()[-1])


def _cjk_font() -> str | None:
    """本机**系统**装着的、不是 Tavotto 回退尾巴第一个的中日韩字体：脚本点名它，渲染里出现的必须是它而不是尾巴。

    只数系统候选，不数随包的 Noto（ADR 0045 §8）：随包字体只在 Tavotto 的 worker 里注册，终端直接跑脚本看不到它，
    拿它当「脚本点名的字体」会让「终端里确实是它」这条前提在没有系统中文字体的机器上不成立。"""
    got = _run(
        """
        import overrides
        import os; os.environ["TAVOTTO_FONTS_DIR"] = os.devnull  # 随包字体不算：只看这台机器的系统字体
        print(json.dumps({"tail": [n for n in overrides.cjk_fallback_candidates() if overrides.font_installed(n)]}))
        """
    )["tail"]
    return got[1] if len(got) > 1 else None


def _cjk_tail_first() -> str:
    return _run(
        """
        import overrides
        import os; os.environ["TAVOTTO_FONTS_DIR"] = os.devnull
        print(json.dumps({"first": [n for n in overrides.cjk_fallback_candidates() if overrides.font_installed(n)][0]}))
        """
    )["first"]


def _pdf_fonts(path: Path) -> set[str]:
    with pymupdf.open(path) as doc:
        return {f[3].split("+")[-1] for page in doc for f in page.get_fonts()}


# ---------------------------------------------------------------- 单元：钉与不钉


def test_font_entry_name_uses_the_selected_collection_face():
    result = _run(
        """
        from types import SimpleNamespace
        from matplotlib import font_manager

        class Face(str):
            face_index = 2

        path = Face("collection.ttc")
        lookup = figcapture._font_entry_name
        entries = font_manager.fontManager.ttflist = [
            SimpleNamespace(fname=str(path), name="First", index=0),
            SimpleNamespace(fname=str(path), name="Chosen", index=2),
            SimpleNamespace(fname=str(path), name="Last", index=3),
        ]
        by_index = lookup(path)
        del entries[1]
        missing = lookup(path)
        entries.insert(1, SimpleNamespace(fname=path, name="Indexed path"))
        print(json.dumps([by_index, missing, lookup(path), lookup(str(path))]))
        """
    )
    assert result == ["Chosen", None, "Indexed path", "First"]


def test_font_entry_name_matches_the_file_behind_a_directory_alias(tmp_path):
    # 不依赖 Windows 的符号链接权限。同名但不同的文件、指向同一文件的别名都要识别。
    original = tmp_path / "title.ttf"
    original.write_bytes(b"chosen")
    other = tmp_path / "other"
    other.mkdir()
    (other / original.name).write_bytes(b"different")
    result = _run(
        """
        from pathlib import Path
        from types import SimpleNamespace
        from matplotlib import font_manager

        root = Path(sys.argv[2])
        path = str((root / "title.ttf").resolve())
        entries = font_manager.fontManager.ttflist = [
            SimpleNamespace(fname=str(root / "missing" / "title.ttf"), name="Missing"),
            SimpleNamespace(fname=str(root / "other" / "title.ttf"), name="Wrong"),
            SimpleNamespace(fname=str(root / "other" / ".." / "title.ttf"), name="Chosen"),
        ]
        lookup = figcapture._font_entry_name
        matched = lookup(path)
        entries.pop()
        print(json.dumps([matched, lookup(path)]))
        """,
        str(tmp_path),
    )
    assert result == ["Chosen", None]


def test_pin_makes_rendering_independent_of_later_rcparams():
    """核心判据：rc_context 退出后渲染 == 终端里存盘那一刻的渲染（逐字节）；不钉就不一样（对照）。"""
    got = _run(
        """
        def build():
            with plt.rc_context(RC):
                fig, ax = plt.subplots(figsize=(3, 2))
                ax.plot([0, 1, 2], [1, 3, 2])
                ax.set_xlabel("Time (s)")
                ax.set_title("Title")
                ax.legend(["line"])
                buf = io.BytesIO()
                fig.savefig(buf, format="png", dpi=100)
                figcapture.snapshot_font_rc(fig)  # 钩子里那一刻
            return fig, buf.getvalue()

        def png(fig):
            buf = io.BytesIO()
            fig.savefig(buf, format="png", dpi=100)
            return buf.getvalue()

        fig, terminal = build()
        unpinned = png(fig)  # rc_context 已退出：通用族按默认 rcParams 展开
        n = figcapture.pin_generic_font_families(fig)
        pinned = png(fig)
        print(json.dumps({"n": n, "unpinned_equal": unpinned == terminal, "pinned_equal": pinned == terminal}))
        """
    )
    assert got["unpinned_equal"] is False, "前提：不钉时 rc_context 之外渲染确实与终端不同"
    assert got["n"] > 0
    assert got["pinned_equal"] is True


def test_lazily_created_ticks_keep_the_pinned_family():
    """钉完之后改坐标范围、加刻度：懒建的刻度从第一个刻度拷 FontProperties，仍是钉过的族。"""
    got = _run(
        """
        with plt.rc_context(RC):
            fig, ax = plt.subplots()
            ax.plot(range(4))
            fig.canvas.draw()
            figcapture.snapshot_font_rc(fig)
        figcapture.pin_generic_font_families(fig)
        before = len(ax.xaxis.get_major_ticks())
        ax.set_xlim(0, 60)
        ax.set_xticks(range(0, 60, 2))
        ax.set_yticks(range(-20, 20))
        ax.set_xticks([x + 0.5 for x in range(0, 60)], minor=True)
        ax.xaxis.set_minor_formatter("{x:.1f}")
        fig.canvas.draw()
        fams = {tuple(t.get_fontfamily()) for t in ax.get_xticklabels(which="both")}
        fams |= {tuple(t.get_fontfamily()) for t in ax.get_yticklabels()}
        print(json.dumps({"before": before, "after": len(ax.xaxis.get_major_ticks()), "fams": sorted(fams)}))
        """
    )
    assert got["after"] > got["before"], "前提：确实新建了刻度"
    assert got["fams"] == [["STIXGeneral"]]


def test_no_rc_context_changes_nothing_byte_for_byte():
    """没用 rc_context（含全局 rcParams 改字体）的脚本：不钉任何一段文字，SVG / PNG / PDF 钉前钉后字节相同。"""
    got = _run(
        """
        plt.rcParams["svg.hashsalt"] = "tavotto"
        out = {}
        for tag, glob in (("default", None), ("global", RC)):
            if glob:
                plt.rcParams.update(glob)  # 常驻，不是 rc_context
            fig, ax = plt.subplots(figsize=(3, 2))
            ax.plot([0, 1, 2], [1, 3, 2])
            ax.set_title("Title x2")
            ax.legend(["line"])
            figcapture.snapshot_font_rc(fig)
            def dump(fig):
                res = {}
                for fmt in ("svg", "png", "pdf"):
                    buf = io.BytesIO()
                    fig.savefig(buf, format=fmt, dpi=100, metadata={"Creator": "t", "Date": None} if fmt in ("pdf", "svg") else None)
                    res[fmt] = buf.getvalue()
                return res
            a = dump(fig)
            n = figcapture.pin_generic_font_families(fig)
            fams = sorted({tuple(t.get_fontfamily()) for t in fig.findobj(matplotlib.text.Text)})
            b = dump(fig)
            out[tag] = {"n": n, "same": a == b, "fams": fams}
            plt.close(fig)
        print(json.dumps(out))
        """
    )
    for tag, rec in got.items():
        assert rec["n"] == 0, tag
        assert rec["same"] is True, tag
    assert got["default"]["fams"] == [["sans-serif"]], "manifest 里的族仍是通用名"
    assert got["global"]["fams"] == [["serif"]]


def test_pin_expansion_rules():
    """大小写 / 别名按 matplotlib 的规则；一个通用族只展开成一个具体名；非通用名原样；去重保序；
    列表里一个都画不出来的通用族不动；usetex 文字不动；幂等。"""
    got = _run(
        """
        rc = {"font.serif": ["No Such Font 1", "STIXGeneral", "DejaVu Serif"],
              "font.sans-serif": ["No Such Font 2"], "font.family": "serif"}
        with plt.rc_context(rc):
            fig = plt.figure()
            texts = {
                "plain": fig.text(0, 0, "a"),
                "upper": fig.text(0, 0, "a", fontfamily="SERIF"),
                "alias": fig.text(0, 0, "a", fontfamily="sans"),
                "chain": fig.text(0, 0, "a", fontfamily=["serif", "Times New Roman", "Serif"]),
                "named": fig.text(0, 0, "a", fontfamily="DejaVu Sans"),
                "tex": fig.text(0, 0, "a", usetex=True),
            }
            figcapture.snapshot_font_rc(fig)
        n1 = figcapture.pin_generic_font_families(fig)
        n2 = figcapture.pin_generic_font_families(fig)
        print(json.dumps({"n1": n1, "n2": n2, "fams": {k: t.get_fontfamily() for k, t in texts.items()}}))
        """
    )
    assert got["n2"] == 0, "幂等"
    fams = got["fams"]
    assert fams["plain"] == ["STIXGeneral"]
    assert fams["upper"] == ["STIXGeneral"]
    assert fams["alias"] == ["sans"], "sans-serif 的列表里没有一个画得出来：原样留着"
    assert fams["chain"] == ["STIXGeneral", "Times New Roman"], "去重保序，非通用名原样"
    assert fams["named"] == ["DejaVu Sans"]
    assert fams["tex"] == ["serif"], "usetex 文字不钉（TeX 管理器只认通用族）"


def test_first_savefig_context_wins():
    """同一张图在不同 rc_context 下存了两次：以第一次为准（与图幅 `frame_call` 同口径，字体与图幅出自同一个时刻）。"""
    got = _run(
        """
        fig = plt.figure()
        with plt.rc_context({"font.family": "serif", "font.serif": ["STIXGeneral"]}):
            t = fig.text(0, 0, "a")
            figcapture.snapshot_font_rc(fig)
        with plt.rc_context({"font.serif": ["DejaVu Serif"]}):
            figcapture.snapshot_font_rc(fig)
        figcapture.pin_generic_font_families(fig)
        print(json.dumps({"fam": t.get_fontfamily()}))
        """
    )
    assert got["fam"] == ["STIXGeneral"]


def test_bold_and_italic_texts_resolve_like_matplotlib_does():
    """长列表里 matplotlib 会因字重 / 字形选到不是第一个的族：钉的是每段 Text 自己解析到的那个，不是「列表第一个」。"""
    got = _run(
        """
        rc = {"font.family": "serif",
              "font.serif": ["cmr10", "STIXGeneral"] + [f"No Such Font {i}" for i in range(40)]}
        def png(fig):
            buf = io.BytesIO()
            fig.savefig(buf, format="png", dpi=100)
            return buf.getvalue()
        with plt.rc_context(rc):
            fig = plt.figure(figsize=(3, 2))
            fig.text(0.1, 0.7, "Plain text", fontsize=14)
            fig.text(0.1, 0.4, "Bold text", fontsize=14, weight="bold")
            fig.text(0.1, 0.1, "Italic text", fontsize=14, style="italic")
            terminal = png(fig)
            figcapture.snapshot_font_rc(fig)
        figcapture.pin_generic_font_families(fig)
        fams = sorted({tuple(t.get_fontfamily()) for t in fig.texts})
        print(json.dumps({"equal": png(fig) == terminal, "fams": fams}))
        """
    )
    assert got["equal"] is True, got["fams"]
    assert len(got["fams"]) > 1, "前提：粗 / 斜体确实解析到了与正体不同的族，否则这条没有判别力"


# ---------------------------------------------------------------- 入口：safe worker


SCRIPT = """\
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt

{body}
"""

PLAIN_BODY = """\
def main():
    with plt.rc_context({"font.family": "serif", "font.serif": ["STIXGeneral"]}):
        fig, ax = plt.subplots(figsize=(3.0, 2.0))
        ax.plot([0, 1, 2, 3], [1, 3, 2, 4], label="line")
        ax.set_xlabel("Time (s)")
        ax.set_title("Title ABC")
        ax.legend()
        fig.savefig("Fig1.pdf")
"""


def _cjk_body(cjk: str) -> str:
    return f"""\
def main():
    rc = {{"font.family": "serif", "font.serif": [{cjk!r}, "STIXGeneral"]}}
    with plt.rc_context(rc):
        fig, ax = plt.subplots(figsize=(3.0, 2.0))
        ax.plot([0, 1, 2, 3], [1, 3, 2, 4])
        ax.set_xlabel(r"$\\mathrm{{X}}$ 中文 (s)")
        ax.set_title("纯中文标题")
        fig.savefig("Fig1.pdf")
"""


def _terminal_fonts(tmp_path: Path, script: str, entry: str | None = "main") -> set[str]:
    """同一份脚本在子进程里直接跑（终端语义：savefig 时还在 rc_context 里），读回 PDF 字体。"""
    work = tmp_path / "terminal"
    work.mkdir()
    src = work / "fig.py"
    src.write_text(script + (f"\n{entry}()\n" if entry else ""), encoding="utf-8")
    out = subprocess.run(
        [WORKER_PY, str(src)],
        cwd=work,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    assert out.returncode == 0, out.stderr
    return _pdf_fonts(work / "Fig1.pdf")


def _spawn(script: Path, tmp_path: Path):
    proc = subprocess.Popen(
        [
            WORKER_PY,
            str(pool.WORKER_PY),
            "--script",
            str(script),
            "--figures-dir",
            str(script.parent),
            "--out-dir",
            str(tmp_path / "out"),
            "--sandbox",
            str(tmp_path / "sandbox"),
            "--entry",
            "main",
        ],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        bufsize=1,
        encoding="utf-8",
        errors="replace",
    )
    proc.stderr_drain = StderrDrain(proc)
    return proc


def _rpc(proc, obj):
    proc.stdin.write(json.dumps(obj) + "\n")
    proc.stdin.flush()
    line = proc.stdout.readline()
    assert line, f"worker 无响应: {obj.get('cmd')}\n{proc.stderr_drain.tail(4000, wait=5)}"
    resp = json.loads(line)
    assert resp.get("ok"), resp
    return resp


def _page_mm(path: Path) -> list[float]:
    with pymupdf.open(path) as doc:
        r = doc[0].rect
        return [round(r.width / 72 * 25.4, 2), round(r.height / 72 * 25.4, 2)]


def _safe_export_fonts(tmp_path: Path, body: str) -> set[str]:
    figs = tmp_path / "figures"
    figs.mkdir()
    script = figs / "fig_rc.py"
    script.write_text(SCRIPT.format(body=body), encoding="utf-8")
    proc = _spawn(script, tmp_path)
    try:
        _rpc(proc, {"cmd": "build"})
        pdf = tmp_path / "exported.pdf"
        _rpc(
            proc,
            {
                "cmd": "export",
                "stem": "Fig1",
                "patches": [],
                "path": str(pdf),
                "format": "pdf",
                "dpi": 200,
            },
        )
        return _pdf_fonts(pdf)
    finally:
        if proc.poll() is None:
            proc.kill()
        proc.wait(timeout=10)


def test_safe_worker_export_uses_the_script_font_not_dejavu_serif(tmp_path):
    fonts = _safe_export_fonts(tmp_path, PLAIN_BODY)
    assert any(f.startswith("STIXGeneral") for f in fonts), fonts
    assert not any("DejaVuSerif" in f for f in fonts), f"退成了默认衬线：{fonts}"
    # 与终端一致：终端存盘那一刻的字体集合就是 {STIXGeneral}
    assert fonts == _terminal_fonts(tmp_path, SCRIPT.format(body=PLAIN_BODY)), fonts


def test_safe_worker_export_cjk_with_inline_math(tmp_path):
    cjk = _cjk_font()
    if cjk is None:
        pytest.skip("本机装的中日韩字体不足两个（要一个不是回退尾巴第一个的）")
    body = _cjk_body(cjk)
    fonts = _safe_export_fonts(tmp_path, body)
    assert not any("DejaVuSerif" in f for f in fonts), f"西文 / 刻度退成了默认衬线：{fonts}"
    terminal = _terminal_fonts(tmp_path, SCRIPT.format(body=body))
    norm = lambda names: {f.replace(" ", "").replace("-", "").lower() for f in names}  # noqa: E731
    named = cjk.replace(" ", "").replace("-", "").lower()
    assert any(named in f for f in norm(terminal)), (cjk, terminal)  # 前提：终端里确实是它
    assert any(named in f for f in norm(fonts)), f"脚本点名的 {cjk} 不在导出里：{fonts}"
    tail_first = _cjk_tail_first().replace(" ", "").replace("-", "").lower()
    assert not any(tail_first in f for f in norm(fonts)) or any(
        tail_first in f for f in norm(terminal)
    )


def test_safe_worker_export_draws_chinese_with_some_cjk_face_never_the_last_resort_boxes(tmp_path):
    """真的 worker 进程（`worker.py --sandbox …`，与产品同一入口）导出汉字：嵌进 PDF 的必须有一张中文脸，不能是 matplotlib
    自带的 LastResort 方框字体。没有系统中文字体的机器上，这张脸就是随包的 Noto（worker 读得到字体目录、注册得上）；
    有系统字体的机器上是系统那张——两种世界都过，所以这条同时是「沙盒没挡掉字体目录」的看护。"""
    body = """\
def main():
    with plt.rc_context({"font.family": "serif", "font.serif": ["STIXGeneral"]}):
        fig, ax = plt.subplots(figsize=(3.0, 2.0))
        ax.plot([0, 1, 2, 3], [1, 3, 2, 4])
        ax.set_xlabel("横轴 (s)")
        ax.set_title("纯中文标题")
        fig.savefig("Fig1.pdf")
"""
    fonts = _safe_export_fonts(tmp_path, body)
    assert not any("LastResort" in f for f in fonts), f"汉字画成了方框字体：{fonts}"
    assert any(not f.startswith(("DejaVu", "STIX")) for f in fonts), (
        f"没有任何中文脸嵌进 PDF：{fonts}"
    )


# ---------------------------------------------------------------- 写回：热态 == 文件 == 全新 worker 重放

WB_STEM = "RcFont"
WB_LIBRARY = """\
import matplotlib.pyplot as plt


def main():
    with plt.rc_context({"font.family": "serif", "font.serif": ["STIXGeneral"]}):
        fig, ax = plt.subplots(figsize=(3.0, 2.0))
        ax.plot([0, 1, 2, 3], [1, 3, 2, 4])
        ax.set_title("Original Title")
        ax.set_xlabel("Time (s)")
        fig.savefig("RcFont.png")
"""

_PNG_1X1 = bytes.fromhex(
    "89504e470d0a1a0a0000000d4948445200000001000000010806000000"
    "1f15c4890000000d49444154789c6360f8cfc0f01f0005000201"
    "a5f6d2a30000000049454e44ae426082"
)


@pytest.fixture
def wb_project(tmp_path, monkeypatch):
    from tavotto import app as m
    from tavotto.engine import project_watch

    m.app.config["TESTING"] = True
    m.reset_projects()
    monkeypatch.setattr(m, "BAKED_DIR", tmp_path / "_baked")
    monkeypatch.setattr(m, "BAKED_PATH", tmp_path / "_legacy_baked.json")
    monkeypatch.setattr(m, "CACHE_DIR", tmp_path / "_cache")
    figs = tmp_path / "figures"
    figs.mkdir()
    (figs / "fig_rc_font.py").write_text(WB_LIBRARY, encoding="utf-8")
    (figs / "tavotto_registry.json").write_text(
        json.dumps(
            {
                "version": 1,
                "scripts": {
                    "fig_rc_font.py": {
                        "entry": "main",
                        "cost": "light",
                        "notes": "",
                        "stems": [WB_STEM],
                    }
                },
            }
        ),
        encoding="utf-8",
    )
    import pikepdf

    pdf = pikepdf.new()
    pdf.add_blank_page(page_size=(216, 144))
    pdf.save(figs / f"{WB_STEM}.pdf")
    (figs / f"{WB_STEM}.png").write_bytes(_PNG_1X1)
    m.open_project(str(figs))
    try:
        yield m, m.app.test_client(), figs
    finally:
        m.reset_projects()
        pool.shutdown_all(figures_dir=str(figs), wait=True)
        project_watch.stop()


def test_write_back_replay_agrees_with_the_hot_session(wb_project):
    """守卫（不是先红后绿）：写回 verify 起全新 worker 重放，重放同样经过 savefig 拦截而钉字体——
    钉了字体的图写回不能被拦成 409。热态与重放共用同一段代码，所以不钉也一致；字体本身对不对由
    上面 safe worker / native 两条导出用例判。再钉一件事：把标题字体改掉又撤销，撤销回到的是钉过的族。
    """
    m, client, figs = wb_project
    r = client.post("/api/engine/render", json={"id": f"{WB_STEM}.pdf", "patches": []})
    assert r.status_code == 200, r.get_json()
    man = r.get_json()["manifest"]
    title = next(
        el["gid"]
        for el in man["elements"]
        for f in el.get("editable", [])
        if f["prop"] == "text" and f["value"] == "Original Title"
    )
    fam = next(
        f
        for el in man["elements"]
        if el["gid"] == title
        for f in el["editable"]
        if f["prop"] == "fontfamily"
    )
    assert fam["value"].startswith("STIXGeneral"), fam["value"]  # 钉过的族（不再是 serif）
    changed = [{"gid": title, "prop": "fontfamily", "value": "DejaVu Sans"}]
    r = client.post("/api/engine/render", json={"id": f"{WB_STEM}.pdf", "patches": changed})
    assert r.status_code == 200, r.get_json()
    r = client.post("/api/engine/render", json={"id": f"{WB_STEM}.pdf", "patches": []})  # 撤销
    undone = next(
        f
        for el in r.get_json()["manifest"]["elements"]
        if el["gid"] == title
        for f in el["editable"]
        if f["prop"] == "fontfamily"
    )
    assert undone["value"] == fam["value"], "撤销没回到钉过的族"
    patches = [{"gid": title, "prop": "text", "value": "Edited Title"}]
    r = client.post("/api/engine/render", json={"id": f"{WB_STEM}.pdf", "patches": patches})
    assert r.status_code == 200, r.get_json()  # 热态先是这组 patches，写回才比对像素
    r = client.post("/api/engine/update_source", json={"id": f"{WB_STEM}.pdf", "patches": patches})
    body = r.get_json()
    assert r.status_code == 200, f"{body.get('code')} {body.get('diffs')}"
    assert (body.get("verification") or {}).get("pixels") == "ok", body


# ---------------------------------------------------------------- 图幅与刻度：钉要早于一切真渲染


TIGHT_BODY = """\
def main():
    with plt.rc_context({"font.family": "serif", "font.serif": ["STIXGeneral"]}):
        fig, ax = plt.subplots(figsize=(3.0, 2.0))
        ax.plot([0, 1, 2, 3], [1, 3, 2, 4])
        ax.set_title("A long title that sticks out beyond the axes on both sides ABCDEFG")
        ax.set_xlabel("Time (s)")
        fig.savefig("Fig1.pdf", bbox_inches="tight", pad_inches=0.02)
"""


def test_tight_frame_is_measured_with_the_script_font(tmp_path):
    """`bbox_inches="tight"` 的图幅要真渲染一遍来量：量的必须是脚本存盘时那套字体（钉要早于 `establish_frame`）。

    判据：Tavotto 导出的 PDF 页面尺寸 == 终端里直接存出来的那份 PDF 的页面尺寸。
    """
    figs = tmp_path / "figures"
    figs.mkdir()
    script = figs / "fig_rc.py"
    script.write_text(SCRIPT.format(body=TIGHT_BODY), encoding="utf-8")
    proc = _spawn(script, tmp_path)
    try:
        _rpc(proc, {"cmd": "build"})
        pdf = tmp_path / "tavotto.pdf"
        _rpc(
            proc,
            {
                "cmd": "export",
                "stem": "Fig1",
                "patches": [],
                "path": str(pdf),
                "format": "pdf",
                "dpi": 200,
            },
        )
    finally:
        if proc.poll() is None:
            proc.kill()
        proc.wait(timeout=10)
    work = tmp_path / "terminal"
    work.mkdir()
    (work / "fig.py").write_text(SCRIPT.format(body=TIGHT_BODY) + "\nmain()\n", encoding="utf-8")
    out = subprocess.run(
        [WORKER_PY, "fig.py"],
        cwd=work,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    assert out.returncode == 0, out.stderr
    assert _page_mm(pdf) == pytest.approx(_page_mm(work / "Fig1.pdf"), abs=0.05)


def _axes_with(manifest: dict, prop: str) -> str:
    return next(
        el["gid"]
        for el in manifest["elements"]
        if any(f["prop"] == prop for f in el.get("editable", []))
        and el["gid"].count(".") == 0
        and el["gid"].startswith("axes_")
    )


def test_ticks_created_by_an_xlim_override_keep_the_script_font(tmp_path):
    """Tavotto 自己的 override（改坐标范围 → 新刻度）之后导出：新刻度仍是脚本的字体。"""
    figs = tmp_path / "figures"
    figs.mkdir()
    script = figs / "fig_rc.py"
    script.write_text(SCRIPT.format(body=PLAIN_BODY), encoding="utf-8")
    proc = _spawn(script, tmp_path)
    try:
        _rpc(proc, {"cmd": "build"})
        man = _rpc(proc, {"cmd": "override", "stem": "Fig1", "patches": []})["manifest"]
        gid = _axes_with(man, "xlim")
        patches = [{"gid": gid, "prop": "xlim", "value": [0, 400]}]
        pdf = tmp_path / "wide.pdf"
        _rpc(
            proc,
            {
                "cmd": "export",
                "stem": "Fig1",
                "patches": patches,
                "path": str(pdf),
                "format": "pdf",
                "dpi": 200,
            },
        )
        fonts = _pdf_fonts(pdf)
    finally:
        if proc.poll() is None:
            proc.kill()
        proc.wait(timeout=10)
    assert any(f.startswith("STIXGeneral") for f in fonts), fonts
    assert not any("DejaVuSerif" in f for f in fonts), f"新刻度退成了默认衬线：{fonts}"
