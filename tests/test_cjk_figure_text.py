"""图内中文（ADR 0045）：标题 / 轴标签 / 图例 / 标注里的汉字不再是方框。

改造前的实测（macOS，matplotlib 3.10.8，用户反馈第 3 条）：`plt.title("中文标题")`
走完引擎，manifest 把四个字全列进 `glyphs_missing`，PDF 里只嵌了 DejaVuSans，
PNG 上「中」与「文」是两张**逐像素相同**的位图——那就是同一个 .notdef 空心框。
matplotlib 自己 warn 了（`Glyph 20013 … missing from font(s) DejaVu Sans.`），
但那条只落在 worker 的 stderr 日志里，界面看不到。

四种产物各有各的尺子，**互不能当代理**：
* manifest：没有 `glyphs_missing`，且 `cjk_family` 说得出是哪张脸画的；
* PDF：文本层读回**同一串字符**，且嵌了 DejaVu 之外的字体；
* PNG：「中」与「文」两次导出**不是**同一张位图（两张一样 ⇔ 都是方框——
  这把尺子的反向由 `test_without_the_tail_cjk_is_boxes_again` 证明它是活的）；
* 预检：`glyph-missing` 不响；`cjk-fallback-missing` 只在那张脸不在白名单里
  时响，而且说的是那张脸。

本进程不 import matplotlib：worker 经 `pool.one_shot()` 起在科学栈解释器里。
机器上一张中日韩字体都没有时（Pyodide、没装 Noto CJK 的 Linux），回退链是空的，
行为退回改造前的「逐字报方框」——那一档在这里只断言诊断仍然完整，然后 skip
兑现类断言并说明原因。**skip 不是绿**：CI 上看到 skip 要去查 runner 装没装字体。
"""

from __future__ import annotations

import json
import re
import subprocess
from pathlib import Path

import pymupdf
import pytest

from tavotto.engine import pool, preflight, profiles
from tavotto.rendercore import fonts as rc_fonts

try:
    WORKER_PY = pool.find_worker_python()
except pool.WorkerError:
    WORKER_PY = None

pytestmark = pytest.mark.skipif(
    WORKER_PY is None, reason="找不到装有 matplotlib 的解释器（TAVOTTO_WORKER_PYTHON）"
)

ROOT = Path(__file__).resolve().parent.parent
ENGINE_DIR = ROOT / "src" / "tavotto" / "engine"

#: 「这台机器的 worker 解释器装没装中日韩候选字体」——**独立的尺子**：直接问
#: matplotlib 的 findfont，不经 `cjk_fallback_tail()`。要是拿被测函数自己的结论
#: 决定 skip 不 skip，把尾巴整个拿掉也只会得到一片 skip，而 skip 看起来像绿。
_PROBE = """\
import json, sys
sys.path.insert(0, sys.argv[1])
import matplotlib
matplotlib.use("Agg")
from matplotlib import font_manager
import os
import overrides
have = []
for name in overrides.cjk_fallback_candidates():
    try:
        font_manager.findfont(font_manager.FontProperties(family=name), fallback_to_default=False)
        have.append(name)
    except (ValueError, RuntimeError):
        pass
# 随包的 Noto Sans / Serif SC（ADR 0045 §8）：字体文件在不在，直接看磁盘（不经被测的注册逻辑）。
# 系统候选排在前面——一台系统字体画得全的机器根本不注册它们，那时 `cjk_family` 是系统那一张。
fonts_dir = sys.argv[2]
for name, files in (
    ("Noto Sans SC", ("NotoSansSC-Regular.otf", "NotoSansSC-Bold.otf")),
    ("Noto Serif SC", ("NotoSerifSC-Regular.otf", "NotoSerifSC-Bold.otf")),
):
    if name not in have and all(os.path.isfile(os.path.join(fonts_dir, "noto", f)) for f in files):
        have.append(name)
print(json.dumps(have))
"""


