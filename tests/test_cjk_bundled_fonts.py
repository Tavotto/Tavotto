"""图内中文：本机没有任何中文字体时回退到随包的 Noto Sans / Serif SC（ADR 0045 §8）。

判据的主语（谁的、哪个进程）：**worker 解释器里的 matplotlib 字体注册表**与它画出来的文字——不是父进程，也不是
字体文件在不在磁盘上。所以每条都在 worker 解释器的子进程里跑（本进程不 import matplotlib），并且**自己造世界**：
把注册表剥成只剩 matplotlib 自带字体（模拟干净的 Linux / 没装中文字体的 Windows 英文版，不依赖这台机器碰巧装了什么），
再决定「有没有系统中文字体」（往注册表里放一张假的 `Songti SC`）与「有没有随包字体」（`TAVOTTO_FONTS_DIR` 指向真目录或空目录）。

四把尺子互不当代理：
* 回退尾巴本身（`overrides.fallback_tail()` / `_family_chain`）——谁在链上、谁在前；
* matplotlib 按链逐字形解析的结果（`manifest.missing_glyphs`）——还缺哪些字；
* PDF 里嵌入的字体名与文本层（pymupdf 读回，独立于 matplotlib）；
* 渲染时有没有 `Glyph … missing from font(s)` 警告。

字体文件不进 git：目录里没有就是环境问题，**失败而不是 skip**（skip 看起来像绿）。
"""

from __future__ import annotations

import json
import os
import subprocess
import textwrap
from pathlib import Path

import pymupdf
import pytest

from tavotto.engine import pool
from tavotto.rendercore import fonts as rc_fonts

try:
    WORKER_PY = pool.find_worker_python()
except pool.WorkerError:
    WORKER_PY = None

pytestmark = pytest.mark.skipif(WORKER_PY is None, reason="找不到装有 matplotlib 的解释器")

ROOT = Path(__file__).resolve().parent.parent
ENGINE_DIR = ROOT / "src" / "tavotto" / "engine"
REAL_FONTS = Path(rc_fonts.fonts_dir())
NOTO_FILES = (
    "NotoSansSC-Regular.otf",
    "NotoSansSC-Bold.otf",
    "NotoSerifSC-Regular.otf",
    "NotoSerifSC-Bold.otf",
)

#: 在 worker 解释器里跑的脚手架：剥注册表 → 按参数造世界 → 执行 `BODY`（JSON 打到 stdout 最后一行）
PRELUDE = r"""
import json, os, sys, warnings
sys.path.insert(0, ENGINE_DIR)
import matplotlib
matplotlib.use("Agg")
from matplotlib import font_manager as fm
import matplotlib.pyplot as plt

# 1) 剥掉系统字体：注册表里只留 matplotlib 自带的
data = os.path.abspath(os.path.join(matplotlib.get_data_path(), "fonts"))
fm.fontManager.ttflist[:] = [e for e in fm.fontManager.ttflist if os.path.abspath(str(e.fname)).startswith(data)]
fm.fontManager._findfont_cached.cache_clear() if hasattr(fm.fontManager._findfont_cached, "cache_clear") else None
assert not any(e.name in ("Songti SC", "PingFang SC", "Microsoft YaHei", "Noto Sans CJK SC") for e in fm.fontManager.ttflist)

# 2) 要不要一张假的系统中文字体：用 matplotlib 自带的 DejaVu Sans 改个名字挂进去（常规 + 粗体）
if FAKE_SYSTEM_CJK:
    import dataclasses
    base = [e for e in fm.fontManager.ttflist if e.name == "DejaVu Sans" and e.style == "normal" and e.weight in (400, "normal", 700, "bold")]
    for e in base:
        fm.fontManager.ttflist.append(dataclasses.replace(e, name=FAKE_SYSTEM_CJK))
    fm.fontManager._findfont_cached.cache_clear() if hasattr(fm.fontManager._findfont_cached, "cache_clear") else None

import overrides, manifest
"""


