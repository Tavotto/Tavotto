"""文字框按行高画（`texts[].box_fit = "line"`）。

matplotlib 的文字背景框随字形高矮变（`one` 比 `One` 矮）。这里的两个框样式按字体的行框定上下沿：首行基线
上伸、末行基线下伸，比例从实际用到的字体文件里读；一行里有回退字体时取较大者。matplotlib 自己的排版框
更高时（上下标、公式）以它为准，不切字。只改框的画法，不动文字。

旋转过的文字照旧画：没有真实的旋转带框样例可核。量不了的（usetex、读不到字体表）也照旧画。
"""

from __future__ import annotations

from functools import lru_cache

from matplotlib.font_manager import findfont
from matplotlib.ft2font import FT2Font
from matplotlib.patches import BoxStyle


def _engine():
    """编辑端的 `overrides` 那一份（它平铺导入 `glyphbox`，包内不能直接 import 后者）。"""
    from .bridgeboot import load_render_modules

    return load_render_modules().overrides


@lru_cache(maxsize=64)
def _glyphs(path: str) -> frozenset:
    return frozenset(FT2Font(path).get_charmap())


def _faces(prop, text: str) -> set[str]:
    """画 `text` 实际用到的字体文件：逐字取字体族清单里第一个有这个字的。"""
    paths = []
    for family in prop.get_family():
        one = prop.copy()
        one.set_family([family])
        try:
            paths.append(findfont(one, fallback_to_default=False))
        except ValueError:
            continue
    paths = paths or [findfont(prop)]
    return {paths[0]} | {
        next((p for p in paths if ord(c) in _glyphs(p)), paths[0]) for c in text if not c.isspace()
    }


def _extent(artist, line) -> tuple[float, float]:
    """这一行的上伸与下伸（点）。`line` 是 `[(文字, 字体), …]`。"""
    from .chartmanifest import line_metrics

    up = down = 0.0
    for text, prop in line:
        for path in _faces(prop, text):
            ascent, descent, _ = line_metrics(_engine().font_file_key(path))
            up = max(up, ascent * prop.get_size_in_points())
            down = max(down, descent * prop.get_size_in_points())
    return up, down


def _lines(artist):
    """逐行的 `[(文字, 字体), …]`；逐段样式的行按各段自己的字体。"""
    rows = artist.get_text().split("\n")
    styled = getattr(artist, "_tavotto_line_runs", None)
    base = artist.get_fontproperties()
    lines = styled() if styled else None
    if lines is None:
        return [[(row, base)] for row in rows]
    return [[(run["text"], prop) for run, prop in line] or [("", base)] for line in lines]


def line_span(artist, y0: float, height: float) -> tuple[float, float]:
    """排版框 `(y0, height)`（文字自身坐标，像素）→ 按行高的 `(y0, height)`；量不了原样返回。"""
    try:
        if artist is None or artist.get_usetex() or artist.get_rotation() % 360:
            return y0, height
        glyphbox = _engine().glyphbox
        fig = glyphbox._root(artist.get_figure())
        lines = _lines(artist)

        def layout(line):
            """一行单独排出来的框在基线以上、以下多高（像素）。"""
            boxes = []
            for text, prop in line:
                probe = glyphbox.Text(0, 0, "", fontproperties=prop)
                probe.set_parse_math(artist.get_parse_math())
                boxes.append(glyphbox._probe(probe, text or " ", fig))
            return max(b.y1 for b in boxes), max(-b.y0 for b in boxes)

        px = fig.dpi / 72
        above, below = layout(lines[0])[0], layout(lines[-1])[1]
        # `"normal"` 行距（3.11 起）给多行文字首行之上、末行之下各补半个字体行距
        ls = getattr(artist, "get_linespacing", None)
        gap = 0.0
        # 单行的逐段画法也带这半行距（`mixedtext._line_metrics` 按两行量）
        styled = getattr(artist, "_tavotto_line_runs", None)
        padded = len(lines) > 1 or (styled is not None and styled() is not None)
        if padded and callable(ls) and ls() == "normal":
            gap = glyphbox._line_gap(artist.get_fontproperties(), fig.dpi) / 2
        first, last = y0 + height - gap - above, y0 + gap + below
        # 补的半行距不算进框里：框只到字体的行框，或更高的排版内容
        top = max(y0 + height - gap, first + _extent(artist, lines[0])[0] * px)
        bottom = min(y0 + gap, last - _extent(artist, lines[-1])[1] * px)
        return bottom, top - bottom
    except Exception:  # noqa: BLE001 — 画图途中不许因为量框失败而整张图画不出来
        return y0, height


def spread(artist, pad, x0, y0, width, height, size):
    """四边内距不同的框：换成按单一内距 `pad` 画时等效的 `(x0, y0, width, height)`。

    只在 `pad` 仍是四边平均值时生效；内距改过就按单一值画，撤销回平均值后四边回到原值。
    """
    margins = getattr(artist, "_tavotto_box_margins", None)
    if margins is None or artist.get_rotation() % 360 or abs(pad - sum(margins) / 4) > 1e-9:
        return x0, y0, width, height
    left, top, right, bottom = ((m - pad) * size for m in margins)
    return x0 - left, y0 - bottom, width + left + right, height + bottom + top


class LineRound(BoxStyle.Round):
    def __init__(self, pad=0.3, rounding_size=None, text=None):
        super().__init__(pad=pad, rounding_size=rounding_size)
        self.text = text

    def __call__(self, x0, y0, width, height, mutation_size):
        y0, height = line_span(self.text, y0, height)
        box = spread(self.text, self.pad, x0, y0, width, height, mutation_size)
        return super().__call__(*box, mutation_size)


class LineSquare(BoxStyle.Square):
    def __init__(self, pad=0.3, text=None):
        super().__init__(pad=pad)
        self.text = text

    def __call__(self, x0, y0, width, height, mutation_size):
        y0, height = line_span(self.text, y0, height)
        box = spread(self.text, self.pad, x0, y0, width, height, mutation_size)
        return super().__call__(*box, mutation_size)


def fit(artist, margins=None) -> None:
    """让这个 Text 的背景框（已有的或之后开的）按行高画。"""
    artist._tavotto_box_margins = margins
    artist._tavotto_box_styles = (LineRound, LineSquare)
    patch = artist.get_bbox_patch()
    if patch is not None:
        rounded = isinstance(patch.get_boxstyle(), BoxStyle.Round)
        pad = getattr(patch.get_boxstyle(), "pad", 0.3)
        patch.set_boxstyle(artist._tavotto_box_styles[not rounded](pad, text=artist))
