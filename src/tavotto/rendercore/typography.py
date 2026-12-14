"""Typography —— 画布文字从字符串到**已排字形**只走这一条路（统一实施包 U06，ADR 0059 / 0060）。

旧 facade（PyMuPDF 时代的 `_draw_text`，U10 随退役删除）把「分层 → 量宽 → 换行 → 落笔」写在一起，
量宽问 `Font.text_length`、落笔交给 `TextWriter.append`——两者恰好同源只是那个库的
实现事实。这里把它拆成两层，**同一份 shaped plan 既用来量也用来画**（RC-030）：

* `Face`（协议）：一张脸能回答三件事——覆盖（`covers`）、排版（`shape`：HarfBuzz 的
  glyph / cluster / advance / offset）、度量（`advance` / `ascender` / `descender`）。
  真实实现在 `hbshaper`（uharfbuzz + fontTools，native 适配层）；测试用一张合成的
  假脸就能把本模块跑完（纯模型不需要候选包）。
* `FaceSet`：正文脸 + 一张 CJK 脸（随族：serif → Noto Serif SC，其余 → Noto Sans SC，ADR 0060 2026-11-04 修订）。**没有 fallback 脸**——旧后端的第 3 层
  （渲染器自己挑一张 Noto Serif）在这条路上不存在，`coverage()` 的 fallback oracle 恒 False，
  于是 `glyphplan.layer_of` 只会给出 primary / cjk / missing 三档：画不出的字就是
  `missing`，进问题系统，**不暗中回退系统脸**（RC-037、任务书「本轮集合外明示限制」）。

换行 / 对齐 / 行高 / 上下标 / 下划线的**用户合同**逐条从 `_draw_text` 搬过来（贪心按
单元换行、CJK 逐字、拉丁按词、单词超宽逐字兜底、CSS 行盒基线、下划线画在正文基线、
上下标比例走 `richtext`），前端 TextView 与它是同一套语义。会变的只有 D07 批准的那几项：
脸换了（Liberation / Noto Sans SC / Noto Serif SC），asc / desc 换成新脸的 OS/2 typo 度量。

坐标：本模块在**页面 y 向下的 pt 空间**里算（与画布语义同向，公式照抄不用翻），
`plan.compile_page()` 把每个基线点翻到 y 向上时只翻一次。

纯标准库。
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Protocol, runtime_checkable

from .. import glyphplan, richtext
from .ir import FontResource, Glyph, VGlyph, mm2pt

#: 画布文字能选的字体族。**闭集，顺序即默认序**——与 `web/src/lib/typography.ts` 的
#: `CANVAS_TEXT_FAMILIES` 和旧 facade 同名常量逐字相同（`test_typography_families.py` 钉着
#: 闭集 + 顺序）。它是一句能力承诺：三个族 × 四态由批准字体集合（ADR 0060）兑现。
CANVAS_TEXT_FAMILIES = ("serif", "sans-serif", "monospace")
CANVAS_TEXT_DEFAULT_FAMILY = CANVAS_TEXT_FAMILIES[0]

#: 覆盖表枚举到哪（与旧 facade 同一个数：BMP + SMP）。
COVERAGE_MAX_CP = 0x30000

#: 画布文字的排向（`writing_mode` 字段；缺席 = 横排）。闭集只有这一个非默认值——与
#: `web/src/lib/typography.ts` 的 `WRITING_MODE_VERTICAL` 同值（ADR 0163）。
WRITING_VERTICAL = "vertical"

#: 横排文字的行盒（ADR 0073 修订，2026-11-16）：基线落在行盒中线下面**这么多 em**，与字体度量无关。
#: 拉丁大写字母高的一半（批准三族 0.33–0.34）与中文字面中心（Noto SC 0.38）之间取一个数，
#: 中文、拉丁、单行公式在文字框里都上下居中。画布预览（`web/src/lib/typography.ts` 的
#: `TEXT_BASELINE_BELOW_CENTER_PER_MILLE`）读同一个数：浏览器按自己的度量摆基线，预览量出差值补齐——
#: 严格同源对，`tests/test_text_line_box.py` 看护。
BASELINE_BELOW_CENTER_PER_MILLE = 350
BASELINE_BELOW_CENTER = BASELINE_BELOW_CENTER_PER_MILLE / 1000

#: 换行单元的判据（历史判据，只管「逐字还是按词」，不是覆盖判据；见 glyphplan）。
_CJK_BREAK = 0x2E80


@runtime_checkable
class Face(Protocol):
    """一张可排版的脸。`resource` 是它进 IR 的身份。"""

    resource: FontResource
    #: em 单位的上升 / 下降（下降为负），OS/2 sTypoAscender / sTypoDescender ÷ unitsPerEm。
    ascender: float
    descender: float

    def covers(self, cp: int) -> bool: ...

    def shape(self, text: str) -> tuple[Glyph, ...]: ...

    def advance(self, gid: int) -> int: ...


@dataclass(frozen=True)
class SynthFace:
    """一张脸 + 要模拟的粗 / 斜（ADR 0169 修订）。字形、度量全是原来那张脸的，只有落笔时写入器多描一道边或错切。"""

    face: Face
    synth_bold: bool = False
    synth_italic: bool = False

    def __getattr__(self, name: str):
        return getattr(self.face, name)


def synthesized(face: Face, bold: bool, italic: bool) -> Face:
    """要模拟时包一层，不用模拟就是原脸。"""
    return SynthFace(face, bold, italic) if bold or italic else face


@dataclass(frozen=True)
class FaceSet:
    primary: Face
    cjk: Face | None
    #: (片段斜体, 片段粗体) → 该片段的正文脸（已与对象自身的粗 / 斜合并）。行内样式
    #: （LaTeX 写法的 `\\textit{}` / `\\textbf{}`，ADR 0152）用它换脸；缺席（测试假脸）时退回正文脸。
    variant: Callable[[bool, bool], Face] | None = None
    #: 同上，换 CJK 脸（ADR 0169 修订）；缺席（测试假脸）时 CJK 脸不变。
    cjk_variant: Callable[[bool, bool], Face | None] | None = None

    def styled(self, italic: bool, bold: bool) -> FaceSet:
        """行内样式片段该用的那一套脸。"""
        if not (italic or bold):
            return self
        face = self.variant(italic, bold) if self.variant is not None else self.primary
        cjk = self.cjk_variant(italic, bold) if self.cjk_variant is not None else self.cjk
        if face == self.primary and cjk == self.cjk:
            return self
        return FaceSet(face, cjk, self.variant, self.cjk_variant)

    def face_of(self, layer: str) -> Face:
        """哪一层交给哪张脸落笔。`missing` 仍交给正文脸：它画出的是 .notdef（方框），
        而 ToUnicode 里那个 code 仍回原字——画面诚实、文本层也诚实。"""
        if layer == "cjk" and self.cjk is not None:
            return self.cjk
        return self.primary


def latin_family(name: object) -> str:
    """任意取值 → 闭集里的一个族。认不出来的一律回默认（衬线）——不把不认识的名字
    当「用户指定的字体」去解析（与旧 facade `latin_family` 同一条合同）。"""
    return name if name in CANVAS_TEXT_FAMILIES else CANVAS_TEXT_DEFAULT_FAMILY


class FaceProvider(Protocol):
    """族 / 粗 / 斜 → 脸。真实实现是 `hbshaper.HbFaceProvider`（读批准字体目录）。"""

    def face_for(self, family: str, bold: bool, italic: bool) -> Face: ...

    def cjk_face(self, family: str, bold: bool = False) -> Face | None: ...


def faces_for(
    provider: FaceProvider,
    family: object,
    bold: bool,
    italic: bool,
    *,
    user_face: Callable[[bool, bool], Face | None] | None = None,
    user_cjk: Callable[[bool, bool], Face | None] | None = None,
) -> FaceSet:
    """族 / 粗 / 斜 → 一套脸。`user_face(粗, 斜)` / `user_cjk(粗, 斜)`（ADR 0164、0169）按要的粗斜给用户本机脸，
    回 None = 这一层用不了用户脸，走批准脸；要模拟的粗斜已经包在返回的脸上。

    `family` 决定回退到哪一族。批准的拉丁脸四种样式齐全；批准的 CJK 脸有常规和粗体，斜体模拟。"""
    fam = latin_family(family)
    base = (bool(bold), bool(italic))

    def merged(run_italic: bool, run_bold: bool) -> tuple[bool, bool]:
        return base[0] or run_bold, base[1] or run_italic

    def primary_for(want_bold: bool, want_italic: bool) -> Face:
        user = user_face(want_bold, want_italic) if user_face is not None else None
        return user if user is not None else provider.face_for(fam, want_bold, want_italic)

    def cjk_for(want_bold: bool, want_italic: bool) -> Face | None:
        user = user_cjk(want_bold, want_italic) if user_cjk is not None else None
        if user is not None:
            return user
        face = provider.cjk_face(fam, want_bold)
        return synthesized(face, False, want_italic) if face is not None else None

    return FaceSet(
        primary_for(*base),
        cjk_for(*base),
        lambda i, b: primary_for(*merged(i, b)),
        lambda i, b: cjk_for(*merged(i, b)),
    )


# ---------------------------------------------------------------------------
# 覆盖 / 分层 / 量宽
# ---------------------------------------------------------------------------
def coverage(faces: FaceSet) -> glyphplan.Coverage:
    """三层 oracle。**fallback 恒 False**（本轮没有隐式回退脸）。"""
    cjk = faces.cjk
    return glyphplan.Coverage(
        primary=faces.primary.covers,
        cjk=(cjk.covers if cjk is not None else (lambda cp: False)),
        fallback=lambda cp: False,
    )


def text_plan(s: str, faces: FaceSet) -> list[tuple[str, str]]:
    return [(r.text, r.layer) for r in glyphplan.plan(s, coverage(faces))]


def missing_glyphs(s: str, faces: FaceSet) -> list[str]:
    return glyphplan.missing_chars(s, coverage(faces))


def coverage_ranges(faces: FaceSet, hi: int = COVERAGE_MAX_CP) -> dict:
    """与旧 facade `coverage_ranges()` 同形的三层区间表（生成 `canvas_coverage.json` 用）。
    `fallback` 恒为空表——这不是漏写，是本轮的能力边界。"""
    cov = coverage(faces)
    lo = 0x20
    return {
        "primary": glyphplan.ranges_of(cov.primary, lo, hi),
        "cjk": glyphplan.ranges_of(cov.cjk, lo, hi),
        "fallback": [],
    }


@dataclass(frozen=True)
class ShapedPiece:
    """一段同脸、同字号、同基线的已排字形。`logical` 是这段的**用户原文**：合成上下标时
    画的是 `5`、用户写的是 `⁵`，两者不同就要靠 ActualText 把文本层还给用户（RC-036）。"""

    face: Face
    layer: str
    text: str
    glyphs: tuple[Glyph, ...]
    size: float
    rise: float
    logical: str = ""
    #: 只进文本层、不画（`ir.GlyphRun.invisible`）：标注公式的源码（`_math_text_piece`）
    invisible: bool = False

    @property
    def actual_text(self) -> str | None:
        if self.invisible:
            return self.logical or None
        return self.logical if self.logical and self.logical != self.text else None

    @property
    def width(self) -> float:
        upem = self.face.resource.units_per_em
        return sum(g.x_advance for g in self.glyphs) * self.size / upem


def shape_segment(
    text: str, faces: FaceSet, size: float, rise: float = 0.0, logical: str | None = None
) -> list[ShapedPiece]:
    """一段文字（同一 script）→ 按分层切开、各自 shaping。**量宽与落笔都读这个结果。**
    `logical`（与 `text` 逐字符对齐的用户原文）随分段一起切。"""
    out: list[ShapedPiece] = []
    logical = text if logical is None else logical
    pos = 0
    for seg, layer in text_plan(text, faces):
        face = faces.face_of(layer)
        out.append(
            ShapedPiece(
                face,
                layer,
                seg,
                face.shape(seg),
                size,
                rise,
                user_text(logical[pos : pos + len(seg)]),
            )
        )
        pos += len(seg)
    return out


def mixed_width(text: str, faces: FaceSet, size: float) -> float:
    return sum(p.width for p in shape_segment(text, faces, size))


def text_width(s: str, size_pt: float, faces: FaceSet) -> float:
    """中英混排字符串宽度（pt）——与旧 facade `text_width` 同一签名语义
    （族由 `faces` 决定；量宽用的族 == 落笔用的族）。"""
    return mixed_width(s, faces, float(size_pt))


# ---------------------------------------------------------------------------
# 换行与排版（y 向下的页面 pt 空间）
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class LaidOutLine:
    x: float  # 行起点（pt，页面 y 向下空间）
    baseline: float  # 基线 y（pt，y 向下）
    width: float
    pieces: tuple[ShapedPiece, ...]
    #: 这一行**用户写的**原文（含 Unicode 上下标字符，不含 `^{}` 标记）——ActualText 的依据。
    logical: str
    #: 这一行里排好的公式：(行内起点 x（pt，页面 y 向下空间）, 排版结果, 公式源码)。结果是
    #: `engine.mathtypeset` 的形状：em 单位、基线 y = 0、y 向上（ADR 0152 PR 4）
    math: tuple[tuple[float, dict, str], ...] = ()
    #: 每个 piece 的起点 x（同一空间）。没有公式时首尾相接（= 行起点 + 前面各段宽之和）；公式后面的
    #: 那一段从公式右边起——落笔时在这里断开另起一段文字，不然后面的字会压在公式上
    piece_x: tuple[float, ...] = ()


@dataclass(frozen=True)
class TextBlock:
    lines: tuple[LaidOutLine, ...]
    #: 对象框（pt，y 向下）：x, y, w, h
    box: tuple[float, float, float, float]
    size: float
    color: str
    underline: bool
    #: 这段文字里画不出来的字符（去重、原文顺序）——按**渲染表示**量（合成过上下标之后）。
    missing: tuple[str, ...]
    #: 落在 cjk 层的字符（CJK 脸随族，但不算换脸）。
    cjk_chars: tuple[str, ...]
    #: 排不出来的公式：(源码, 原因)。这些公式按源码原样画了（`$…$`），调用方把它们报成问题
    math_failures: tuple[tuple[str, str], ...] = ()
    #: 竖排（ADR 0163）：非空时 `lines` 为空，文字按列落笔（`rendercore.vertical`）。横排恒为空。
    columns: tuple[VColumn, ...] = ()


@dataclass(frozen=True)
class VItem:
    """竖排一列里的一件东西，`pos` 是它沿列方向离列首的距离（pt，向下为正）。

    * `upright`：直立的字（中日韩 / 假名 / 全角标点）——`face` + 逐字的竖排字形，`size` 字号；
    * `side`：侧躺的一段（拉丁 / 数字 …）——一个 `ShapedPiece`，按横排塑形，落笔时整体顺时针转 90°；
    * `math`：侧躺的公式——`(排版结果, 源码)`，`length` 是它占的长度，`piece` 是文本层占位（可为 None）。"""

    kind: str
    pos: float
    length: float
    face: Face | None = None
    size: float = 0.0
    glyphs: tuple[VGlyph, ...] = ()
    piece: ShapedPiece | None = None
    math: tuple[dict, str] | None = None


@dataclass(frozen=True)
class VColumn:
    cx: float  # 列中线 x（pt，页面 y 向下空间）
    side_x: float  # 侧躺段 / 公式（转 90° 前的横排）基线所在的 x：em 方框中点落在列中线上
    top: float  # 列首 y（pt）：对齐已折进来
    length: float
    items: tuple[VItem, ...]
    #: 这一列**用户写的**原文（与横排 `LaidOutLine.logical` 同义）
    logical: str


#: 行内样式：(斜体, 粗体)。
Style = tuple[bool, bool]
_PLAIN: Style = (False, False)

#: 换行单元里的一片：(渲染文字, script, 用户原文, 行内样式)。渲染文字与用户原文**逐字符对齐**
#: （合成上下标是单字符 → 单字符的表查，长度不变）。字母式符号展开（`℃` → `°C`，
#: `richtext.LETTERLIKE_EXPANSION`）是一个字符 → 多个字符：用户原文那一侧在展开出来的
#: 第 2 个起的位置补 `ELIDED`，对齐不破，换行 / 量宽 / 合并那些按下标走的代码一行不用改；
#: 真正交给 `ShapedPiece.logical` / `LaidOutLine.logical` 之前由 `user_text()` 去掉。
Unit = list[tuple[str, str, str, Style]]

#: 展开占位：Unicode 非字符（U+FDD0），正常文字里不会出现
ELIDED = "\ufdd0"


def user_text(logical: str) -> str:
    """去掉展开占位后的用户原文（`℃` 展开成 `°C` 时，`logical` 是 `℃` + 占位）。"""
    return logical.replace(ELIDED, "")


def cjk_probe(units: Unit) -> str:
    """一行 / 一列里要拿去问「有没有落到 cjk 层」的字：用户原文，但字母式符号展开成功的
    （`℃` → `°C`、`K` → `K`）按它**实际画的字**问——不然 `℃` 会被误报成画在 cjk 脸上。"""
    out: list[str] = []
    for text, sc, logical, _ in units:
        for ch, lch in zip(text, logical):
            if lch == ELIDED:
                continue
            out.append(ch if lch in richtext.LETTERLIKE_EXPANSION and ch != lch else lch)
    return "".join(out)


def _align_logical(src: str, rendered: str) -> str:
    """片段的源文字 + 它的渲染文字 → 与渲染文字逐字符对齐的用户原文（展开处补 `ELIDED`）。"""
    out: list[str] = []
    k = 0
    i = 0
    while i < len(rendered):
        ch = src[k]
        exp = richtext.LETTERLIKE_EXPANSION.get(ch)
        if exp is not None and rendered.startswith(exp, i):
            out.append(ch + ELIDED * (len(exp) - 1))
            i += len(exp)
        else:
            out.append(ch)
            i += 1
        k += 1
    return "".join(out)


#: 公式在换行单元里的 script 标记；占位字符见 `MathSlots`
MATH = "math"
#: 公式占位字符从这里数起（Unicode 补充专用区 B）：一个公式一个字符，原文里不可能出现
_MATH_BASE = 0x100000


def math_key(src: str, family: str) -> str:
    """公式排版结果的查找键（`compile_page(math=…)` 与 `engine.mathtypeset` 同一个）。"""
    return f"{family}\x00{src}"


class MathSlots:
    """一段文字里的公式（ADR 0152 PR 4）：每个排得出的公式在换行单元里占**一个**占位字符，
    换行把它当成不可拆的一格（`_CJK_BREAK` 以上的字符本来就各自成单元），量宽读排版结果的宽度。

    排不出的（结果缺席或 `ok` 为假）不占位：调用方按源码原样画，并记进 `failed`。"""

    def __init__(self, lookup):
        self._lookup = lookup
        self.boxes: dict[str, dict] = {}
        #: 占位字符 → 公式源码（不含 `$`）：PDF 文本层的 ActualText 要它
        self.sources: dict[str, str] = {}
        self.failed: list[tuple[str, str]] = []

    def slot(self, src: str) -> str | None:
        box = self._lookup(src)
        if not box or not box.get("ok"):
            err = str((box or {}).get("error") or "not_typeset")
            if (src, err) not in self.failed:
                self.failed.append((src, err))
            return None
        ch = chr(_MATH_BASE + len(self.boxes))
        self.boxes[ch] = box
        self.sources[ch] = src
        return ch

    def width(self, seg: str, size: float) -> float:
        return sum(float(self.boxes[ch]["width"]) * size for ch in seg)


def _unit_w(u: Unit, faces: FaceSet, size: float, slots: MathSlots | None = None) -> float:
    return sum(
        slots.width(seg, size)
        if sc == MATH and slots is not None
        else mixed_width(seg, faces.styled(*st), richtext.run_metrics(sc, size)[0])
        for seg, sc, _, st in u
    )


def _rstrip(u: Unit) -> Unit:
    out = list(u)
    while out and not out[-1][0].rstrip():
        out.pop()
    if out:
        seg, sc, logical, st = out[-1]
        stripped = seg.rstrip()
        cut = len(seg) - len(stripped)
        out[-1] = (stripped, sc, logical[: len(logical) - cut] if cut else logical, st)
    return out


def _chars_of(u: Unit) -> list[Unit]:
    """把一个换行单元拆成逐字符的单元；script / 样式标记与原文跟着每个字符走。
    字母式符号展开出来的字（`℃` → `°C`）算**一个**用户字符，不在它中间断开。"""
    out: list[Unit] = []
    for seg, sc, logical, st in u:
        for ch, lch in zip(seg, logical):
            if lch == ELIDED and out:
                out[-1].append((ch, sc, lch, st))
            else:
                out.append([(ch, sc, lch, st)])
    return out


def interpreted_pieces(
    runs: list[richtext.TextRun],
    faces: FaceSet,
    interpretation: str,
    slots: MathSlots | None = None,
) -> list[tuple[str, str, str, Style]]:
    """一行的片段 → [(渲染文字, script, 用户原文, 行内样式)]。合成上下标（`⁵` → 上标 `5`）的
    那一段 `用户原文 != 渲染文字`；用户自己写的 `^{5}` 两者相同（括号里就是他打的字）。
    覆盖判据按片段自己落笔的那张脸问（`\\textit{}` 问斜体脸）。

    公式片段（`math`）排得出时占一个占位字符（`MathSlots`）；排不出、或调用方没给排版结果时
    按源码原样画（`$…$` 连定界符），即用户写的字。"""
    out: list[tuple[str, str, str, Style]] = []
    for run in runs:
        style: Style = (run.italic, run.bold)
        if run.math:
            ch = slots.slot(run.text) if slots is not None else None
            if ch is not None:
                out.append((ch, MATH, ch, _PLAIN))
                continue
            src = f"${run.text}$"
            out.append((src, "", src, _PLAIN))
            continue
        pos = 0
        cov = coverage(faces.styled(*style))
        for r in richtext.interpret_runs(
            [run],
            is_primary=cov.primary,
            is_drawable=lambda cp: glyphplan.layer_of(cp, cov) != "missing",
            mode=interpretation,
            # 展开与否按批准字体的静态覆盖表定（与画布 `layerOf` 同一份）：原图字体自带 `℃` 时
            # 画布不知道，导出也不能自己另作决定（见 `richtext.interpret_runs`）
            letterlike_primary=glyphplan.canvas_coverage().primary,
        ):
            if run.script:
                logical = r.text
            else:
                logical = _align_logical(run.text[pos:], r.text)
                pos += len(user_text(logical))
            assert len(logical) == len(r.text), (run, r)
            out.append((r.text, r.script, logical, style))
    return out


def break_lines(
    text: str,
    faces: FaceSet,
    size: float,
    box_w: float,
    interpretation: str,
    text_format: str | None = None,
    slots: MathSlots | None = None,
    measure: Callable[[Unit], float] | None = None,
) -> list[Unit]:
    """贪心换行——与旧 facade `_draw_text` 逐句相同：行内标记先解析成片段，Unicode 上下标
    按 `richtext.interpret_runs` 受控解释；CJK 逐字、拉丁按词（空格附着前词）；单个单元
    自己就超宽时先独占一行再逐字断。返回每行的片段序列（已 rstrip）。

    `measure`：一个单元沿「行」方向的长度。缺省是横排的字宽；竖排（ADR 0163）传入沿列方向的长度
    （直立字取竖排进退、侧躺字取横排字宽）——**折行算法只有这一份**，横排 / 竖排只差这把尺。"""
    lines: list[Unit] = []
    width_of = measure if measure is not None else (lambda u: _unit_w(u, faces, size, slots))
    for line_runs in _run_lines(text, text_format):
        units: list[Unit] = []
        cur: Unit = []

        def _push_char(ch: str, sc: str, lch: str, st: Style) -> None:
            if cur and cur[-1][1] == sc and cur[-1][3] == st:
                cur[-1] = (cur[-1][0] + ch, sc, cur[-1][2] + lch, st)
            else:
                cur.append((ch, sc, lch, st))

        for text_, script, logical, style in interpreted_pieces(
            line_runs, faces, interpretation, slots
        ):
            for ch, lch in zip(text_, logical):
                if ord(ch) > _CJK_BREAK:
                    if cur:
                        units.append(cur)
                        cur = []
                    units.append([(ch, script, lch, style)])
                else:
                    _push_char(ch, script, lch, style)
                    if ch == " ":
                        units.append(cur)
                        cur = []
        if cur:
            units.append(cur)

        line: Unit = []
        for u in units:
            if len(_chars_of(u)) > 1 and width_of(_rstrip(u)) > box_w:
                if line:
                    lines.append(_rstrip(line))
                    line = []
                for cu in _chars_of(u):
                    cand = line + cu
                    if line and width_of(_rstrip(cand)) > box_w:
                        lines.append(_rstrip(line))
                        line = list(cu)
                    else:
                        line = cand
                continue
            cand = line + u
            if line and width_of(_rstrip(cand)) > box_w:
                lines.append(_rstrip(line))
                line = list(u)
            else:
                line = cand
        lines.append(_rstrip(line))
    return lines


def _run_lines(text: str, text_format: str | None) -> list[list[richtext.TextRun]]:
    """一段文字 → 逐行的片段（与 `richText.ts` 的 `runLines` 同一个约定）。旧标记照旧「先按 `\\n`
    切、再逐行解析」（升级前的行为，逐字不变）；LaTeX 写法先整段解析，再按片段里的换行切开——
    `\\textit{a\\nb}` 两行都是斜体。**切开后的片段直接排版，不写回字符串再读**：读不懂的命令
    （`raw`）跨行时半截再读会拆坏外层分组（Codex #1488）。"""
    if text_format != "latex":
        return [richtext.parse_runs(line) for line in text.split("\n")]
    lines: list[list[richtext.TextRun]] = [[]]
    for run in richtext.parse_runs(text, text_format):
        if run.math:
            lines[-1].append(run)
            continue
        parts = run.text.split("\n")
        for k, part in enumerate(parts):
            if k:
                lines.append([])
            if part:
                lines[-1].append(run._replace(text=part))
    return lines


