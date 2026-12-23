"""图内中文：系统中文字体画不全时，缺的字由随包的 Noto Sans / Serif SC 补（ADR 0045 §8）。

判据的主语（谁的、哪个进程）：**worker 解释器里的 matplotlib 字体注册表**与它画出来的文字——不是父进程，也不是
字体文件在不在磁盘上。所以每条都在 worker 解释器的子进程里跑（本进程不 import matplotlib），并且**自己造世界**：
把注册表剥成只剩 matplotlib 自带字体（模拟干净的 Linux / 没装中文字体的 Windows 英文版，不依赖这台机器碰巧装了什么），
再决定「有没有系统中文字体、它画得全不全」与「有没有随包字体」（`TAVOTTO_FONTS_DIR` 指向真目录或空目录）。
系统中文字体是**封闭的假字体**：用 fontTools 从随包 Noto 里切出来、改了族名（候选名单里的真名，如 `Malgun Gothic`），
不依赖这台机器碰巧装了什么——CI 与本机是同一个世界。

四把尺子互不当代理，**都不靠文本提取**（PDF 文本层在 Type 3 / 旧版 matplotlib 上读不回汉字，而字其实画了；
反过来文本层读得回也不说明画的是字形而不是方框）：
* 回退尾巴本身（`overrides.fallback_tail()` / `_family_chain`）——谁在链上、谁在前；
* **逐字**的字形解析（`_text_helpers.layout`，渲染器自己用的那条路）——每个字由哪个字体文件画、glyph id 不是 0（.notdef）；
* matplotlib 按链逐字形解析的结果（`manifest.missing_glyphs`）——还缺哪些字；
* PDF 里嵌入的字体名（pymupdf 读回）与渲染时有没有 `Glyph … missing from font(s)` 警告。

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

# 2) 假的系统中文字体（封闭，不依赖本机）：文件由 fontTools 从随包 Noto 切出 / 改名（见 `make_fake_font`）
for _f in FAKE_FONT_FILES:
    fm.fontManager.addfont(_f)
# 2b) 或者用 matplotlib 自带的 DejaVu Sans 改个名字挂进去（只用来占一个候选名，它一个汉字也画不出）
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
    fake_files: tuple[Path, ...] = (),
    extra_env: dict | None = None,
) -> dict:
    env = {**os.environ, "MPLCONFIGDIR": str(tmp_path / "mpl"), "PYTHONIOENCODING": "utf-8"}
    env.pop("TAVOTTO_CJK_FALLBACK", None)
    env.pop("TAVOTTO_FONTS_DIR", None)
    if fonts_dir is not None:
        env["TAVOTTO_FONTS_DIR"] = str(fonts_dir)
    env.update(extra_env or {})
    code = (
        f"ENGINE_DIR = {str(ENGINE_DIR)!r}\nFAKE_SYSTEM_CJK = {fake_system_cjk!r}\n"
        f"FAKE_FONT_FILES = {[str(f) for f in fake_files]!r}\nOUT = {str(tmp_path)!r}\n"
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


def make_fake_font(src: Path, family: str, out: Path, text: str | None = None) -> Path:
    """封闭的「系统中文字体」：把随包 Noto 切成只含 `text` 里那些字（`text=None` 不切，整张保留），改成 `family` 这个族名。
    名字用候选名单里的真名（`overrides.CJK_FALLBACK_CANDIDATES`），所以它走的是真实的候选 → 探测 → 覆盖判定那条路。"""
    from fontTools import subset, ttLib

    font = ttLib.TTFont(str(src))
    if text is not None:
        opts = subset.Options()
        opts.name_IDs = ["*"]
        opts.layout_features = []
        subsetter = subset.Subsetter(opts)
        subsetter.populate(text=text)
        subsetter.subset(font)
    ps = family.replace(" ", "")
    for rec in font["name"].names:
        if rec.nameID in (1, 4, 16):
            rec.string = family
        elif rec.nameID in (2, 17):
            rec.string = "Regular"
        elif rec.nameID == 6:
            rec.string = ps + "-Regular"
        elif rec.nameID == 3:
            rec.string = ps + ";fake"
    if "CFF " in font:
        font["CFF "].cff.fontNames = [ps + "-Regular"]
    font.save(str(out))
    return out


#: 缺字的系统字体只有这三个字（其余汉字它画不出）
PARTIAL_TEXT = "处理组"


@pytest.fixture(scope="module")
def fake_fonts(tmp_path_factory):
    d = tmp_path_factory.mktemp("fakefonts")
    sans = REAL_FONTS / "noto" / "NotoSansSC-Regular.otf"
    return {
        # 一台只有日文 / 韩文那一张（Malgun Gothic）的机器：这里让它只会画三个简体字，其余落到 Noto
        "partial": make_fake_font(sans, "Malgun Gothic", d / "fake-partial.otf", PARTIAL_TEXT),
        # 一台中文字体画得全的机器：整张 Noto Sans SC 改个名字（覆盖随包字体的全部汉字）
        "complete": make_fake_font(sans, "Songti SC", d / "fake-complete.otf"),
    }


#: 一张带衬线 / 无衬线、常规 / 粗体中文的图，保存 PDF 并报告缺字、警告、回退链
FIGURE_BODY = r"""
def glyph_faces(text, family, weight):
    # 渲染器自己用的那条逐字解析（`_text_helpers.layout`）：每个字由哪个字体文件画、glyph id（0 = .notdef 方框）
    from matplotlib import _text_helpers
    prop = fm.FontProperties(family=family, weight=weight)
    font = fm.get_font(fm.fontManager._find_fonts_by_props(prop))
    return [[it.char, os.path.basename(str(it.ft_object.fname)), getattr(it, "glyph_index", None) if hasattr(it, "glyph_index") else it.glyph_idx] for it in _text_helpers.layout(text, font)]