def run_in_worker(
    body: str,
    tmp_path: Path,
    *,
    fonts_dir: Path | str | None = REAL_FONTS,
    fake_system_cjk: str | None = None,
    extra_env: dict | None = None,
) -> dict:
    env = {**os.environ, "MPLCONFIGDIR": str(tmp_path / "mpl"), "PYTHONIOENCODING": "utf-8"}
    env.pop("TAVOTTO_CJK_FALLBACK", None)
    env.pop("TAVOTTO_FONTS_DIR", None)
    if fonts_dir is not None:
        env["TAVOTTO_FONTS_DIR"] = str(fonts_dir)
    env.update(extra_env or {})
    code = (
        f"ENGINE_DIR = {str(ENGINE_DIR)!r}\nFAKE_SYSTEM_CJK = {fake_system_cjk!r}\nOUT = {str(tmp_path)!r}\n"
        + PRELUDE
        + textwrap.dedent(body)
    )
    run = subprocess.run(
        [WORKER_PY, "-c", code],
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=300,
    )
    assert run.returncode == 0, run.stderr[-3000:]
    return json.loads(run.stdout.strip().splitlines()[-1])


@pytest.fixture(scope="module", autouse=True)
def fonts_present():
    missing = [n for n in NOTO_FILES if not (REAL_FONTS / "noto" / n).is_file()]
    assert not missing, f"随包字体不在 {REAL_FONTS}（先 python scripts/fetch_fonts.py）：{missing}"


#: 一张带衬线 / 无衬线、常规 / 粗体中文的图，保存 PDF 并报告缺字、警告、回退链
FIGURE_BODY = r"""
def draw(family):
    plt.rcParams["font.family"] = family
    fig, ax = plt.subplots(figsize=(3, 2))
    ax.set_xlabel("处理组", fontweight="bold")
    ax.set_ylabel("产量(kg)")
    ax.set_xticks([0, 1]); ax.set_xticklabels(["对照", "高剂量"])
    ax.set_title("結果 abc 123", fontweight="bold")
    fig.tight_layout()  # 标题 / 轴标题要在画布内，PDF 文本层才读得到
    return fig

fig = draw(FAMILY)
overrides.ensure_figure_fallback(fig)
with warnings.catch_warnings(record=True) as caught:
    warnings.simplefilter("always")
    fig.savefig(os.path.join(OUT, "fig.pdf"))
    fig.savefig(os.path.join(OUT, "fig.png"), dpi=100)
from matplotlib.text import Text
texts = [t for t in fig.findobj(Text) if t.get_text()]
missing = {t.get_text(): manifest.missing_glyphs(t.get_text(), t.get_fontfamily()) for t in texts}
print(json.dumps({
    "tail": list(overrides.fallback_tail()),
    "chain": [str(f) for f in texts[0].get_fontfamily()],
    "missing": {k: v for k, v in missing.items() if v},
    "warnings": [str(w.message) for w in caught if "missing from font" in str(w.message)],
}))
"""


def pdf_fonts(path: Path) -> list[str]:
    doc = pymupdf.open(path)
    return sorted({f[3].split("+", 1)[-1] for f in doc[0].get_fonts()})


def pdf_text(path: Path) -> str:
    return pymupdf.open(path)[0].get_text()


@pytest.mark.parametrize(
    ("family", "want_font"),
    [(["STIXGeneral"], "NotoSerifSC"), (["DejaVu Sans"], "NotoSansSC")],
    ids=["serif-body", "sans-body"],
)
def test_without_any_system_cjk_font_the_bundled_noto_draws_the_hanzi(tmp_path, family, want_font):
    got = run_in_worker(f"FAMILY = {family!r}\n" + FIGURE_BODY, tmp_path)
    assert got["tail"][0] == "DejaVu Sans" and set(got["tail"][1:]) == {
        "Noto Sans SC",
        "Noto Serif SC",
    }
    assert got["missing"] == {}, got["missing"]
    assert got["warnings"] == [], got["warnings"]
    fonts = pdf_fonts(tmp_path / "fig.pdf")
    # 衬线正文配衬线中文、无衬线配无衬线；粗体字重（轴标题 / 标题）也是随包的粗体，不落到别的脸上
    assert f"{want_font}-Regular" in fonts and f"{want_font}-Bold" in fonts, fonts
    other = "NotoSansSC" if want_font == "NotoSerifSC" else "NotoSerifSC"
    assert not any(f.startswith(other) for f in fonts), fonts
    assert "LastResort" not in "".join(fonts), fonts
    layer = "".join(pdf_text(tmp_path / "fig.pdf").split())
    assert all(w in layer for w in ("处理组", "产量(kg)", "对照", "高剂量", "結果")), layer


