"""文字背景框按字形上下居中（ADR 0241）。

matplotlib 的文字背景框包的是**排版框** `[末行基线 − descent, 首行基线 + ascent]`，descent 至少取 `"lp"`
的下沿：大写字母与数字只占基线到大写高度这一段，字形整体偏上、框的下半截空着（来信 TVM-R4SA）。

这里的两个框样式在 `__call__` 里把 `(y0, height)` 换成按字形中线对称的版本，再交给 matplotlib 的
`Round` / `Square` 加 `pad`、画圆角：

* 中线 = ½（首行参考字形顶 + 末行参考字形底）。参考字形：西文 / 数字取本字体的 `H`（底 = 基线），
  中日韩文字取 `中` 的墨迹框；混排取两者墨迹框的并（中文在基线下还有一截，只按 `H` 会让框偏上）。
* 框只向一侧补高（取中线到排版框上下沿的较大者），任何墨迹都不会出框。
* 每次画都现取文字、字体再量——之后改文字 / 字号 / 字体的 override 落在哪一步都一样（热态 == 全量重放）。
  基线位置用探针 `Text` 问 matplotlib 自己的排版（3.8–3.11 各版排法不同，不自己重算）；参考字形的墨迹用
  `TextToPath`（与后端无关）。全程只用公开 API。
* 量不了的退回排版框，不猜：`usetex`、不认识的书写系统（阿拉伯文、天城文……）、框没绑文字。

**同源**：修改后的 .py 里的块（`scriptadjust._RUNTIME` 的 `_TvGlyphRound` / `_TvGlyphSquare` /
`_tv_glyph_span`）是这份的逐行镜像，`tests/test_script_adjust.py::test_block_bbox_matches_the_engine` 对拍。
"""

from __future__ import annotations

from matplotlib.font_manager import findfont, get_font
from matplotlib.patches import BoxStyle
from matplotlib.text import Text
from matplotlib.textpath import TextToPath
from matplotlib.transforms import IdentityTransform

import mixedtext

_T2P = TextToPath()

#: 取值闭集（override `bbox_centering`）：按字形中线 / matplotlib 原样的排版框。
CENTERINGS = ("glyph", "layout")


def _kind(ch: str) -> str | None:
    """`cjk` / `west` / `other`（不认识的文字）；空白、标点、符号不计（None）。

    中日韩字的判据是 `mixedtext.CJK_CHAR`（分段排与此处同一份，唯一出处）；谚文等不在里面的落到 `other`、退回排版框。"""
    if mixedtext.CJK_CHAR.match(ch):
        return "cjk" if ch.isalnum() else None
    if ch.isdigit():
        return "west"
    if ch.isalpha():
        o = ord(ch)
        return "west" if o < 0x0530 or 0x1E00 <= o <= 0x1FFF else "other"
    return None


def _ink(s: str, fp) -> tuple[float, float]:
    """参考字形的墨迹 (height, descent)，单位是点（`fp` 字号下）。

    **不缓存**：`FontProperties` 的哈希不含 `rcParams` 的字体回退表，同一进程里脚本重跑 / `rc_context` 换了字体，
    缓存会拿旧字体的 `H` / `中`，而全新 worker 没有缓存——热态 ≠ 重放。"""
    _, h, d = _T2P.get_text_width_height_descent(s, fp, ismath=False)
    return float(h), float(d)


def _root(fig):
    while fig is not None and getattr(fig, "figure", None) not in (None, fig):
        fig = fig.figure
    return fig


def _probe(text, s: str, fig):
    """matplotlib 自己排出来的排版框，在**末行基线**坐标里（像素，y 向上）：转角 0、左 / 基线对齐、原点处的探针。

    只用公开 API（与 `manifest` 的同类探针同口径）：`_get_layout` 的返回形状、3.11 起改用字体 OS/2 表定行高，
    每个版本都变过，照着重写一份必漂。"""
    p = Text(0, 0, s)
    p.update_from(
        text
    )  # 字体、行距、公式解析：3.8–3.11 都能公开带过去（行距在 3.11 之前没有公开读法）
    p.set_parse_math(text.get_parse_math())  # `update_from` 不抄这一项
    p.set_rotation(0)
    p.set_horizontalalignment("left")
    p.set_verticalalignment("baseline")
    p.set_transform(IdentityTransform())
    p.set_figure(fig)
    return Text.get_window_extent(p)