def _installed_cjk_candidates() -> list[str]:
    out = subprocess.run(
        [WORKER_PY, "-c", _PROBE, str(ENGINE_DIR), str(rc_fonts.fonts_dir())],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    assert out.returncode == 0, out.stderr
    return json.loads(out.stdout.strip().splitlines()[-1])


@pytest.fixture(scope="module")
def installed_cjk():
    """worker 解释器上装了的中日韩候选；空表示这台机器退回「逐字报方框」那一档。"""
    return _installed_cjk_candidates() if WORKER_PY else []


SCRIPT_NAME = "fig_cn.py"
ENTRY = "main"
STEM = "CnFig"
TITLE = "中文标题"
XLABEL = "时间 (s)"
LEGEND = ("实验组", "对照组")
NOTE = "峰值"
LIBRARY = f"""\
import matplotlib.pyplot as plt


def main():
    # constrained：让 X 轴标题整个落在页面内。PyMuPDF 的 get_text() 默认按页面
    # 矩形裁剪，默认边距下 xlabel 的下缘探出页面，CJK 脸的字框更高，整段会被
    # 裁掉——那是抽取窗口的事，不是文本层缺字。
    fig, ax = plt.subplots(figsize=(4.0, 3.0), layout="constrained")
    ax.plot([0, 1], [0, 1], label={LEGEND[0]!r})
    ax.plot([0, 1], [1, 0], label={LEGEND[1]!r})
    ax.set_title({TITLE!r})
    ax.set_xlabel({XLABEL!r})
    ax.set_ylabel("Y")
    ax.annotate({NOTE!r}, xy=(0.5, 0.5), xytext=(0.2, 0.8))
    ax.legend()
    fig.savefig("{STEM}.pdf")
"""
LATIN_LIBRARY = """\
import matplotlib.pyplot as plt


def main():
    fig, ax = plt.subplots(figsize=(4.0, 3.0))
    ax.plot([0, 1], [0, 1], label="μm ×10⁵")
    ax.set_title("Plain title ± ≤ 25 °C")
    ax.set_xlabel("Flux (A m⁻²)")
    ax.legend()
    fig.savefig("LatinFig.pdf")
"""


@pytest.fixture(scope="module")
def library(tmp_path_factory):
    figs = tmp_path_factory.mktemp("cn-figures")
    (figs / SCRIPT_NAME).write_text(LIBRARY, encoding="utf-8")
    (figs / "fig_latin.py").write_text(LATIN_LIBRARY, encoding="utf-8")
    return figs


def _title_png_pair(w, out: Path, tag: str) -> tuple[bytes, bytes]:
    """同一张图、标题分别改成「中」与「文」的两张 PNG 的像素。"""
    pixels = []
    for ch in ("中", "文"):
        png = out / f"{tag}-{ch}.png"
        w.export(
            STEM, [{"gid": "axes_0.title", "prop": "text", "value": ch}], str(png), "png", dpi=150
        )
        with pymupdf.open(png) as doc:
            pix = doc[0].get_pixmap()
            pixels.append(bytes(pix.samples))
    return pixels[0], pixels[1]


def _render(library, out: Path, tag: str) -> dict:
    w = pool.one_shot(SCRIPT_NAME, str(library), ENTRY)
    try:
        w.ensure_built()
        resp = w.override(STEM, [])
        assert not resp.get("warnings"), resp["warnings"]
        pdf = out / f"{tag}.pdf"
        w.export(STEM, [], str(pdf), "pdf")
        zhong, wen = _title_png_pair(w, out, tag)
        return {"manifest": resp["manifest"], "pdf": pdf, "png_zhong": zhong, "png_wen": wen}
    finally:
        pool.discard(w)


@pytest.fixture(scope="module")
def rendered(library, tmp_path_factory):
    """默认世界：回退链按本机探测。"""
    return _render(library, tmp_path_factory.mktemp("cn-out"), "chain")


def _el(man, gid):
    return next(e for e in man["elements"] if e["gid"] == gid)


def _text_of(e) -> str:
    return next((str(f["value"]) for f in e.get("editable", []) if f["prop"] == "text"), "")


def _cjk_texts(man):
    # 判据的主语是元素的**文字**，不是 label：label 里的「轴」「图例项」是引擎
    # 自己发的中文角色名，拿它筛会把 ylabel "Y" 也筛进来
    return [
        e
        for e in man["elements"]
        if e["role"] in ("title", "axis_label", "legend_text", "text")
        and re.search("[一-鿿]", _text_of(e))
    ]


def _require_chain(man, installed_cjk) -> None:
    """装了候选字体就**必须**接住；一张都没装时诊断必须仍然完整，然后 skip。"""
    title = _el(man, "axes_0.title")
    if installed_cjk:
        assert title.get("cjk_family") in installed_cjk, (title, installed_cjk)
        return
    assert title.get("glyphs_missing") == list(TITLE), title
    assert "cjk_family" not in title
    pytest.skip("worker 的解释器找不到任何中日韩候选字体：回退链为空，退回逐字报方框")


def test_manifest_reports_the_face_that_draws_the_chinese_not_missing_glyphs(
    rendered, installed_cjk
):
    man = rendered["manifest"]
    _require_chain(man, installed_cjk)
    texts = _cjk_texts(man)
    assert len(texts) >= 5, [e["label"] for e in texts]  # 标题 / X 轴 / 两条图例 / 标注
    for e in texts:
        assert "glyphs_missing" not in e, e
        # 汉字由回退链接手**不算**「换了脸」（与画布侧 glyphplan 同一个裁决）
        assert "glyphs_fallback" not in e, e
        assert e.get("cjk_family"), e
        # 用户 / 脚本设的族仍然是「当前值」，尾巴不改它
        fam = next(f["value"] for f in e["editable"] if f["prop"] == "fontfamily")
        assert fam == "sans-serif", fam
    # 接手的那张脸必须是下拉里钉得住的选项之一：自动回退到谁，用户就能显式选谁
    title = _el(man, "axes_0.title")
    opts = next(f["options"] for f in title["editable"] if f["prop"] == "fontfamily")
    assert title["cjk_family"] in opts, (title["cjk_family"], opts)


def test_pdf_text_layer_reads_back_the_chinese_and_embeds_a_cjk_face(rendered, installed_cjk):
    _require_chain(rendered["manifest"], installed_cjk)
    with pymupdf.open(rendered["pdf"]) as doc:
        text = " ".join(" ".join(p.get_text().split()) for p in doc)
        fonts = {f[3] for p in doc for f in p.get_fonts()}
    for s in (TITLE, XLABEL, *LEGEND, NOTE):
        assert s in text, f"PDF 文本层里找不到 {s!r}\n{text}"
    assert any("DejaVu" not in f for f in fonts), fonts


def test_selected_fallback_reaches_worker_pdf_and_editable_svg(library, tmp_path, installed_cjk):
    if not installed_cjk:
        pytest.skip("no installed CJK font in worker")
    fallback = installed_cjk[0]
    patches = [
        {"gid": "axes_0.title", "prop": "text", "value": "中文 Test 123"},
        {
            "gid": "axes_0.title",
            "prop": "fontfamily",
            "value": {"primary": "DejaVu Serif", "fallback": fallback},
        },
    ]
    w = pool.one_shot(SCRIPT_NAME, str(library), ENTRY)
    try:
        w.ensure_built()
        result = w.override(STEM, patches)
        assert not result.get("warnings"), result
        title = _el(result["manifest"], "axes_0.title")
        assert title.get("cjk_family"), title
        assert not title.get("glyphs_missing"), title
        pdf, svg = tmp_path / "mixed.pdf", tmp_path / "mixed.svg"
        w.export(STEM, patches, str(pdf), "pdf")
        w.export(STEM, patches, str(svg), "svg", svg_fonttype="none")
        with pymupdf.open(pdf) as doc:
            assert "中文 Test 123" in " ".join(p.get_text() for p in doc)
            fonts = {f[3] for page in doc for f in page.get_fonts()}
        assert any("DejaVuSerif" in f for f in fonts), fonts
        assert any("DejaVu" not in f for f in fonts), fonts
        svg_text = svg.read_text(encoding="utf-8")
        assert "<text" in svg_text and "中文 Test 123" in svg_text
        assert fallback in svg_text
    finally:
        pool.discard(w)


def test_png_draws_two_different_chinese_glyphs_not_the_same_box(rendered, installed_cjk):
    _require_chain(rendered["manifest"], installed_cjk)
    assert rendered["png_zhong"] != rendered["png_wen"]


def test_preflight_does_not_call_the_rendered_chinese_a_violation(rendered, installed_cjk):
    man = rendered["manifest"]
    _require_chain(man, installed_cjk)
    p = profiles.load("lab-publication-v1")
    issues = preflight.run(preflight.spec_from_manifest(man), p)
    ids = [i["id"] for i in issues]
    assert "glyph-missing" not in ids, issues
    face = _el(man, "axes_0.title")["cjk_family"]
    accepted = {s.lower() for s in p["cjk_fallback"]["accepted"]}
    cjk = [i for i in issues if i["id"] == "cjk-fallback-missing"]
    if face.lower() in accepted:
        assert cjk == [], cjk
    else:
        # 这台机器接手的脸不在默认白名单里：可以响，但主语必须是那张脸
        assert cjk and all(i["detail"]["face"] == face for i in cjk), cjk


def test_without_the_tail_cjk_is_boxes_again(library, tmp_path, monkeypatch):
    """反向对照：关掉尾巴，PNG 那把尺子必须量到「中 == 文」。

    没有这条，上面「两张 PNG 不同」既可能是字画出来了，也可能是别的什么在
    两次导出之间变了；有了它，「相同 ⇔ 方框」这把尺子才算被证明是活的。
    """
    monkeypatch.setenv("TAVOTTO_CJK_FALLBACK", "0")
    r = _render(library, tmp_path, "notail")
    title = _el(r["manifest"], "axes_0.title")
    assert title.get("glyphs_missing") == list(TITLE)
    assert "cjk_family" not in title
    assert r["png_zhong"] == r["png_wen"]


def test_latin_only_figures_render_identically_with_and_without_the_tail(
    library, tmp_path, monkeypatch
):
    """尾巴只在正文那张脸缺字形时接手：没有汉字的图**一个像素都不许变**。

    CompatBench 拿原生 matplotlib 当参照；这条是「加了链不影响既有图」的凭据。
    """
    pixels = []
    for flag in ("0", ""):
        if flag:
            monkeypatch.setenv("TAVOTTO_CJK_FALLBACK", flag)
        else:
            monkeypatch.delenv("TAVOTTO_CJK_FALLBACK", raising=False)
        w = pool.one_shot("fig_latin.py", str(library), ENTRY)
        try:
            w.ensure_built()
            png = tmp_path / f"latin-{flag or 'chain'}.png"
            w.export("LatinFig", [], str(png), "png", dpi=150)
            with pymupdf.open(png) as doc:
                pixels.append(bytes(doc[0].get_pixmap().samples))
        finally:
            pool.discard(w)
    assert pixels[0] == pixels[1]


_ENSURE_DRIVER = """\
import sys
sys.path.insert(0, sys.argv[1])
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.text import Text
import overrides

tail = overrides.cjk_fallback_tail()
assert tail, "探测器说装了、这里却是空的"
cjk = tail[0]

# a) 脚本整个覆盖了 font.family（中文用户最常见的写法）；补 rcParams 之后
#    **之后才创建**的 Text 带着尾巴，而且用户写的名字仍在最前
matplotlib.rcParams["font.family"] = "Some Font The User Typed"
overrides.ensure_rcparams_fallback()
later = Text(0, 0, "x")
fams = list(later.get_fontfamily())
assert fams[0] == "Some Font The User Typed", fams
assert "DejaVu Sans" in fams and cjk in fams, fams
# 幂等：再补一次一个都不多
before = list(matplotlib.rcParams["font.family"])
overrides.ensure_rcparams_fallback()
assert list(matplotlib.rcParams["font.family"]) == before

# b) 图上已有的 Text：脚本给单个 Text 传了 fontfamily=，走的是逐个补那条
matplotlib.rcdefaults()
fig, ax = plt.subplots()
ax.set_title("中文", fontfamily="Times New Roman")
ax.set_xlabel("普通")
n = overrides.ensure_figure_fallback(fig)
assert n >= 2, n
t = list(ax.title.get_fontfamily())
assert t[0] == "Times New Roman" and cjk in t, t
x = list(ax.xaxis.label.get_fontfamily())
assert x[0] == "sans-serif" and cjk in x, x
# 刻度文字也在 findobj 的遍历里
tick = ax.xaxis.get_major_ticks()[0].label1
assert cjk in list(tick.get_fontfamily()), tick.get_fontfamily()
# 幂等
assert overrides.ensure_figure_fallback(fig) == 0
print("OK")
"""


def test_ensure_helpers_cover_texts_created_after_build_and_explicit_families(installed_cjk):
    """`ensure_rcparams_fallback` / `ensure_figure_fallback` 的两条路各自兑现：

    * 脚本整个覆盖 `font.family` 之后才创建的文字（懒建刻度、override 新加的
      标注）读的是补过的 rcParams；
    * 脚本给单个 Text 传 `fontfamily=` 的，只有逐个补才管用。

    两条都要求用户写的名字留在最前、补第二遍一个都不多。跑在 worker 解释器里。
    """
    if not installed_cjk:
        pytest.skip("worker 的解释器找不到任何中日韩候选字体")
    out = subprocess.run(
        [WORKER_PY, "-c", _ENSURE_DRIVER, str(ENGINE_DIR)],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    assert out.returncode == 0, out.stderr
    assert out.stdout.strip().endswith("OK")


_USETEX_DRIVER = """\
import sys, warnings
sys.path.insert(0, sys.argv[1])
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.texmanager import TexManager
import overrides

# a) rcParams 开着 usetex：TeX 管理器只认长度为 1 的 font.family，补尾巴会退成 serif
matplotlib.rcParams["text.usetex"] = True
matplotlib.rcParams["font.family"] = "sans-serif"
overrides.ensure_rcparams_fallback()
assert list(matplotlib.rcParams["font.family"]) == ["sans-serif"], matplotlib.rcParams["font.family"]
assert TexManager._get_font_family_and_reduced() == ("sans-serif", False)

# b) rcParams 关着，但图上有个别 usetex=True 的 Text：同样不补
matplotlib.rcParams["text.usetex"] = False
fig, ax = plt.subplots()
ax.text(0.5, 0.5, "x", usetex=True)
overrides.ensure_rcparams_fallback([fig])
assert list(matplotlib.rcParams["font.family"]) == ["sans-serif"], matplotlib.rcParams["font.family"]

# b2) 一张图遍历抛异常：判不出 → 不补 rcParams，也不让异常逃出去
class Boom:
    def findobj(self, *a, **k):
        raise RuntimeError("custom artist")

overrides.ensure_rcparams_fallback([Boom()])
assert list(matplotlib.rcParams["font.family"]) == ["sans-serif"], matplotlib.rcParams["font.family"]

# c) 没有任何 TeX 文字：照旧补
plt.close(fig)
fig, ax = plt.subplots()
overrides.ensure_rcparams_fallback([fig])
assert len(matplotlib.rcParams["font.family"]) > 1

# c2) 先补了尾巴、之后才出现 TeX 文字（native 两个屏障之间开 usetex）：撤回我们追加的那段
matplotlib.rcdefaults()
matplotlib.rcParams["font.family"] = "sans-serif"
fig, ax = plt.subplots()
overrides.ensure_rcparams_fallback([fig])
assert len(matplotlib.rcParams["font.family"]) > 1
overrides.ensure_rcparams_fallback([fig])  # 无 TeX 时幂等
chain = list(matplotlib.rcParams["font.family"])
overrides.ensure_rcparams_fallback([fig])
assert list(matplotlib.rcParams["font.family"]) == chain
ax.text(0.5, 0.5, "x", usetex=True)
overrides.ensure_rcparams_fallback([fig])
assert list(matplotlib.rcParams["font.family"]) == ["sans-serif"], matplotlib.rcParams["font.family"]
assert TexManager._get_font_family_and_reduced() == ("sans-serif", False)
overrides.ensure_rcparams_fallback([fig])  # 有 TeX 时幂等
assert list(matplotlib.rcParams["font.family"]) == ["sans-serif"]

# c2b) 离开屏障：撤回；下一个屏障无 TeX 时重新补上
matplotlib.rcdefaults()
matplotlib.rcParams["font.family"] = "sans-serif"
fig, ax = plt.subplots()
overrides.ensure_rcparams_fallback([fig])
assert len(matplotlib.rcParams["font.family"]) > 1
overrides.restore_rcparams_fallback()
assert list(matplotlib.rcParams["font.family"]) == ["sans-serif"]
overrides.restore_rcparams_fallback()  # 幂等
assert list(matplotlib.rcParams["font.family"]) == ["sans-serif"]
overrides.ensure_rcparams_fallback([fig])
assert len(matplotlib.rcParams["font.family"]) > 1

# c3) 脚本自己设的多项 family 不被我们动（有 TeX 时）；补过尾巴后脚本又改了值，也不被撤成旧值
matplotlib.rcdefaults()
matplotlib.rcParams["font.family"] = ["serif", "Some Fallback"]
fig, ax = plt.subplots()
ax.text(0.5, 0.5, "x", usetex=True)
overrides.ensure_rcparams_fallback([fig])
assert list(matplotlib.rcParams["font.family"]) == ["serif", "Some Fallback"]
matplotlib.rcdefaults()
matplotlib.rcParams["font.family"] = "sans-serif"
fig2, _ = plt.subplots()
overrides.ensure_rcparams_fallback([fig2])
matplotlib.rcParams["font.family"] = ["Script Own A", "Script Own B"]  # 脚本在屏障之间自己改了
_, ax3 = plt.subplots()
ax3.text(0.5, 0.5, "x", usetex=True)
overrides.ensure_rcparams_fallback([plt.gcf()])
assert list(matplotlib.rcParams["font.family"]) == ["Script Own A", "Script Own B"]

# d) 反方向：rcParams 开着 usetex 时，同图 usetex=False 的汉字走逐个 Text 补，仍画得出来
matplotlib.rcdefaults()
matplotlib.rcParams["text.usetex"] = True
fig, ax = plt.subplots()
ax.set_axis_off()
t = ax.text(0.5, 0.5, "中文", usetex=False)
overrides.ensure_rcparams_fallback([fig])
assert list(matplotlib.rcParams["font.family"]) == ["sans-serif"]
overrides.ensure_figure_fallback(fig)
assert overrides.cjk_fallback_tail()[0] in t.get_fontfamily(), t.get_fontfamily()
with warnings.catch_warnings():
    warnings.simplefilter("error")  # Glyph missing / findfont 都当错
    fig.canvas.draw()
print("OK")
"""


def test_rcparams_fallback_leaves_tex_font_family_alone(installed_cjk):
    """Celerite 零编辑漂移的根因：有 TeX 文字时 `font.family` 多了尾巴，TeX 文字度量变了。

    整个 rcParams 开 usetex、只有个别 Text 开 usetex 都要不动；同图 `usetex=False` 的汉字
    仍由逐个补的尾巴画出（不出方框）。无需 TeX：断言的是 rcParams 与 TexManager 的选族。
    """
    if not installed_cjk:
        pytest.skip("worker 的解释器找不到任何中日韩候选字体")
    out = subprocess.run(
        [WORKER_PY, "-c", _USETEX_DRIVER, str(ENGINE_DIR)],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    assert out.returncode == 0, out.stderr
    assert out.stdout.strip().endswith("OK")


def test_cjk_character_class_is_the_same_on_both_processes():
    """manifest（worker 侧）与 preflight（Flask 侧）各持一份「哪些字算中日韩」；
    两份必须字面相同，否则 worker 报成 `cjk_family` 的字，预检那边不认它是中文。"""
    man = (ROOT / "src/tavotto/engine/manifest.py").read_text(encoding="utf-8")
    pf = (ROOT / "src/tavotto/engine/preflight.py").read_text(encoding="utf-8")
    a = re.search(r'_CJK_CHAR = re\.compile\("(\[[^"]+\])"\)', man)
    b = re.search(r'_CJK = re\.compile\("(\[[^"]+\])"\)', pf)
    # 分段排（`mixedtext`）认的「外来字」也只能是这一类：多一份就是第三处各认一套
    mt = (ROOT / "src/tavotto/engine/mixedtext.py").read_text(encoding="utf-8")
    c = re.search(r'CJK_CHAR = re\.compile\("(\[[^"]+\])"\)', mt)
    assert a and b and c, (a, b, c)
    assert a.group(1) == b.group(1) == c.group(1)


#: 「我们打开的那张脸 == matplotlib 注册它时叫的名字」——跑在 worker 解释器里。
#:
#: 两侧独立：一侧是 matplotlib 自己的字体注册表（扫描时由 `ttfFontProperty`
#: 写下的 `name`），另一侧是 `manifest._ft_font` 现打开这个文件读回的
#: `family_name`。索引丢掉时后者会安静地退回第 0 张脸，而前者不会跟着错。
_FACE_PROBE = """\
import json, sys
sys.path.insert(0, sys.argv[1])
import matplotlib
matplotlib.use("Agg")
from matplotlib import font_manager
import manifest
rows = []
seen = set()
for e in font_manager.fontManager.ttflist:
    path = str(e.fname)
    idx = int(getattr(e, "index", 0) or 0)
    if (path, idx) in seen:
        continue
    seen.add((path, idx))
    if not path.lower().endswith((".ttc", ".otc")):
        continue
    f = manifest._ft_font(path, idx)
    rows.append(
        {
            "registered": str(e.name),
            "index": idx,
            "opened": None if f is None else str(f.family_name),
            "path": path,
        }
    )
print(json.dumps(rows, ensure_ascii=False))
"""


def test_font_collections_open_the_face_matplotlib_named_not_the_first_one():
    """字体集（`.ttc` / `.otc`）里的每张脸都要按**它自己的索引**打开。

    一个 `.ttc` 里装着好几张脸共用一个路径：matplotlib 3.11 起把它们各注册成
    一个名字（`Noto Sans CJK` 的 SC / TC / HK / JP / KR 全指向同一个
    `NotoSansCJK-Regular.ttc`），解析结果 `FontPath` 上带着 `.face_index`。
    丢掉那个索引不会报错，只会**读错一张脸**：请求 SC 拿回来的自称 JP。

    后果不在诊断的精度上，在问题面板上：`cjk_family` 报出一张用户没选、
    出版规范也不认的脸，`cjk-fallback-missing` 于是对着画得好好的中文亮红灯
    ——一句错的断言比没有断言更坏。实测环境：Debian trixie + fonts-noto-cjk +
    matplotlib 3.11.1（实验室 runner 与桌面内置 runtime 都是 3.11.x）。

    matplotlib 3.10 及以前只认字体集的第 0 张脸，索引恒为 0，这条判据在那些
    版本上恒真——**它咬人的地方是发行版真正跑的那一档**。
    """
    out = subprocess.run(
        [WORKER_PY, "-c", _FACE_PROBE, str(ENGINE_DIR)],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    assert out.returncode == 0, out.stderr
    rows = json.loads(out.stdout.strip().splitlines()[-1])
    if not rows:
        pytest.skip("worker 的解释器上一个字体集（.ttc/.otc）都没有：这条判据没有量的对象")
    wrong = [r for r in rows if r["opened"] != r["registered"]]
    assert not wrong, (
        f"{len(wrong)}/{len(rows)} 张脸打开的不是 matplotlib 注册的那一张"
        f"（索引丢了的典型形状是全部退回第 0 张）：\n  "
        + "\n  ".join(
            f"{r['registered']!r}(index={r['index']}) 打开后自称 {r['opened']!r} —— {r['path']}"
            for r in wrong[:8]
        )
    )


#: 脚本用 `FontProperties(fname=…)` 锁了一个**西文**字体文件（用户反馈：改图助手把
#: 全局字体改成 `fname="times.ttf"`，汉字全变方框）。DejaVu Serif 随 matplotlib 分发，
#: 三个平台都有，而且没有汉字字形——与 Times New Roman 同一个处境。
#: Positive fname fixtures require an unambiguous family-to-file round trip. Keep
#: CJK/system fallback fonts, but register only this Matplotlib's bundled DejaVu
#: faces for the two fixture families. This registry is private to each child;
#: no installed font or on-disk font cache is changed. The collision below tests
#: the deliberately unreleasable case with two actual, different font files.
_FNAME_FONT_FIXTURE = """\
import os
import matplotlib
from matplotlib import font_manager

TTF = os.path.join(matplotlib.get_data_path(), "fonts", "ttf")
font_manager.fontManager.ttflist = [
    e for e in font_manager.fontManager.ttflist
    if e.name not in {"DejaVu Serif", "DejaVu Sans"}
]
for name in sorted(os.listdir(TTF)):
    if name.endswith(".ttf") and (
        name.startswith("DejaVuSerif") or name.startswith("DejaVuSans-")
        or name == "DejaVuSans.ttf"
    ):
        font_manager.fontManager.addfont(os.path.join(TTF, name))
font_manager.fontManager._findfont_cached.cache_clear()
"""


FNAME_LIBRARY = (
    _FNAME_FONT_FIXTURE
    + """\
import os

import matplotlib
import matplotlib.pyplot as plt
from matplotlib.font_manager import FontProperties

TTF = os.path.join(matplotlib.get_data_path(), "fonts", "ttf")
REGULAR = FontProperties(fname=os.path.join(TTF, "DejaVuSerif.ttf"))
BOLD = FontProperties(fname=os.path.join(TTF, "DejaVuSerif-Bold.ttf"))


def main():
    fig, ax = plt.subplots(figsize=(4.0, 3.0), layout="constrained")
    ax.plot([0, 1], [0, 1])
    ax.set_title("中文标题", fontproperties=BOLD)
    ax.set_xlabel("时间 (s)", fontproperties=REGULAR)
    fig.savefig("FnameFig.pdf")
"""
)


def test_fname_locked_latin_font_still_gets_the_cjk_tail(tmp_path, installed_cjk):
    """fname 锁住的西文字体：正文仍是那个文件（族名、字重都对），汉字由尾巴画出。

    改造前 manifest 按族列表量（`['sans-serif', …尾巴]`），报「中文由回退链画出、
    没有缺字」，而图上画的是那一个文件的方框——问题面板一盏灯都不亮。
    """
    (tmp_path / "fig_fname.py").write_text(FNAME_LIBRARY, encoding="utf-8")
    w = pool.one_shot("fig_fname.py", str(tmp_path), ENTRY)
    try:
        w.ensure_built()
        resp = w.override("FnameFig", [])
        assert not resp.get("warnings"), resp["warnings"]
        man = resp["manifest"]
        pixels = []
        for ch in ("中", "文"):
            png = tmp_path / f"fname-{ch}.png"
            w.export(
                "FnameFig",
                [{"gid": "axes_0.title", "prop": "text", "value": ch}],
                str(png),
                "png",
                dpi=150,
            )
            with pymupdf.open(png) as doc:
                pixels.append(bytes(doc[0].get_pixmap().samples))
    finally:
        pool.discard(w)
    title = _el(man, "axes_0.title")
    xlabel = _el(man, "axes_0.xlabel")
    for e in (title, xlabel):
        assert e.get("face") == "DejaVu Serif", e  # 正文那张脸没换
        fam = next(f["value"] for f in e["editable"] if f["prop"] == "fontfamily")
        assert fam == "DejaVu Serif", fam  # 下拉里显示的是脚本锁的那个字体
    # 字重跟着文件走，而且是「粗细」下拉里选得中的那个名字
    weight = next(f for f in title["editable"] if f["prop"] == "weight")
    assert weight["value"] == "bold" and weight["value"] in weight["options"], weight
    if not installed_cjk:
        assert title.get("glyphs_missing") == list("中文标题"), title
        pytest.skip("worker 的解释器找不到任何中日韩候选字体：回退链为空，退回逐字报方框")
    for e in (title, xlabel):
        assert "glyphs_missing" not in e, e
        assert e.get("cjk_family") in installed_cjk, e
    assert pixels[0] != pixels[1]  # 「中」与「文」不是同一个方框


_FNAME_DRIVER = (
    _FNAME_FONT_FIXTURE
    + """\
import io, os, sys
sys.path.insert(0, sys.argv[1])
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.font_manager import FontProperties
import manifest
import overrides

TTF = os.path.join(matplotlib.get_data_path(), "fonts", "ttf")
cjk = bool(overrides.cjk_fallback_tail())


def png(fig):
    buf = io.BytesIO()
    fig.savefig(buf, format="png", dpi=100)
    return buf.getvalue()


def figure(text, path):
    fig = plt.figure(figsize=(2, 1))
    t = fig.text(0.1, 0.4, text, fontproperties=FontProperties(fname=path), fontsize=14)
    return fig, t


# a) 只有拉丁字的 fname 文字：换成族名前后**一个像素都不许变**（正文脸没换）
for name in ("DejaVuSerif.ttf", "DejaVuSerif-Bold.ttf", "DejaVuSerif-Italic.ttf"):
    fig, t = figure("Voltage 72.5 MPa", os.path.join(TTF, name))
    before = png(fig)
    assert overrides.ensure_figure_fallback(fig) >= 1
    assert t.get_fontproperties().get_file() is None, name
    assert png(fig) == before, name
    plt.close(fig)

# b) 同一份字节的拷贝（项目自带一份字体文件）也放得开
import shutil, tempfile
tmp = tempfile.mkdtemp()
copy = os.path.join(tmp, "my-serif.ttf")
shutil.copyfile(os.path.join(TTF, "DejaVuSerif.ttf"), copy)
fig, t = figure("电压 MPa", copy)
before = png(fig)
overrides.ensure_figure_fallback(fig)
assert t.get_fontproperties().get_file() is None
assert list(t.get_fontfamily())[0] == "DejaVu Serif", t.get_fontfamily()
if cjk:
    assert png(fig) != before  # 方框换成了真的汉字
plt.close(fig)

# c) 字重 / 字形归一到界面词表（「粗细」normal / bold、「字形」normal / italic）：
#    Oblique 的文件写成 italic、只有一张 Light / Black 脸的族写成 normal / bold，
#    仍然是同一个文件（像素逐字节相同）
from fontTools.ttLib import TTFont


def probe_face(family, sub, weight, base="DejaVuSerif.ttf"):
    font = TTFont(os.path.join(TTF, base))
    font["OS/2"].usWeightClass = weight
    names = {
        1: family,
        16: family,
        2: sub,
        17: sub,
        4: family + " " + sub,
        6: family.replace(" ", "") + "-" + sub,
    }
    for rec in font["name"].names:
        if rec.nameID in names:
            rec.string = names[rec.nameID]
    out = os.path.join(tmp, (family + "-" + sub + ".ttf").replace(" ", ""))
    font.save(out)
    return out


for path, style, weight in (
    (os.path.join(TTF, "DejaVuSans-Oblique.ttf"), "italic", "normal"),
    (probe_face("Tavotto Lone", "Light", 300), "normal", "normal"),
    (probe_face("Tavotto Lone Black", "Black", 900), "normal", "bold"),
):
    fig, t = figure("Voltage 72.5 MPa", path)
    before = png(fig)
    overrides.ensure_figure_fallback(fig)
    assert t.get_fontproperties().get_file() is None, path
    assert (t.get_fontstyle(), str(t.get_fontweight())) == (style, weight), path
    assert png(fig) == before, path
    plt.close(fig)

# 同族另有（装在系统里的）Regular：Light 按 normal 找回的是 Regular，换了就是另一张脸
# ——留着 fname
from matplotlib import font_manager

font_manager.fontManager.addfont(probe_face("Tavotto Pair", "Regular", 400))
fig, t = figure("Voltage", probe_face("Tavotto Pair", "Light", 300))
overrides.ensure_figure_fallback(fig)
assert t.get_fontproperties().get_file() is not None
plt.close(fig)

# i) Same family/style/weight, different bytes: a pre-existing face wins name
# resolution. Keep the requested file, its Latin pixels, and honest CJK facts.
first = probe_face("Tavotto Collision", "Regular", 400)
prior = os.path.join(tmp, "collision-prior.ttf")
shutil.copyfile(first, prior)
font_manager.fontManager.addfont(prior)
locked = probe_face("Tavotto Collision", "Regular", 400, base="DejaVuSans.ttf")
assert open(prior, "rb").read() != open(locked, "rb").read()
resolved = font_manager.findfont(
    FontProperties(family=["Tavotto Collision"], weight="normal"),
    fallback_to_default=False,
)
assert os.path.samefile(resolved, prior), "fixture: earlier equal-score face must win"
fig, t = figure("Voltage 72.5 MPa", locked)
before = png(fig)
overrides.ensure_figure_fallback(fig)
f = t.get_fontproperties().get_file()
assert f is not None and os.path.samefile(f, locked), "different bytes must stay locked"
assert png(fig) == before, "collision changed Latin pixels"
assert manifest._glyph_scan("中文", t.get_fontfamily(), f) == (["中", "文"], [], [])
assert manifest.font_faces("中文", t.get_fontfamily(), "dejavusans", f) == {
    "face": "Tavotto Collision"
}
plt.close(fig)

# d) 同一个相对 fname 在两个目录里是两个文件（native 会话两次 show 之间换了 cwd）：
#    缓存不许把前一个目录的那张脸交给后一个
for sub, name, weight in (("a", "DejaVuSerif.ttf", "normal"), ("b", "DejaVuSerif-Bold.ttf", "bold")):
    os.makedirs(os.path.join(tmp, sub, "fonts"))
    shutil.copyfile(os.path.join(TTF, name), os.path.join(tmp, sub, "fonts", "main.ttf"))
    os.chdir(os.path.join(tmp, sub))
    fig, t = figure("Voltage", os.path.join("fonts", "main.ttf"))
    overrides.ensure_figure_fallback(fig)
    assert t.get_fontproperties().get_file() is None, sub
    assert str(t.get_fontweight()) == weight, (sub, t.get_fontweight())
    plt.close(fig)

# manifest 的字形事实（face / 缺字 / cjk_family）也按文件本身缓存：放不开的相对 fname
# 在两个目录里是两张脸，报的必须是这一个目录里的那张
for sub, name, face in (("a", "DejaVuSerif.ttf", "DejaVu Serif"), ("b", "DejaVuSans.ttf", "DejaVu Sans")):
    shutil.copyfile(os.path.join(TTF, name), os.path.join(tmp, sub, "fonts", "locked.ttf"))
    os.chdir(os.path.join(tmp, sub))
    rel = os.path.join("fonts", "locked.ttf")
    assert manifest.font_faces("Voltage", [], "dejavusans", rel) == {"face": face}, sub

# f) 字体集 `.otc` 与 `.ttc` 一样放得开（manifest 早就按面索引读 `.otc`）
from fontTools.ttLib import TTCollection

coll = TTCollection()
coll.fonts = [
    TTFont(probe_face("Tavotto Collection", "Regular", 400)),
    TTFont(os.path.join(TTF, "DejaVuSans.ttf")),
]
otc = os.path.join(tmp, "collection.otc")
coll.save(otc)
fig, t = figure("Voltage 72.5 MPa", otc)
before = png(fig)
overrides.ensure_figure_fallback(fig)
assert t.get_fontproperties().get_file() is None, "otc 没放开"
assert list(t.get_fontfamily())[0] == "Tavotto Collection", t.get_fontfamily()
assert png(fig) == before
plt.close(fig)

# h) 字体集里**第 N 张脸**：3.11+ 的 `findfont` 给 `FontPath`（带 face_index），fname 原样
#    存着、渲染也读那一张。放开 / 缓存 / manifest 都得认这个索引——转成普通字符串就丢了，
#    会读第 0 张、把文字改写成第 0 张的族名。真实覆盖只在 matplotlib ≥ 3.11 的腿上；
#    更早的版本没有 FontPath（fname 只读第 0 张），只用带 face_index 的 str 子类核键与路径
ttc_coll = TTCollection()
ttc_coll.fonts = [
    TTFont(probe_face("Tavotto Face Zero", "Regular", 400)),
    TTFont(probe_face("Tavotto Face One", "Regular", 400, base="DejaVuSans.ttf")),
]
ttc = os.path.join(tmp, "two-faces.ttc")
ttc_coll.save(ttc)
from matplotlib import font_manager as _fm

FontPath = getattr(_fm, "FontPath", None)
if FontPath is not None:
    one = FontPath(ttc, 1)
    fig, t = figure("Voltage 72.5 MPa", one)
    before = png(fig)
    overrides.ensure_figure_fallback(fig)
    assert t.get_fontproperties().get_file() is None, "第 1 张脸没放开"
    assert list(t.get_fontfamily())[0] == "Tavotto Face One", t.get_fontfamily()
    assert png(fig) == before  # 仍是第 1 张脸画的
    plt.close(fig)
    # 两张脸同名同字重（按名字只找得回第 0 张）：第 1 张换成族名就是换了脸——留着 fname
    twin_coll = TTCollection()
    twin_coll.fonts = [
        TTFont(probe_face("Tavotto Twin", "Regular", 400)),
        TTFont(probe_face("Tavotto Twin", "Regular", 400, base="DejaVuSans.ttf")),
    ]
    twin = os.path.join(tmp, "twin.ttc")
    twin_coll.save(twin)
    fig, t = figure("Voltage", FontPath(twin, 1))
    overrides.ensure_figure_fallback(fig)
    assert t.get_fontproperties().get_file() is not None, "按名字找回的是第 0 张，不许放开"
    plt.close(fig)
    # 放不开时 manifest 报的也是第 1 张
    overrides._FILE_FACE[overrides.font_file_key(one)] = None
    assert manifest.font_faces("Voltage", [], "dejavusans", one) == {"face": "Tavotto Face One"}
else:
    class FontPath(str):  # 旧版 matplotlib：只核索引不在键与路径解析里丢掉
        face_index = 1

    one = FontPath(ttc)
assert overrides.font_file_key(one) != overrides.font_file_key(ttc)
assert overrides.font_file_key(one)[-1] == 1
assert manifest._resolved_font_paths([], one) == [(ttc, 1)]

# g) fname 放开替脚本 `addfont` 了一个新字体（或脚本自己 addfont）：从字体注册表派生的
#    缓存全部跟着失效——此前记下的「没装」、本机字体族列表都不许停在旧的注册表上
late = probe_face("Tavotto Late", "Regular", 400)
assert not overrides.font_installed("Tavotto Late")
assert "Tavotto Late" not in manifest.installed_font_families()
fig, t = figure("Voltage", late)
overrides.ensure_figure_fallback(fig)
assert t.get_fontproperties().get_file() is None
assert overrides.font_installed("Tavotto Late")
assert "Tavotto Late" in manifest.installed_font_families()
plt.close(fig)

own = probe_face("Tavotto Own", "Regular", 400)
assert not overrides.font_installed("Tavotto Own")
_fm.fontManager.addfont(own)
assert overrides.font_installed("Tavotto Own")
assert "Tavotto Own" in manifest.installed_font_families()

# e) 放不开的（按名字找不回同一个文件）：原样不动，manifest 照实按那个文件报缺字，
#    不许再说「回退链画出来了」
overrides._FILE_FACE[overrides.font_file_key(os.path.join(TTF, "DejaVuSans-Oblique.ttf"))] = None
fig, t = figure("电压 MPa", os.path.join(TTF, "DejaVuSans-Oblique.ttf"))
overrides.ensure_figure_fallback(fig)
f = t.get_fontproperties().get_file()
assert f is not None
gone, _subst, faces = manifest._glyph_scan(t.get_text(), t.get_fontfamily(), f)
assert gone == ["电", "压"] and faces == [], (gone, faces)
assert manifest.font_faces(t.get_text(), t.get_fontfamily(), "dejavusans", f) == {
    "face": "DejaVu Sans"
}
print("OK")
"""
)


def test_fname_release_keeps_latin_pixels_and_reports_unreleasable_honestly():
    """`overrides._release_font_file` 的几条边：

    * 拉丁字：换成族名前后 PNG 逐字节相同（正文那张脸、字重、字形都没换）；
    * 字节相同的拷贝（项目里自带的字体文件）也换得开；
    * Oblique / Light / Black 换成界面词表里的 italic / normal / bold，仍是同一个文件；
      归一之后会换到别的文件的（同族有 Regular 的 Light）留着 fname；
    * 相对 fname 换了 cwd 就是另一个文件，缓存按文件本身认；
    * 字体集 `.otc` 与 `.ttc` 一样放得开；
    * 放开时 `addfont` 了新字体（或脚本自己 addfont）：派生的字体缓存跟着失效；
    * 换不开的留着 fname，manifest 按那一个文件报缺字——不按族列表说「画出来了」。
    """
    out = subprocess.run(
        [WORKER_PY, "-c", _FNAME_DRIVER, str(ENGINE_DIR)],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    assert out.returncode == 0, out.stderr
    assert out.stdout.strip().endswith("OK")


# --- 公式与中文混排（摸底 T-001 / T-002）---------------------------------------
#
# 一行里只要有成对的 `$`，matplotlib 就把**这一行**交给 mathtext（逐行判，`Text._get_layout`）：`$` 外面的
# 「浓度」也只由正文第一张脸画，回退链不参与——脚本自己存的图里是 `¤¤ (μmol/L)`；同一段文字里没有 `$`
# 的行照常走回退链。Tavotto 渲染时分段排（`mixedtext`，ADR 0045 §7）：正文脸画不出的中日韩字连成的段
# 交给回退链。尺子是**导出的 PDF 文本层**（独立于 manifest 的判据）：manifest 报缺的字 == PDF
# 里读不回的字；装了中文字体时两边都应是「一个不缺」，没装时两边都应是「浓度」。两行标题
# 「中文标题\n$x$」第一行没有 `$`，由回退链画出、照旧不报（Codex #2167：整段按一个开关判，会把它也报成缺字）。

MIXED_LIBRARY = """\
import matplotlib.pyplot as plt


def main():
    fig, ax = plt.subplots(figsize=(4.0, 3.0), layout="constrained")
    ax.plot([0, 1], [0, 1])
    ax.set_title("中文标题\\n$x$")
    ax.set_ylabel("浓度 ($\\\\mu$mol/L)")
    ax.set_xlabel("time (s)")
    fig.savefig("MixFig.pdf")
"""


def test_mathtext_mixed_cjk_manifest_matches_what_the_pdf_shows(tmp_path, installed_cjk):
    figs = tmp_path / "mixed figs"
    figs.mkdir()
    (figs / "fig_mix.py").write_text(MIXED_LIBRARY, encoding="utf-8")
    w = pool.one_shot("fig_mix.py", str(figs), ENTRY)
    try:
        w.ensure_built()
        resp = w.override("MixFig", [])
        man = resp["manifest"]
        pdf = tmp_path / "mix.pdf"
        w.export("MixFig", [], str(pdf), "pdf")
    finally:
        pool.discard(w)
    with pymupdf.open(pdf) as doc:
        text = " ".join(p.get_text() for p in doc)
    ylabel = _el(man, "axes_0.ylabel")
    unread = [ch for ch in "浓度" if ch not in text]
    assert "mol/L" in text, text  # 公式段照旧由 mathtext 排出来
    issues = preflight.run(preflight.spec_from_manifest(man), profiles.load("lab-publication-v1"))
    hit = [i for i in issues if i["id"] == "glyph-missing"]
    if installed_cjk:
        # 分段排：「浓度」交给回退链里的中文脸，PDF 读得回、manifest 不报缺、报出由谁画
        assert unread == [], text
        assert "glyphs_missing" not in ylabel, ylabel
        assert ylabel.get("cjk_family") in installed_cjk, ylabel
        assert not hit, issues
    else:
        # 没有一张中文脸：切不切都是方框，两把尺子都说缺
        assert unread == ["浓", "度"], text
        assert ylabel.get("glyphs_missing") == unread, ylabel
        assert hit, issues
    # 反向对照：标题第一行没有 `$`，走普通文字路径，回退链接得住，仍然不报缺字、照报中文脸
    if installed_cjk:
        title = _el(man, "axes_0.title")
        assert "中文标题" in text
        assert "glyphs_missing" not in title, title
        assert title.get("cjk_family") in installed_cjk, title


_UNARMED_SCAN = """\
import json, sys
sys.path.insert(0, sys.argv[1])
import matplotlib
matplotlib.use("Agg")
import manifest, mixedtext, overrides
assert not mixedtext.armed()
fams = ["DejaVu Sans", *overrides.fallback_tail()]
gone, subst, cjk = manifest._glyph_scan("浓度 ($\\\\mu$mol/L)", fams, mathtext=True)
gone2, _, cjk2 = manifest._glyph_scan("浓度 ($\\\\mu$mol/L)", fams, mathtext=False)
print(json.dumps([gone, cjk, gone2, cjk2]))
"""


def test_unarmed_mathtext_scan_asks_the_primary_face(installed_cjk):
    """没有分段排的那一刻（脚本自己保存的样子）：整行 mathtext，`$` 外的汉字只问正文脸——
    链尾的中文脸画得出也轮不到它（T-001 的判法，manifest 在 `mixedtext` 未武装时用它）。"""
    if not installed_cjk:
        pytest.skip("worker 的解释器找不到任何中日韩候选字体")
    out = subprocess.run(
        [WORKER_PY, "-c", _UNARMED_SCAN, str(ENGINE_DIR)],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    assert out.returncode == 0, out.stderr
    gone, cjk, gone2, cjk2 = json.loads(out.stdout.strip().splitlines()[-1])
    assert gone == ["浓", "度"] and cjk == []
    assert gone2 == [] and cjk2 and cjk2[0] in installed_cjk