def draw(family):
    plt.rcParams["pdf.fonttype"] = 42  # 与引擎导出同一个值（`figsession.EXPORT_FONTTYPE`）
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
faces = {t.get_text(): glyph_faces(t.get_text(), t.get_fontfamily(), t.get_fontweight()) for t in texts}
print(json.dumps({
    "tail": list(overrides.fallback_tail()),
    "chain": [str(f) for f in texts[0].get_fontfamily()],
    "faces": faces,
    "missing": {k: v for k, v in missing.items() if v},
    "warnings": [str(w.message) for w in caught if "missing from font" in str(w.message)],
}))
"""


def pdf_fonts(path: Path) -> list[str]:
    doc = pymupdf.open(path)
    return sorted({f[3].split("+", 1)[-1] for f in doc[0].get_fonts()})


def hanzi_faces(got: dict) -> dict[str, str]:
    """{汉字: 画它的字体文件}；glyph id 为 0（.notdef 方框）当场失败。同一个字在两处被不同字体画也当场失败。"""
    out: dict[str, str] = {}
    for items in got["faces"].values():
        for ch, fname, gid in items:
            if ord(ch) < 0x2E80:
                continue
            assert gid != 0, f"{ch!r} 在 {fname} 里是 .notdef（方框）"
            assert out.setdefault(ch, fname) == fname, (ch, out[ch], fname)
    return out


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
    # 逐字：每个汉字都由随包 Noto 画、glyph id 不是 .notdef；衬线正文配衬线中文、无衬线配无衬线
    faces = hanzi_faces(got)
    assert set("处理组产量对照高剂量結果") <= set(faces), faces
    assert all(f.startswith(want_font) for f in faces.values()), faces
    fonts = pdf_fonts(tmp_path / "fig.pdf")
    # 粗体字重（轴标题 / 标题）也是随包的粗体，不落到别的脸上
    assert f"{want_font}-Regular" in fonts and f"{want_font}-Bold" in fonts, fonts
    other = "NotoSansSC" if want_font == "NotoSerifSC" else "NotoSerifSC"
    assert not any(f.startswith(other) for f in fonts), fonts
    assert "LastResort" not in "".join(fonts), fonts


@pytest.mark.parametrize(
    ("family", "noto"),
    [(["STIXGeneral"], "NotoSerifSC"), (["DejaVu Sans"], "NotoSansSC")],
    ids=["serif-body", "sans-body"],
)
def test_a_system_font_that_lacks_some_hanzi_keeps_its_glyphs_and_noto_fills_only_the_gaps(
    tmp_path, fake_fonts, family, noto
):
    """反例（Codex 对 #2617）：只装了一张缺字的中文字体（日文 / 韩文那一张）时，随包 Noto 不补，缺的字成方框——
    而 PDF 文本层里仍读得出那几个字，只看文本提取会判成通过。这里逐字看是谁画的。"""
    body = f"FAMILY = {family!r}\n" + FIGURE_BODY
    got = run_in_worker(body, tmp_path / "a", fake_files=(fake_fonts["partial"],))
    # 系统字体在前、Noto 在最后
    assert got["tail"][:2] == ["DejaVu Sans", "Malgun Gothic"], got["tail"]
    assert set(got["tail"][2:]) == {"Noto Sans SC", "Noto Serif SC"}, got["tail"]
    assert got["missing"] == {} and got["warnings"] == [], (got["missing"], got["warnings"])
    faces = hanzi_faces(got)
    fake = fake_fonts["partial"].name
    # 系统字体画得出的字保持原样（即使 Noto 也画得出）；只有它缺的字才由 Noto 接手
    assert {ch for ch, f in faces.items() if f == fake} == set(PARTIAL_TEXT), faces
    assert all(f.startswith(noto) for ch, f in faces.items() if ch not in PARTIAL_TEXT), faces
    fonts = pdf_fonts(tmp_path / "a" / "fig.pdf")
    assert "MalgunGothic-Regular" in fonts and any(f.startswith(noto) for f in fonts), fonts
    # 对照：没有随包字体就是改动前的行为——缺的字成方框，也被诊断如实报出（数据页那句提示据此出现）
    before = run_in_worker(
        body, tmp_path / "b", fonts_dir=tmp_path / "nowhere", fake_files=(fake_fonts["partial"],)
    )
    assert before["tail"] == ["DejaVu Sans", "Malgun Gothic"]
    assert before["missing"].get("产量(kg)") == ["产", "量"], before["missing"]
    assert before["warnings"], "方框要伴随 matplotlib 的 Glyph missing 警告"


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


def test_a_system_cjk_font_that_draws_everything_wins_and_the_bundled_fonts_are_never_registered(
    tmp_path, fake_fonts
):
    """系统中文字体画得全（覆盖随包字体在 GBK 范围内的全部字）：什么都不注册，行为与没有随包字体时逐字相同。"""
    body = r"""
        before = len(fm.fontManager.ttflist)
        chains = {f: overrides._family_chain(f) for f in ("serif", "sans-serif")}
        print(json.dumps({
            "tail": list(overrides.fallback_tail()),
            "chains": chains,
            "registered": sorted({e.name for e in fm.fontManager.ttflist if e.name.startswith("Noto")}),
            "bundled": list(overrides.bundled_cjk_families()),
            "families": list(manifest.installed_font_families()),
            "added": len(fm.fontManager.ttflist) - before,
        }))
        """
    fakes = (fake_fonts["complete"],)
    with_dir = run_in_worker(body, tmp_path / "a", fonts_dir=REAL_FONTS, fake_files=fakes)
    # 对照：随包字体目录根本不存在时是「改动前」的行为
    without = run_in_worker(body, tmp_path / "b", fonts_dir=tmp_path / "nowhere", fake_files=fakes)
    assert with_dir == without
    assert with_dir["tail"] == ["DejaVu Sans", "Songti SC"]
    assert with_dir["registered"] == [] and with_dir["bundled"] == [] and with_dir["added"] == 0
    assert all("Noto" not in n for chain in with_dir["chains"].values() for n in chain)


@pytest.mark.parametrize("world", ["no-system-font", "partial-system-font", "complete-system-font"])
def test_figures_without_cjk_are_identical_with_and_without_the_bundled_fonts(
    tmp_path, fake_fonts, world
):
    """没有汉字的图：PNG、PDF、SVG（文字转路径）逐字节与没有随包字体时相同——不论这台机器有没有、全不全中文字体。
    唯一的差别是「保留文字」的 SVG（`svg.fonttype=none`）里 font-family 列表多了随包的两个名字，且排在 `sans-serif`
    之后（CSS 里通用族之后的名字永远轮不到），所以不改变任何一个字怎么画。"""
    fakes = {
        "no-system-font": (),
        "partial-system-font": (fake_fonts["partial"],),
        "complete-system-font": (fake_fonts["complete"],),
    }[world]
    body = r"""
    import hashlib, io
    out = {}
    for ft in ("path", "none"):
        plt.rcParams["svg.fonttype"] = ft
        plt.rcParams["svg.hashsalt"] = "tavotto"
        plt.rcParams["pdf.fonttype"] = 42
        fig, ax = plt.subplots(figsize=(3, 2))
        ax.plot([1, 2, 3], [2, 1, 3]); ax.set_xlabel("Dose (mg)", fontweight="bold"); ax.set_title("ctrl vs drugA µ α $x^2$")
        overrides.ensure_figure_fallback(fig)
        for fmt, meta in (("png", None), ("pdf", {"CreationDate": None}), ("svg", {"Date": None})):
            buf = io.BytesIO(); fig.savefig(buf, format=fmt, dpi=100, metadata=meta)
            out[ft + "." + fmt] = buf.getvalue().decode("latin-1") if fmt == "svg" else hashlib.sha256(buf.getvalue()).hexdigest()
        plt.close(fig)
    print(json.dumps(out))
    """
    a = run_in_worker(body, tmp_path / "a", fonts_dir=REAL_FONTS, fake_files=fakes)
    b = run_in_worker(body, tmp_path / "b", fonts_dir=tmp_path / "nowhere", fake_files=fakes)
    for key in ("path.png", "path.pdf", "path.svg", "none.png", "none.pdf"):
        assert a[key] == b[key], key
    appended = ", 'Noto Sans SC', 'Noto Serif SC'"
    if world == "complete-system-font":
        assert a["none.svg"] == b["none.svg"]  # 什么都没注册
    else:
        assert appended in a["none.svg"] and appended not in b["none.svg"]
        assert a["none.svg"].replace(appended, "") == b["none.svg"]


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


@pytest.mark.parametrize(
    ("world", "has_noto"),
    [("none", True), ("partial", True), ("complete", False)],
)
def test_registry_readers_see_the_same_registry_whichever_asks_first(
    tmp_path, fake_fonts, world, has_noto
):
    """反例（CI 上 `test_production_native_svg_v2_keeps_complete_edits_...` 红过）：随包字体的注册是懒的，先读注册表的
    manifest（`font_families`）没有 Noto、后读的有，同一张图的两次渲染就不相等。读注册表的入口必须先把「注册不注册」定下来。"""
    body = r"""
    first = list(manifest.installed_font_families())   # 先读注册表，再算回退尾巴
    tail = list(overrides.fallback_tail())
    second = list(manifest.installed_font_families())
    print(json.dumps({"same": first == second, "has_noto_first": "Noto Serif SC" in first, "tail": tail}))
    """
    fakes = () if world == "none" else (fake_fonts[world],)
    got = run_in_worker(body, tmp_path, fake_files=fakes)
    assert got["same"] is True and got["has_noto_first"] is has_noto


def test_the_decision_is_made_once_before_the_first_registry_read_in_every_order(
    tmp_path, fake_fonts
):
    """同一台机器、同一张图：不论先问 `font_installed`、`installed_font_families` 还是回退尾巴，注册表与尾巴都一样。"""
    orders = {
        "tail": "overrides.fallback_tail(); manifest.installed_font_families(); overrides.font_installed('DejaVu Sans')",
        "families": "manifest.installed_font_families(); overrides.fallback_tail()",
        "installed": "overrides.font_installed('DejaVu Sans'); overrides.fallback_tail(); manifest.installed_font_families()",
    }
    seen = []
    for first in orders.values():
        body = f"""
        {first}
        print(json.dumps({{"tail": list(overrides.fallback_tail()), "families": list(manifest.installed_font_families()),
                          "registered": len(fm.fontManager.ttflist)}}))
        """
        seen.append(
            run_in_worker(body, tmp_path / str(len(seen)), fake_files=(fake_fonts["partial"],))
        )
    assert seen[0] == seen[1] == seen[2]


@pytest.mark.parametrize("combine", [False, True])
def test_full_gbk_coverage_needs_no_bundled_font_reads(tmp_path, combine):
    """任何随包覆盖都只是 GBK 的子集。系统已覆盖全集时，首开不应读那四个大文件。"""
    got = run_in_worker(
        f"combine = {combine!r}\n"
        + r"""
