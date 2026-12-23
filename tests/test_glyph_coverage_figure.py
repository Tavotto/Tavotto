"""图内文字的字形覆盖（Prompt 14）：**方框要变成一条问题，不是一块黑**。

改造前这条路上没有任何判据：脚本写死一个 Times New Roman、标签里有 `×10⁵`，
matplotlib 会把 `⁵` `⁻` 画成 .notdef 方框（实测三个字符画出来的暗像素数一模
一样——那就是同一个空心框），链路全通、渲染成功、界面一句话都不说。

本进程不 import matplotlib：worker 经 `pool.one_shot()` 起在科学栈解释器里。

**本文件量的是「方框被报成问题」这条路**，所以 worker 跑在中日韩回退链关掉的
世界里（`TAVOTTO_CJK_FALLBACK=0`，只留 DejaVu Sans 那一段尾巴）：装了中文字体的
机器上汉字本来就不再是方框（ADR 0045），不关掉的话这里的断言量的是「这台机器
装没装字体」，不是判据。回退链自己的兑现凭据在 `tests/test_cjk_figure_text.py`。
"""

import subprocess

import pytest

from tavotto.engine import pool

try:
    WORKER_PY = pool.find_worker_python()
except pool.WorkerError:
    WORKER_PY = None

pytestmark = pytest.mark.skipif(
    WORKER_PY is None, reason="找不到装有 matplotlib 的解释器（TAVOTTO_WORKER_PYTHON）"
)


@pytest.fixture(autouse=True)
def _no_cjk_tail(monkeypatch):
    """worker 在测试函数体内才起，所以这里设的环境变量它继承得到。"""
    monkeypatch.setenv("TAVOTTO_CJK_FALLBACK", "0")


SCRIPT_NAME = "fig_glyphs.py"
ENTRY = "main"
STEM = "GlyphFig"

LIBRARY = """\
import matplotlib.pyplot as plt


def main():
    fig, ax = plt.subplots(figsize=(4.0, 3.0))
    ax.plot([0, 1], [0, 1])
    ax.plot([0, 1], [1, 0], label="\\u6837\\u54c1 B")
    ax.set_xlabel("Flux (A m\\u207b\\u00b2)")
    ax.set_ylabel("\\u6d53\\u5ea6 (mg/L)")
    ax.set_title("Plain ASCII title")
    ax.set_xticks([0, 1])
    ax.set_xticklabels(["\\u96f6", "\\u00d710\\u2075"])
    ax.legend()
    fig.savefig("GlyphFig.pdf")
"""


@pytest.fixture(scope="module")
def library(tmp_path_factory):
    figs = tmp_path_factory.mktemp("glyph-figures")
    (figs / SCRIPT_NAME).write_text(LIBRARY, encoding="utf-8")
    return figs


def _manifest(figs, patches=()):
    w = pool.one_shot(SCRIPT_NAME, str(figs), ENTRY)
    try:
        w.ensure_built()
        resp = w.override(STEM, list(patches))
        assert not resp.get("warnings"), resp["warnings"]
        return resp["manifest"]
    finally:
        pool.discard(w)


def _el(man, gid):
    return next(e for e in man["elements"] if e["gid"] == gid)


def test_default_family_draws_the_scientific_characters(library):
    """默认族（DejaVu 那一套）盖得住科学字符——这一条是**对照**。

    没有它的话，下面那条「换成 Times New Roman 就缺字」既可能是字体的问题，
    也可能是判据把所有非 ASCII 都报成缺字，两者分不开。
    """
    man = _manifest(library)
    assert "glyphs_missing" not in _el(man, "axes_0.xlabel")


def test_ascii_only_text_never_reports_glyph_trouble(library):
    man = _manifest(library)
    title = _el(man, "axes_0.title")
    assert "glyphs_missing" not in title
    assert "glyphs_fallback" not in title


def test_cjk_label_reports_the_characters_that_come_out_as_boxes(library):
    """中文轴标题在 DejaVu 上是方框——**逐字列出来**，不是一句「有问题」。

    问题面板要把它们摆给用户看：说得出是哪几个字，用户才知道该换字体还是
    改文案。
    """
    man = _manifest(library)
    gone = _el(man, "axes_0.ylabel").get("glyphs_missing")
    assert gone == ["浓", "度"]


def test_tick_labels_and_legend_text_are_measured_too(library):
    """判据按**是不是 Text** 走，所以刻度文字与图例文字自动在内。

    这条是那句话的凭据：漏掉哪一类的表现都是「那一类的方框没人报」，而刻度
    文字恰恰是最容易出现 `×10⁵` 与中文单位的地方。

    用**中文**而不是 `⁵` 来量：默认族画得出 `⁵`、画不出汉字，于是这条断言在
    每台机器上都成立，不依赖 Times New Roman 装没装。
    """
    man = _manifest(library)
    tick = next(
        (e for e in man["elements"] if e["role"] == "ticklabel" and "零" in e.get("label", "")),
        None,
    )
    legend = next(
        (e for e in man["elements"] if e["role"] == "legend_text" and "样" in e.get("label", "")),
        None,
    )
    assert tick is not None and legend is not None, "刻度 / 图例文字没进元素树"
    assert tick.get("glyphs_missing") == ["零"]
    assert legend.get("glyphs_missing") == ["样", "品"]


@pytest.fixture(scope="module", params=["STIXGeneral", "Times New Roman"])
def named_primary(request):
    """在 worker 的解释器里单独问 FreeType。不能用被测的缺字报告决定是否跳过。"""
    family = request.param
    probe = """
import sys
from matplotlib import font_manager as fm
try:
    path = fm.findfont(fm.FontProperties(family=[sys.argv[1]]), fallback_to_default=False)
except ValueError:
    print("absent")
else:
    print("covered" if fm.get_font(path).get_char_index(0x207B) else "fallback")
"""
    status = subprocess.run(
        [WORKER_PY, "-c", probe, family],
        capture_output=True,
        check=True,
        encoding="utf-8",
        errors="replace",
        timeout=60,
    ).stdout.strip()
    if family == "Times New Roman" and status == "absent":
        pytest.skip("worker 解释器的字体表里没有 Times New Roman")
    assert status in {"covered", "fallback"}
    if family == "STIXGeneral":
        # matplotlib 自带的对照字体：必须走到真正的逐字形回退，所有平台都要测。
        assert status == "fallback"
    return family, status == "fallback"


def test_named_family_without_the_glyphs_reports_them(library, named_primary):
    """用户选的族不变，主字体缺少的上标负号必须报告，已有的不能误报。"""
    family, needs_fallback = named_primary
    man = _manifest(library, [{"gid": "axes_0.xlabel", "prop": "fontfamily", "value": family}])
    el = _el(man, "axes_0.xlabel")
    reported = set(el.get("glyphs_missing") or []) | set(el.get("glyphs_fallback") or [])
    assert ("⁻" in reported) == needs_fallback
    fam = next(f["value"] for f in el["editable"] if f["prop"] == "fontfamily")
    assert fam == family


def test_fallback_tail_keeps_the_glyphs_out_of_the_missing_list(library, named_primary):
    """DejaVu Sans 尾巴盖得住上标负号，即使主字体缺它也不许画方框。"""
    family, needs_fallback = named_primary
    man = _manifest(library, [{"gid": "axes_0.xlabel", "prop": "fontfamily", "value": family}])
    el = _el(man, "axes_0.xlabel")
    assert "⁻" not in (el.get("glyphs_missing") or [])
    assert ("⁻" in (el.get("glyphs_fallback") or [])) == needs_fallback