def _line_gap(fp, dpi: float) -> float:
    """3.11 的 `linespacing="normal"`：多行时每行上下各加半个字体行距（OS/2 `sTypoLineGap`，没有取 hhea），像素。"""
    font = get_font(findfont(fp))
    scale = fp.get_size_in_points() * dpi / 72 / font.get_sfnt_table("head")["unitsPerEm"]
    for table, key in (("OS/2", "sTypoLineGap"), ("hhea", "lineGap")):
        t = font.get_sfnt_table(table)
        if t is not None:
            return t[key] * scale
    return 0.0


def _span(text, y0: float, height: float) -> tuple[float, float]:
    if text is None or text.get_usetex() or text.get_wrap():
        return y0, height
    s = text.get_text()
    kinds = [k for k in map(_kind, s) if k]
    if not s or "other" in kinds:
        return y0, height
    fig = _root(text.get_figure())
    if fig is None or height <= 0:
        return y0, height
    # `"normal"` 行距只在 3.11 起有（同时有了公开读法 `get_linespacing`）；更早的版本没有行距补的那半行
    ls = getattr(text, "get_linespacing", None)
    ls = ls() if callable(ls) else None
    lines = s.split("\n")
    full = _probe(text, s, fig)
    below = -full.y0  # 末行基线到框底
    # 首行基线到框顶（单行的排法）；单行时就是同一个框，省一次排版（每次绘制每个框都要量）
    above = (full if len(lines) == 1 else _probe(text, lines[0], fig)).y1
    if len(lines) > 1 and ls == "normal":
        above += _line_gap(text.get_fontproperties(), fig.dpi) / 2
    refs = [r for r, k in (("H", "west"), ("中", "cjk")) if k in kinds] or ["H"]
    fp = text.get_fontproperties().copy()
    px = fig.dpi / 72
    ink = [_ink(r, fp) for r in refs]
    top = y0 + height - above + max(h - d for h, d in ink) * px  # 首行参考字形的顶
    bottom = y0 + below - max(d for _, d in ink) * px  # 末行参考字形的底
    mid = 0.5 * (top + bottom)
    half = max(y0 + height - mid, mid - y0)
    return mid - half, 2.0 * half


def glyph_span(text, y0: float, height: float) -> tuple[float, float]:
    """排版框 `(y0, height)`（文字自身的未旋转坐标，像素）→ 按字形中线对称的 `(y0, height)`；量不了原样返回。"""
    try:
        return _span(text, y0, height)
    except Exception:  # noqa: BLE001 — 画图途中不许因为居中失败而整张图画不出来：退回 matplotlib 原样
        return y0, height


class GlyphRound(BoxStyle.Round):
    """圆角框，按字形中线上下对称。`text` 是框所属的 `Text`（画的时候现取文字与字体）。

    不改 pickle：类不在 matplotlib 里，存档快照（`figcapture`，只收 matplotlib / numpy 的类）照用户自定义框样式
    的老路放弃、编辑基础退回脚本跑完的样子。悄悄落成普通框反而更糟——快照与脚本自己存出来的图对不上。"""

    def __init__(self, pad=0.3, rounding_size=None, text=None):
        super().__init__(pad=pad, rounding_size=rounding_size)
        self.text = text

    def __call__(self, x0, y0, width, height, mutation_size):
        y0, height = glyph_span(self.text, y0, height)
        return super().__call__(x0, y0, width, height, mutation_size)


class GlyphSquare(BoxStyle.Square):
    """方框，按字形中线上下对称。不继承 `Round`：`_boxstyle_info` 靠 `isinstance(…, Round)` 判圆角。"""

    def __init__(self, pad=0.3, text=None):
        super().__init__(pad=pad)
        self.text = text

    def __call__(self, x0, y0, width, height, mutation_size):
        y0, height = glyph_span(self.text, y0, height)
        return super().__call__(x0, y0, width, height, mutation_size)


GLYPH_STYLES = (GlyphRound, GlyphSquare)