def _same_run(a: ShapedPiece, b: ShapedPiece) -> bool:
    return a.face == b.face and a.size == b.size and a.rise == b.rise and a.layer == b.layer


def _math_text_piece(face: Face, src: str, width_pt: float, size: float) -> ShapedPiece | None:
    """公式在 PDF 文本层里的那段字（ADR 0152 §七）：源码 `$…$` 本身的字形，**不画**（文字渲染模式 3），
    按比例压到公式的宽度，与填充轮廓叠在同一位置——阅读器里选中 / 复制拿到 LaTeX 源码。

    两层都要（2026-10-30 实测，四家读取器）：
    * **真字形**（ToUnicode 回源码）：macOS PDFKit（「预览」）根本不读 ActualText，只认字形；
    * **整段 ActualText = 源码**：字形压得很窄时（`\\frac{a}{b}` 只有约 0.5 em），poppler 按位置把挤在
      一起的字重排乱序；它认 ActualText，有了这层就对。PDFium / MuPDF 两层都读对。

    这张脸画不了源码里的某个字（gid 0）时回 None：宁可不给文本层，也不在文本层里放 .notdef。"""
    text = f"${src}$"
    shaped = face.shape(text)
    if not shaped or any(g.gid == 0 for g in shaped):
        return None
    total = max(round(width_pt * face.resource.units_per_em / size), 0)
    natural = sum(g.x_advance for g in shaped)
    if natural <= 0:
        return None
    glyphs: list[Glyph] = []
    acc = 0
    for i, g in enumerate(shaped):
        # 按自然字宽等比压缩；最后一个字形补齐取整误差，整段 advance 之和正好是公式宽度
        adv = total - acc if i == len(shaped) - 1 else round(g.x_advance * total / natural)
        acc += adv
        glyphs.append(Glyph(g.gid, g.text, adv, 0, 0))
    return ShapedPiece(face, "primary", text, tuple(glyphs), size, 0.0, text, invisible=True)