checked = []
real_hash = overrides._sha256_of
def digest(path):
    checked.append(os.path.basename(path))
    return real_hash(path)
overrides._sha256_of = digest
gbk = overrides._gbk_chars()
assert len(gbk) > 20000
system = ("First", "Second")
asked = []
def locate(props, *, fallback_to_default):
    assert fallback_to_default is False
    name, = props.get_family()
    asked.append(name)
    return name
fm.findfont = locate
real_map = overrides._charmap_of
def codepoints(path, index=0):
    if path == "First":
        return set(gbk) - ({ord("浓")} if combine else set())
    if path == "Second":
        return {ord("浓")}
    return real_map(path, index)
overrides._charmap_of = codepoints
tail = overrides._decide_bundled(system)
print(json.dumps({"tail": tail, "checked": checked, "asked": asked}))
""",
        tmp_path,
    )
    assert got == {
        "tail": [],
        "checked": [],
        "asked": ["First", "Second"] if combine else ["First"],
    }


def test_unreadable_system_face_still_requires_verified_bundled_fonts(tmp_path):
    got = run_in_worker(
        r"""
        checked = []
        real_hash = overrides._sha256_of
        def digest(path):
            checked.append(os.path.basename(path))
            return real_hash(path)
        overrides._sha256_of = digest
        real_map = overrides._charmap_of
        def codepoints(path, index=0):
            if str(path).endswith(".ttf"):
                raise OSError("cannot read the system font")
            return real_map(path, index)
        overrides._charmap_of = codepoints
        tail = overrides.cjk_fallback_tail()
        print(json.dumps({"checked": sorted(checked), "tail": tail}))
        """,
        tmp_path,
        fake_system_cjk="Malgun Gothic",
    )
    assert got["checked"] == sorted(NOTO_FILES)
    assert got["tail"] == ["Malgun Gothic", "Noto Sans SC", "Noto Serif SC"]


def test_cjk_candidate_lookup_tracks_registration_and_aliases(tmp_path, fake_fonts):
    """从空的系统列表开始，精确解析已登记的候选与通用族。后装的系统字体要生效。"""
    result = run_in_worker(
        f"FILE = {str(fake_fonts['partial'])!r}\n"
        + r"""