def test_the_order_follows_the_body_family(tmp_path):
    got = run_in_worker(
        r"""
        def order(fam):
            chain = overrides._family_chain(fam)
            return [n for n in chain if n.startswith("Noto")]
        print(json.dumps({
            "serif_generic": order("serif"),
            "sans_generic": order("sans-serif"),
            "stix": order(["STIXGeneral"]),            # PANOSE 全 0：按名字认衬线
            "dejavu_serif": order(["DejaVu Serif"]),   # PANOSE 说衬线
            "dejavu_sans": order(["DejaVu Sans"]),     # PANOSE 说无衬线
            "missing_first": order(["No Such Face", "DejaVu Serif"]),  # 第一个画得出的才算
        }))
        """,
        tmp_path,
    )
    serif_first, sans_first = ["Noto Serif SC", "Noto Sans SC"], ["Noto Sans SC", "Noto Serif SC"]
    assert got == {
        "serif_generic": serif_first,
        "sans_generic": sans_first,
        "stix": serif_first,
        "dejavu_serif": serif_first,
        "dejavu_sans": sans_first,
        "missing_first": serif_first,
    }


def test_a_system_cjk_font_wins_and_the_bundled_fonts_are_never_registered(tmp_path):
    body = r"""
        before = len(fm.fontManager.ttflist)
        chains = {f: overrides._family_chain(f) for f in ("serif", "sans-serif")}
        print(json.dumps({
            "tail": list(overrides.fallback_tail()),
            "chains": chains,
            "registered": sorted({e.name for e in fm.fontManager.ttflist if e.name.startswith("Noto")}),
            "bundled_attempted": overrides._BUNDLED_CJK is not None,
            "added": len(fm.fontManager.ttflist) - before,
        }))
        """
    with_dir = run_in_worker(
        body, tmp_path / "a", fonts_dir=REAL_FONTS, fake_system_cjk="Songti SC"
    )
    # 对照：随包字体目录根本不存在时是「改动前」的行为
    without = run_in_worker(
        body, tmp_path / "b", fonts_dir=tmp_path / "nowhere", fake_system_cjk="Songti SC"
    )
    assert with_dir == without
    assert with_dir["tail"] == ["DejaVu Sans", "Songti SC"]
    assert (
        with_dir["registered"] == []
        and with_dir["bundled_attempted"] is False
        and with_dir["added"] == 0
    )
    assert all("Noto" not in n for chain in with_dir["chains"].values() for n in chain)


def test_ascii_figures_are_pixel_identical_with_and_without_the_bundled_fonts(tmp_path):
    body = r"""
    import hashlib
    fig, ax = plt.subplots(figsize=(3, 2))
    ax.plot([1, 2, 3], [2, 1, 3]); ax.set_xlabel("Dose (mg)", fontweight="bold"); ax.set_title("ctrl vs drugA")
    overrides.ensure_figure_fallback(fig)
    fig.savefig(os.path.join(OUT, "a.png"), dpi=100)
    fig.savefig(os.path.join(OUT, "a.pdf"))
    print(json.dumps({"png": hashlib.sha256(open(os.path.join(OUT, "a.png"), "rb").read()).hexdigest()}))
    """
    a = run_in_worker(body, tmp_path / "a", fonts_dir=REAL_FONTS)
    b = run_in_worker(body, tmp_path / "b", fonts_dir=tmp_path / "nowhere")
    assert a == b
    assert not any(f.startswith("Noto") for f in pdf_fonts(tmp_path / "a" / "a.pdf"))


def test_characters_outside_the_subset_are_still_reported_missing(tmp_path):
    got = run_in_worker(
        r"""
        fam = overrides._family_chain(["STIXGeneral"])
        print(json.dumps({
            "han": manifest.missing_glyphs("处理组对照", fam),
            "kana": manifest.missing_glyphs("ひらがなカタカナ", fam),
            "hangul": manifest.missing_glyphs("한국어", fam),
        }))
        """,
        tmp_path,
    )
    assert got["han"] == [] and got["kana"] == []
    assert got["hangul"] == ["한", "국", "어"]