def text_border_pt(t: dict) -> float:
    """TextView 的边框占框内空间。没有边框颜色时，旧文档残留的宽度不参与排字。"""
    if not t.get("border_color"):
        return 0.0
    return max(float(t.get("border_pt") or 0.75), 0.05)


def text_params(
    t: dict, math: dict | None = None
) -> tuple[MathSlots | None, float, float, float, str, str | None]:
    """横排 / 竖排共用的字段解析（唯一一份）：`(slots, size, line_h, pad, interp, fmt)`。
    竖排（`vertical.layout_text`）与横排（`layout_text`）都从这里取，二者对字段的理解不会分叉。"""
    size = float(t.get("size_pt", 9))
    line_h = float(t.get("line_height") or 1.25)
    pad = mm2pt(float(t.get("padding_mm") or 0)) + text_border_pt(t)
    interp = str(t.get("interpretation") or richtext.DEFAULT_INTERPRETATION)
    fmt = t.get("text_format") if t.get("text_format") in richtext.TEXT_FORMATS else None
    fam = latin_family(t.get("font_family"))
    slots = MathSlots(lambda src: math.get(math_key(src, fam))) if math is not None else None
    return slots, size, line_h, pad, interp, fmt


def line_box(
    line: Unit, size: float, line_h: float, slots: MathSlots | None = None
) -> tuple[float, float]:
    """一行横排文字的行盒：`(基线以上, 基线以下)`，pt。

    普通字的行盒是 `size × 行高`、基线在中线下 `BASELINE_BELOW_CENTER` em（与字体度量无关）；
    这一行里排得出的公式比它高时撑开这一行（ADR 0152 修订）：行盒取二者的并——与浏览器里
    「真高的行内块坐在基线上」同一个算法，画布预览（`MathFormula`）照此摆。"""
    up = size * (line_h / 2 + BASELINE_BELOW_CENTER)
    down = size * (line_h / 2 - BASELINE_BELOW_CENTER)
    if slots is not None:
        for seg_text, seg_script, _logical, _style in line:
            if seg_script != MATH:
                continue
            for ch in seg_text:
                box = slots.boxes[ch]
                up = max(up, float(box.get("ascent") or 0) * size)
                down = max(down, float(box.get("descent") or 0) * size)
    return up, down