imported = []
names = ("Absent 12345", "dEjAVU sANS", "Malgun Gothic", "sans-serif")
overrides.cjk_fallback_candidates = lambda: names
original = overrides.font_installed
def record(family):
    imported.append(family)
    return original(family)
overrides.font_installed = record
start = overrides.cjk_fallback_tail()
first = imported.copy()
imported.clear()
fm.fontManager.addfont(FILE)
end = overrides.cjk_fallback_tail()
print(json.dumps([start, end, first, imported, hasattr(fm.fontManager, 'get_font_names')]))
""",
        tmp_path,
        fonts_dir=tmp_path / "none",
    )
    before, after, calls_before, calls_after, indexed = result
    assert before == ["dEjAVU sANS", "sans-serif"]
    assert after == ["dEjAVU sANS", "Malgun Gothic", "sans-serif"]
    if indexed:
        assert set(calls_before) == set(before)
        assert set(calls_after) == set(after)


def test_cjk_candidate_lookup_preserves_custom_findfont(tmp_path):
    """脚本自带解析器可以解析登记表里没有的族名，其结果仍有效。"""
    result = run_in_worker(
        r"""
        names = ("Private Font", "Absent 12345", "DejaVu Sans")
        overrides.cjk_fallback_candidates = lambda: names
        saved = fm.findfont
        def find(prop, **kw):
            if prop.get_family() == ["Private Font"]:
                prop = fm.FontProperties(family=["DejaVu Sans"])
            return saved(prop, **kw)
        fm.findfont = find
        print(json.dumps(overrides.cjk_fallback_tail()))
        """,
        tmp_path,
        fonts_dir=tmp_path / "none",
    )
    assert result == ["Private Font", "DejaVu Sans"]


def test_cjk_candidate_lookup_takes_rebuilt_registry_into_account(tmp_path):
    """第一张脸触发同容量列表重建，后面新出现的字体也必须参与补字决定。"""
    result = run_in_worker(
        r"""
        import dataclasses
        names = ("DejaVu Sans", "Replacement Face")
        overrides.cjk_fallback_candidates = lambda: names
        real = overrides.font_installed
        def replace_registry(family):
            available = real(family)
            if family == names[0]:
                faces = list(fm.fontManager.ttflist)
                old = next(e for e in faces if e.name != names[0])
                faces[faces.index(old)] = dataclasses.replace(old, name=names[1])
                fm.fontManager.ttflist = faces
                fm.fontManager._findfont_cached.cache_clear()
            return available
        overrides.font_installed = replace_registry
        overrides.ensure_bundled_cjk()
        print(json.dumps([sorted(overrides._SYSTEM_AT_DECISION), overrides.cjk_fallback_tail()]))
        """,
        tmp_path,
        fonts_dir=tmp_path / "none",
    )
    assert result == [["DejaVu Sans", "Replacement Face"]] * 2