def test_a_font_whose_bytes_are_not_the_allowlisted_ones_is_not_registered(tmp_path):
    fonts = tmp_path / "fonts"
    (fonts / "noto").mkdir(parents=True)
    for name in NOTO_FILES:
        (fonts / "noto" / name).write_bytes((REAL_FONTS / "noto" / name).read_bytes())
    tampered = fonts / "noto" / "NotoSansSC-Bold.otf"
    data = bytearray(tampered.read_bytes())
    data[-1] ^= 0xFF  # 一个字节：字体照样能开，但不再是 allowlist 登记的那份
    tampered.write_bytes(bytes(data))
    got = run_in_worker(
        r"""
        print(json.dumps({"tail": list(overrides.cjk_fallback_tail()),
                          "registered": sorted({e.name for e in fm.fontManager.ttflist if e.name.startswith("Noto")})}))
        """,
        tmp_path / "run",
        fonts_dir=fonts,
    )
    # 无衬线这一族少了一个字重 → 整族不用（不让粗体悄悄落到别的脸上）；衬线那一族字节都对，照用
    assert got == {"tail": ["Noto Serif SC"], "registered": ["Noto Serif SC"]}


def test_missing_font_directory_degrades_to_the_old_behaviour(tmp_path):
    got = run_in_worker(
        r"""
        print(json.dumps({"tail": list(overrides.fallback_tail())}))
        """,
        tmp_path,
        fonts_dir=tmp_path / "nowhere",
    )
    assert got == {"tail": ["DejaVu Sans"]}


def test_the_diagnostic_switch_still_means_no_cjk_at_all(tmp_path):
    got = run_in_worker(
        r"""
        print(json.dumps({"tail": list(overrides.fallback_tail()),
                          "registered": [e.name for e in fm.fontManager.ttflist if e.name.startswith("Noto")]}))
        """,
        tmp_path,
        extra_env={"TAVOTTO_CJK_FALLBACK": "0"},
    )
    assert got == {"tail": ["DejaVu Sans"], "registered": []}


def test_names_and_env_agree_with_the_font_policy(tmp_path):
    """随包字体族名、环境变量名与字体政策（allowlist / `rendercore.fonts`）同源。"""
    allow = json.loads(
        (ROOT / "src/tavotto/rendercore/fonts_allowlist.json").read_text(encoding="utf-8")
    )
    got = run_in_worker(
        r"""
        from matplotlib.ft2font import FT2Font
        names = {}
        for key, fam in overrides.BUNDLED_CJK_FAMILIES.items():
            names[key] = fam
        faces = {}
        for fn in %r:
            f = FT2Font(os.path.join(%r, "noto", fn))
            faces[fn] = f.family_name
        print(json.dumps({"names": names, "faces": faces, "env": overrides.BUNDLED_FONTS_ENV}))
        """
        % (list(NOTO_FILES), str(REAL_FONTS)),
        tmp_path,
    )
    assert got["env"] == rc_fonts.ENV_FONTS_DIR
    by_file = {
        Path(f["file"]).name: f for f in allow["faces"].values() if f["family"] in got["names"]
    }
    assert set(by_file) == set(NOTO_FILES)
    for fn, f in by_file.items():
        assert got["faces"][fn] == got["names"][f["family"]]


def test_registry_readers_see_the_same_registry_whichever_asks_first(tmp_path):
    """反例（CI 上 `test_production_native_svg_v2_keeps_complete_edits_...` 红过）：随包字体的注册是懒的，先读注册表的
    manifest（`font_families`）没有 Noto、后读的有，同一张图的两次渲染就不相等。读注册表的入口必须先把「注册不注册」定下来。"""
    body = r"""
    first = list(manifest.installed_font_families())   # 先读注册表，再算回退尾巴
    tail = list(overrides.fallback_tail())
    second = list(manifest.installed_font_families())
    print(json.dumps({"same": first == second, "has_noto_first": "Noto Serif SC" in first, "tail": tail}))
    """
    got = run_in_worker(body, tmp_path)
    assert got["same"] is True and got["has_noto_first"] is True
    # 系统有中文字体时同样一致，且没有 Noto
    sys_world = run_in_worker(body, tmp_path / "s", fake_system_cjk="Songti SC")
    assert sys_world["same"] is True and sys_world["has_noto_first"] is False