def layout_text(t: dict, faces: FaceSet, math: dict | None = None) -> TextBlock | None:
    """画布文字对象（`text` / `size_pt` / `x_mm` … 与旧 facade 同一份字段）→ 已排版的块。**只排横排**；
    竖排（ADR 0163）走 `vertical.layout_text`，由调用方（`plan`）按 `writing_mode` 分派——本模块不依赖
    `vertical`（它依赖本模块），避免 import 环。空白文字回 None（什么都不画）。

    `math`：公式排版结果（`math_key(源码, 族)` → 结果），调用方事先排好（`engine.mathtypeset`）；
    本模块不起子进程。缺席 = 公式按源码画、不报问题（没有接公式排版的调用方，行为与 PR 4 之前相同）。"""
    if t.get("writing_mode") == WRITING_VERTICAL:
        # 宁可当场报错，也不把竖排对象悄悄按横排排出来（错图比报错更糟）
        raise ValueError("竖排文字请走 vertical.layout_text（plan 按 writing_mode 分派）")
    text = t.get("text", "")
    if not text.strip():
        return None
    slots, size, line_h, pad, interp, fmt = text_params(t, math)
    x0, y0 = mm2pt(t["x_mm"]) + pad, mm2pt(t["y_mm"]) + pad
    box_w = mm2pt(t["w_mm"]) - 2 * pad
    align = t.get("align", "left")
    units_lines = break_lines(text, faces, size, box_w, interp, fmt, slots)
    cov = coverage(faces)
    line_top = y0  # 这一行行盒的顶（pt）：每行按自己的行盒高往下排
    out: list[LaidOutLine] = []
    rendered = ""
    for line in units_lines:
        up, down = line_box(line, size, line_h, slots)
        baseline = line_top + up
        line_top = baseline + down
        if not line:
            continue
        w = _unit_w(line, faces, size, slots)
        x = (
            x0 + (box_w - w) / 2
            if align == "center"
            else x0 + box_w - w
            if align == "right"
            else x0
        )
        pieces: list[ShapedPiece] = []
        piece_x: list[float] = []
        maths: list[tuple[float, dict, str]] = []
        cursor = 0.0  # 行内已落笔的宽度：公式与公式后面的字都按它落位
        after_math = False  # 公式之后的第一段不并进前一段（中间隔着公式的宽度）
        for seg_text, seg_script, seg_logical, seg_style in line:
            if seg_script == MATH and slots is not None:
                for ch in seg_text:
                    start = x + cursor
                    maths.append((start, slots.boxes[ch], slots.sources[ch]))
                    mp = _math_text_piece(
                        faces.primary, slots.sources[ch], slots.width(ch, size), size
                    )
                    if mp is None:
                        cursor += slots.width(ch, size)
                    else:
                        # 文本层占位（见 `_math_text_piece`）：按它取整后的宽度往前走，后面的字
                        # 才与它首尾相接、不必再断开另起一段
                        cursor += mp.width
                        pieces.append(mp)
                        piece_x.append(start)
                after_math = True
                continue
            seg_size, rise = richtext.run_metrics(seg_script, size)
            for piece in shape_segment(
                seg_text, faces.styled(*seg_style), seg_size, rise, seg_logical
            ):
                start = x + cursor
                cursor += piece.width
                # 相邻、同脸同字号同基线的片段合成一段：换行单元按空格切开只是为了换行，
                # 落笔时它们是同一段文字（advance 已各自排好，合并不改几何）
                if pieces and not after_math and _same_run(pieces[-1], piece):
                    prev = pieces[-1]
                    pieces[-1] = ShapedPiece(
                        prev.face,
                        prev.layer,
                        prev.text + piece.text,
                        prev.glyphs + piece.glyphs,
                        prev.size,
                        prev.rise,
                        prev.logical + piece.logical,
                    )
                else:
                    pieces.append(piece)
                    piece_x.append(start)
                after_math = False
        body = [seg for seg in line if not (seg[1] == MATH and slots is not None)]
        logical = user_text("".join(seg[2] for seg in body))
        rendered += cjk_probe(body)
        out.append(
            LaidOutLine(
                x,
                baseline,
                w,
                tuple(pieces),
                logical,
                tuple(maths),
                tuple(piece_x),
            )
        )
    missing, _subst = glyphplan.text_diagnostics(
        text, cov, interp, text_format=fmt, styled_cov=lambda st: coverage(faces.styled(*st))
    )
    cjk_chars = tuple(
        dict.fromkeys(ch for ch in rendered if glyphplan.layer_of(ord(ch), cov) == "cjk")
    )
    return TextBlock(
        lines=tuple(out),
        box=(mm2pt(t["x_mm"]), mm2pt(t["y_mm"]), mm2pt(t["w_mm"]), mm2pt(t["h_mm"])),
        size=size,
        color=str(t.get("color", "#000000")),
        underline=bool(t.get("underline")),
        missing=tuple(missing),
        cjk_chars=cjk_chars,
        math_failures=tuple(slots.failed) if slots is not None else (),
    )
