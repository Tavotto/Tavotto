"""公式与中文混排的文字分段排（ADR 0045 §7）：`$…$` 外面的汉字不再画成方框。

问题：matplotlib 只要一行字里有成对的 `$`，就把**整行**交给 mathtext——`$` 外面的字也一样，而 mathtext 的
正文部分只用一张脸（`findfont(prop)`，族列表第一环），没有逐字形回退。正文脸是 Arial / Liberation 这类
西文字体时，「浓度 ($\\mu$mol/L)」里的「浓度」就是两个方框（ADR 0045 的中文尾巴够不着它）。

做法与文字处理软件的混排同一个思路：把这一行切成几段，**每段交给能画它的那条路**，共用一条基线——

* 「正文脸画不出、回退链里有脸画得出」的中日韩字（下称外来字）连成的段：普通文字，走带回退链的字体属性，
  matplotlib 逐字形退到中文脸；
* 其余照旧：含 `$…$` 的段原样交给 mathtext（公式、上下标与原来一个像素都不差），不含公式的西文段是普通文字；
* 段两头的空白单独成段、按普通文字量（3.8 的 mathtext 量不准行尾空白的宽度）。

切点在**渲染器的两个入口**：`get_text_width_height_descent`（量）与 `draw_text`（画）。matplotlib 的 Text
排版、tight / constrained 布局、`get_window_extent`、命中框都经前者，所有后端（Agg 预览 / PNG、PDF、SVG
文字与路径两种、PS、路径特效）的落笔都经后者，所以热态、导出、写回重放走同一条路，结构上就一致。只用
renderer 的公开协议，3.8–3.11 同一份。

**什么都没变的情况占绝大多数**：行里没有 `$`、没有中日韩字、正文脸自己画得出、回退链也画不出（没装中文
字体）——四种都原样交给 matplotlib，字节不变。

**只在 Tavotto 接手的时段生效**（`arm()` / `disarm()`）：safe worker 在脚本跑完、采 baseline 时武装；native
只在屏障内武装，放行前撤掉——脚本自己的 `savefig` 存出来的仍是它在终端里会得到的那份（与 ADR 0045 尾巴
同一条纪律）。武装 / 撤除时清 matplotlib 的文字度量缓存：缓存键里没有「切不切段」。
"""

from __future__ import annotations

import functools
import math
import re
from contextlib import contextmanager

#: 中日韩字符类——与 `manifest._CJK_CHAR` / `preflight._CJK` 字面相同（`tests/test_cjk_figure_text.py` 看护）。
CJK_CHAR = re.compile("[⺀-⻿぀-ヿ㐀-䶿一-鿿豈-﫿＀-￯]")

#: matplotlib mathtext 的整行语法（`_mathtext.Parser`）：`non_math (math non_math)*`。非公式段里 `\$` 是转义的
#: 美元号；公式段是 `QuotedString('$', escChar='\\')`——反斜杠转义任意一个字符。
_NON_MATH = re.compile(r"(?:\\\$|[^$])*")
_MATH = re.compile(r"\$(?:\\.|[^\\$])*\$", re.S)

_ARMED = False
_MARK = "_tavotto_mixed_runs"


def armed() -> bool:
    """此刻是否分段排。manifest 的缺字扫描据此判 `$` 外的中日韩字由谁画（`manifest._glyph_scan`）。"""
    return _ARMED


def arm() -> None:
    """Tavotto 接手渲染：开始分段排（第一次顺带 `install()`）。幂等。"""
    global _ARMED
    install()
    if not _ARMED:
        _ARMED = True
        clear_text_metric_caches()


@contextmanager
def suspended():
    """这一段按脚本**自己**会得到的样子量字（不切段）：图幅、脚本 savefig 时的 tight 布局都是原件那一刻的
    事实，要与磁盘上的原件一致（ADR 0098）。出来时恢复进来前的状态。"""
    was = _ARMED
    disarm()
    try:
        yield
    finally:
        if was:
            arm()


def disarm() -> None:
    """交还给脚本（native 放行前）：停止分段排。幂等。"""
    global _ARMED
    if _ARMED:
        _ARMED = False
        clear_text_metric_caches()


def clear_text_metric_caches() -> None:
    """清 matplotlib 记下的文字度量（键里没有「切不切段」）。两代实现都认，认不出就什么都不做。

    3.8 / 3.10：一份全局 lru（`_get_text_metrics_with_cache_impl`）；3.11 起：按渲染器一份 lru，外层是
    `_get_text_metrics_function` 默认参数里的 WeakKeyDictionary——清掉外层，所有渲染器的内层随之作废。
    """
    from matplotlib import text as mtext

    impl = getattr(mtext, "_get_text_metrics_with_cache_impl", None)
    if impl is not None and hasattr(impl, "cache_clear"):
        impl.cache_clear()
    outer = getattr(mtext, "_get_text_metrics_function", None)
    defaults = getattr(outer, "__defaults__", None) or ()
    for d in defaults:
        if hasattr(d, "clear") and hasattr(d, "keys"):
            d.clear()


def _tokens(s: str) -> list[tuple[bool, str]] | None:
    """按 mathtext 的语法把一行切成 [(是公式, 原文)]；不合语法（落单的 `$`）回 None。"""
    out: list[tuple[bool, str]] = []
    i, n = 0, len(s)
    while True:
        m = _NON_MATH.match(s, i)
        if m.end() > i:
            out.append((False, m.group()))
        i = m.end()
        if i >= n:
            return out
        m = _MATH.match(s, i)
        if m is None:
            return None
        out.append((True, m.group()))
        i = m.end()


def _face_has(prop):
    """(正文脸画得出 ch?, 回退链里有脸画得出 ch?)——正文脸是 mathtext 用的那张（`findfont(prop)`），
    回退链是普通文字逐字形回退用的那一串（`fontManager._find_fonts_by_props`，3.6 起就在）。"""
    from matplotlib import font_manager as fm

    primary = fm.get_font(fm.findfont(prop))
    finder = getattr(fm.fontManager, "_find_fonts_by_props", None)
    chain = []
    if finder is not None:
        try:
            chain = [fm.get_font(p) for p in finder(prop)]
        except Exception:  # noqa: BLE001 — 链解析不出：当作没有回退，不切
            chain = []

    def has(ch: str) -> tuple[bool, bool]:
        code = ord(ch)
        if primary.get_char_index(code):
            return True, True
        return False, any(f.get_char_index(code) for f in chain)

    return has


def plan(s, prop, ismath) -> list[tuple[str, bool]] | None:
    """这一行要不要切、怎么切：[(段文字, 这段交不交给 mathtext)]；不切回 None（原样交给 matplotlib）。"""
    if not _ARMED or ismath is not True or not isinstance(s, str):
        return None
    if "$" not in s or CJK_CHAR.search(s) is None:
        return None
    toks = _tokens(s)
    if toks is None:
        return None
    has = None
    # 逐字归类：外来字 True，其余 False；公式段整段 False
    marks: list[tuple[bool, str, bool]] = []  # (外来, 文字, 是公式)
    found = False
    for is_math, text in toks:
        if is_math:
            marks.append((False, text, True))
            continue
        for ch in text:
            foreign = False
            if CJK_CHAR.match(ch):
                if has is None:
                    has = _face_has(prop)
                in_primary, in_chain = has(ch)
                foreign = not in_primary and in_chain
            found = found or foreign
            marks.append((foreign, ch, False))
    if not found:
        return None
    # 连续同类并段
    groups: list[tuple[bool, list[tuple[str, bool]]]] = []
    for foreign, text, is_math in marks:
        if groups and groups[-1][0] == foreign:
            groups[-1][1].append((text, is_math))
        else:
            groups.append((foreign, [(text, is_math)]))
    segs: list[tuple[str, bool]] = []
    for foreign, parts in groups:
        raw = "".join(t for t, _ in parts)
        if foreign:
            segs.append((raw, False))
            continue
        core = raw.strip()
        lead = raw[: len(raw) - len(raw.lstrip())]
        tail = raw[len(raw.rstrip()) :] if core else ""
        if lead:
            segs.append((lead, False))
        if core:
            if any(is_math for _, is_math in parts):
                segs.append((core, True))
            else:
                segs.append((core.replace("\\$", "$"), False))
        if tail:
            segs.append((tail, False))
    # 相邻的普通文字段并成一段（少一次落笔；回退链逐字形照样生效）
    merged: list[tuple[str, bool]] = []
    for text, is_math in segs:
        if merged and not is_math and not merged[-1][1]:
            merged[-1] = (merged[-1][0] + text, False)
        else:
            merged.append((text, is_math))
    return merged


def _measure_with(original):
    def get_text_width_height_descent(self, s, prop, ismath):
        segs = plan(s, prop, ismath)
        if segs is None:
            return original(self, s, prop, ismath)
        width = ascent = descent = 0.0
        for text, is_math in segs:
            w, h, d = original(self, text, prop, is_math)
            width += w
            ascent = max(ascent, h - d)
            descent = max(descent, d)
        return width, ascent + descent, descent

    _carry(original, get_text_width_height_descent)
    return get_text_width_height_descent


def _draw_with(original):
    def draw_text(self, gc, x, y, s, prop, angle, ismath=False, mtext=None):
        segs = plan(s, prop, ismath)
        if segs is None:
            return original(self, gc, x, y, s, prop, angle, ismath, mtext)
        theta = math.radians(angle or 0.0)
        dx, dy = math.cos(theta), math.sin(theta)
        if self.flipy():
            dy = -dy
        measure = self.get_text_width_height_descent
        pen = 0.0
        for text, is_math in segs:
            # 段两头的空白只占位、不落笔：SVG 文字模式下浏览器会吞掉 <text> 首尾的空格，字就挪了位置
            body = text if is_math else text.strip()
            if body:
                lead = text[: len(text) - len(text.lstrip())] if not is_math else ""
                at = pen + (measure(lead, prop, False)[0] if lead else 0.0)
                # mtext 不往下传：SVG 文字模式见到它会按整个 Text 的锚点摆位置，各段就叠在一处了
                original(self, gc, x + at * dx, y + at * dy, body, prop, angle, is_math, None)
            pen += measure(text, prop, is_math)[0]

    _carry(original, draw_text)
    return draw_text


def _carry(original, wrapper) -> None:
    """包装带上被包函数的属性（`functools.update_wrapper`）再打自己的标记。

    别的包装认自己的标记判幂等（`figcapture.install_agg_unhinted_glyph_fallback` 认
    `_tavotto_unhinted_fallback`，safe worker 每次 build 都调一遍）：标记丢了它就会在同一 worker 重试时再包一层，
    可信方法面对不上、存盘那一刻的还原就丢了（`matplotlib_patched`）。"""
    functools.update_wrapper(wrapper, original)
    setattr(wrapper, _MARK, True)


def _patch(cls, name: str, wrap) -> None:
    fn = cls.__dict__.get(name)
    if fn is None or getattr(fn, _MARK, False):
        return
    setattr(cls, name, wrap(fn))


def install() -> None:
    """在 matplotlib 各渲染器的「量字 / 画字」入口装上分段排。幂等；只改**自己定义了**该方法的类。

    装上之后仍由 `arm()` 决定是否生效。"""
    from matplotlib import backend_bases, textpath
    from matplotlib.backends import (
        _backend_pdf_ps,
        backend_agg,
        backend_pdf,
        backend_ps,
        backend_svg,
    )

    for cls in (
        backend_bases.RendererBase,
        backend_agg.RendererAgg,
        _backend_pdf_ps.RendererPDFPSBase,
        backend_svg.RendererSVG,
        textpath.TextToPath,
    ):
        _patch(cls, "get_text_width_height_descent", _measure_with)
    for cls in (
        backend_bases.RendererBase,
        backend_agg.RendererAgg,
        backend_pdf.RendererPdf,
        backend_ps.RendererPS,
        backend_svg.RendererSVG,
    ):
        _patch(cls, "draw_text", _draw_with)


# —— 一段文字里逐行 / 逐段换样式（Origin 的行内格式） ——————————————

_RUN_KEYS = frozenset({"text", "weight", "style", "family", "color", "scale", "underline"})
#: 下划线的中线在基线下方、线宽，均按字号的倍数（对着 Origin 2027 的导出量得）。
_UNDERLINE_DROP, _UNDERLINE_WIDTH = 0.14, 0.06


def set_runs(artist, lines, *, plain: str, color: str, follow: bool, pitch=None, step=None) -> None:
    """让这一个 Text 按段换样式来画；`get_text()` 仍是整段可编辑的原文。

    `lines` 逐行给出 `[{text, weight?, style?, family?, color?, scale?, underline?}, …]`。
    文字还是 `plain` 时逐段照画；改过字而行数不变时，`follow` 为真就让第 i 行沿用原第 i 行
    的样式（写回也这样），其余情况退回整段一种样式。`color` 是建图时的整段颜色：用户改过
    整体颜色后，各段不再保留自己的颜色。`pitch` 给出相邻两行基线的距离（按整段字号的倍数），
    缺省按 matplotlib 的行距；`step` 是改出来的新行（行数变了、没有逐段样式可沿用）用的行距。
    只挂在这一个实例上，不改 matplotlib。
    """
    from matplotlib.colors import to_rgba

    if any(set(run) - _RUN_KEYS for line in lines for run in line):
        raise ValueError("unknown text run style")
    base = to_rgba(color)
    original_layout, original_draw = artist._get_layout, artist.draw  # noqa: SLF001

    def current():
        """这一刻逐段画法用的 `(行, 行距)`；None 表示交回 matplotlib。"""
        text = artist.get_text()
        if lines and text == plain:
            return lines, pitch
        rows = text.split("\n")
        if follow and len(rows) == len(lines) and all(len(line) <= 1 for line in lines):
            # 原来的空行没有自己的样式：填进字就用整段的样式；清空的行也不留样式，与重新打开时一致
            return [
                [{**(line[0] if line else {}), "text": row}] if row else []
                for line, row in zip(lines, rows)
            ], pitch
        if step is None or len(rows) == 1:
            return None
        return [[{"text": row}] if row else [] for row in rows], [step] * (len(rows) - 1)

    def layout(renderer):
        state = current()
        if state is None:
            return original_layout(renderer)
        return _run_layout(artist, renderer, *state)[:3]

    def draw(renderer):
        state = current()
        if state is None or not artist.get_visible() or not artist.get_text():
            return original_draw(renderer)
        _draw_runs(artist, renderer, state[0], base, state[1])

    artist._get_layout = layout  # noqa: SLF001
    artist.draw = draw


# —— 图表文档的上下标与字体切换（``model.math_layout``） ——————————————

#: 一段公式里认的写法；出现别的（分式、根号、嵌套、其它命令）就整段交回 matplotlib。
_FACES = {"mathrm": {}, "mathit": {"style": "italic"}, "mathbf": {"weight": "bold"}}
_CHARS = r"[A-Za-z0-9+\-−.,' ()=/:]"
_FACED = re.compile(r"\\(mathrm|mathit|mathbf)\{((?:%s)*)\}" % _CHARS)
# 希腊字母与符号（来源适配量过的那些）；小写希腊字母缺省排斜体，upright_greek 时直立
_SYMBOLS = dict(
    zip(
        (
            "alpha beta gamma delta epsilon zeta eta theta iota kappa lambda mu nu xi pi rho "
            "sigma tau upsilon phi chi psi omega Gamma Delta Theta Lambda Xi Pi Sigma Upsilon "
            "Phi Psi Omega times pm cdot leftarrow rightarrow leq geq approx infty partial circ "
            "propto"
        ).split(),
        "αβγδϵζηθικλμνξπρστυϕχψωΓΔΘΛΞΠΣΥΦΨΩ×±·←→≤≥≈∞∂°∝",
    )
)
_BORROWED = frozenset("∝")
_SYMBOL = re.compile(r"\\([A-Za-z]+)")
_SCRIPT = re.compile(
    r"([\^_])\{(?:([0-9+\-−.,]+)|\\(mathrm|mathit|mathbf)\{((?:%s)*)\}|\\(circ))\}" % _CHARS
)


def _spaced(text: str, face: dict | None = None) -> list:
    """首尾空格单独成段：只占位不落笔，字从它实际开始处起画。"""
    pieces = re.split(r"^(\s+)|(\s+)$", text)
    return [{"text": piece, **(face or {})} for piece in pieces if piece]


def center_legend_keys(leg) -> None:
    """带上下标的图例行，示意随文字外框挪：上标行抬、下标行压。"""
    layout = getattr(leg.figure, "_tavotto_math_layout", None)
    if layout is None or "legend_shift" not in layout:
        return
    shift = layout["legend_shift"]
    for column in leg._legend_handle_box.get_children():  # noqa: SLF001
        for row in column.get_children():
            key_box, label = row.get_children()
            text = label._text  # noqa: SLF001
            lines = _lines(text.get_text(), layout)
            rises = [run.get("rise", 0) for run in lines[0]] if lines else []
            lift = shift["up"] * max([0, *rises]) + shift["down"] * min([0, *rises])
            if lift or hasattr(key_box, "_tavotto_lift"):
                _raise(key_box, leg.figure, lift * text.get_fontsize())


def _raise(box, figure, points: float) -> None:
    """排版照旧，画的时候把这一格抬高 ``points`` 磅（偏移量由外层排版给，改盒子本身会被抵消）。"""
    wrapped, box._tavotto_lift = hasattr(box, "_tavotto_lift"), points  # noqa: SLF001
    if wrapped:
        return
    original = box.set_offset

    def set_offset(xy):
        original((xy[0], xy[1] + box._tavotto_lift * figure.dpi / 72))  # noqa: SLF001

    box.set_offset = set_offset


def _lines(text: str, layout: dict, scale: float | None = None) -> list | None:
    """按 ``model.math_layout`` 的整组设置拆一段文字。"""
    return math_runs(
        text,
        layout["script_size"] if scale is None else scale,
        layout["script_shift"],
        drop=layout.get("subscript_shift"),
        paired_drop=layout.get("paired_subscript_shift"),
        upright_greek=layout.get("upright_greek", False),
    )


def math_runs(
    text: str,
    scale: float,
    shift: float,
    *,
    drop: float | None = None,
    paired_drop: float | None = None,
    upright_greek: bool = False,
) -> list | None:
    """一段文字按行拆成逐段画法；没有公式、或公式超出认得的写法时回 None。"""
    rows, found = [], False
    for row in text.split("\n"):
        toks = _tokens(row)
        if toks is None:
            return None
        runs: list[dict] = []
        for is_math, part in toks:
            if not is_math:
                runs += _spaced(part.replace(r"\$", "$"))
                continue
            found = True
            body, i, previous = part[1:-1], 0, ""
            while i < len(body):
                if m := _FACED.match(body, i):
                    pieces = _spaced(m[2], _FACES[m[1]])
                    for piece in pieces:
                        if "−" in piece["text"]:
                            piece["borrow_missing"] = True
                    runs += pieces
                    previous = ""
                elif m := _SCRIPT.match(body, i):
                    face = _FACES[m[3]] if m[3] else {}
                    char = _SYMBOLS[m[5]] if m[5] else m[2] or m[4]
                    run = {"text": char, **face, "scale": scale}
                    run["rise"] = shift if m[1] == "^" else -(shift if drop is None else drop)
                    if "−" in char:
                        run["borrow_missing"] = True
                    if previous and previous != m[1]:
                        run["over"] = True
                        if paired_drop is not None:  # 上下标并列：下标另有下移量
                            (run if m[1] == "_" else runs[-1])["rise"] = -paired_drop
                    runs.append(run)
                    previous = "" if previous else m[1]
                elif (m := _SYMBOL.match(body, i)) and m[1] in _SYMBOLS:
                    char = _SYMBOLS[m[1]]
                    leaning = char.islower() and not upright_greek
                    run = {"text": char, **({"style": "italic"} if leaning else {})}
                    # 只给公式里认出的记号借脸，来源自带的逐段文字照旧
                    runs.append({**run, "borrow": True} if char in _BORROWED else run)
                    previous = ""
                else:
                    return None
                i = m.end()
        rows.append(runs)
    return rows if found else None


def set_math_layout(figure, layout: dict, unit: float) -> None:
    """这张图里的上下标与字体切换按 ``layout`` 排；``unit`` 是一个画布字号单位合多少磅。

    挂在图上、画每个 Text 时看：标题、轴标题、刻度与图例条目都算，改过字照样。"""
    from matplotlib.legend import Legend
    from matplotlib.text import Text

    figure._tavotto_math_layout = dict(layout, unit=unit)  # noqa: SLF001
    if getattr(Text.draw, _MARK, False):
        return
    original_layout, original_draw = Text._get_layout, Text.draw  # noqa: SLF001

    def rows(artist):
        layout = getattr(artist.figure, "_tavotto_math_layout", None)
        if layout is None or "$" not in artist.get_text() or artist.get_usetex():
            return None
        size = artist.get_fontsize() * layout["unit"]
        scale = next(
            (
                script / body
                for body, script in layout.get("script_sizes", ())
                if abs(body - size) < 0.01
            ),
            layout["script_size"],
        )
        return _lines(artist.get_text(), layout, scale)

    def grow(artist) -> bool:
        # 图例的行距另行标定，行高不随上下标撑开
        owners = [ax.get_legend() for ax in artist.figure.axes]
        return not any(
            artist in legend.get_texts() for legend in [*owners, *artist.figure.legends] if legend
        )

    def _get_layout(self, renderer):
        if (lines := rows(self)) is None:
            return original_layout(self, renderer)
        return _run_layout(self, renderer, lines, grow=grow(self))[:3]

    def draw(self, renderer):
        if not self.get_visible() or (lines := rows(self)) is None:
            return original_draw(self, renderer)
        _draw_runs(self, renderer, lines, None, None, grow=grow(self))

    original_legend = Legend.draw

    def draw_legend(self, renderer):
        # 图例盒会因改字号、换条目整个重排，每次画之前按此刻的文字定示意的高低
        center_legend_keys(self)
        return original_legend(self, renderer)

    _carry(original_legend, draw_legend)
    Legend.draw = draw_legend
    _carry(original_layout, _get_layout)
    _carry(original_draw, draw)
    Text._get_layout, Text.draw = _get_layout, draw  # noqa: SLF001


def _run_prop(artist, run):
    prop = artist.get_fontproperties().copy()
    for key, setter in (("weight", "set_weight"), ("style", "set_style"), ("family", "set_family")):
        if key in run:
            getattr(prop, setter)(run[key])
    missing = run.get("borrow_missing") and not _has_glyph(prop, "−")
    if (run.get("borrow") or missing) and (face := _borrowed_face(prop)):
        family, path = face
        # 量宽按文件；写进 SVG 的字体链也点名它排最前，画布预览才和导出同一张脸
        prop.set_family([family, *prop.get_family()])
        prop.set_file(path)
    if "scale" in run:
        prop.set_size(prop.get_size_in_points() * run["scale"])
    return prop


def _has_glyph(prop, char: str) -> bool:
    from matplotlib import font_manager

    font = font_manager.get_font(font_manager.findfont(prop))
    return ord(char) in font.get_charmap()


def _borrowed_face(prop) -> tuple[str, str] | None:
    """正文字体里没有的字，借随包中文字体的脸（核过字节的文件，与系统装了什么无关）。"""
    from .bridgeboot import load_render_modules

    overrides = load_render_modules().overrides
    serif = overrides._is_serif_family(prop.get_family()[0])  # noqa: SLF001
    family = "Noto Serif SC" if serif else "Noto Sans SC"
    paths = overrides._bundled_faces().get(family, [])  # noqa: SLF001
    bold = "Bold" if prop.get_weight() in ("bold", 700) else "Regular"
    return next(((family, path) for path in paths if bold in path), None)


def _flat_lines() -> bool:
    """`Text._get_layout` 每行的形状：3.11 起是 `(文字, (宽, 上, 下), (x, y))`、末项给出整块的框；
    之前是 `(文字, (宽, 高), x, y)`、末项是末行的下伸。"""
    import matplotlib

    return matplotlib.__version_info__[:2] < (3, 11)


def _line_metrics(artist, renderer, prop):
    """(首行基线以上, 后续行基线以上, 基线以下)：问 matplotlib 本身，同一版本下与普通多行文字一致。

    3.11 之前行距只加在第二行起的上方，首行不加，所以两者分开给。"""
    from matplotlib.text import Text

    probe = Text(0, 0, "x\nx", fontproperties=prop, va="baseline", ha="left")
    probe.set_figure(artist.figure)
    probe.set_linespacing(artist._linespacing)  # noqa: SLF001
    bbox, info, _ = probe._get_layout(renderer)  # noqa: SLF001
    first, second = (row[3] if _flat_lines() else row[2][1] for row in info)
    below = -bbox.ymin
    return bbox.ymax - first, first - second - below, below


def _run_layout(artist, renderer, lines, pitch=None, *, grow=True):
    """与 `Text._get_layout` 同一套对齐规则，只是每一行由若干段接成。"""
    from matplotlib.transforms import Bbox

    dpi = artist.figure.dpi
    rows, y = [], 0.0
    for line in lines:
        pieces, width, above, tall, below = [], 0.0, 0.0, 0.0, 0.0
        for run in line or [{"text": ""}]:
            prop = _run_prop(artist, run)
            clean, ismath = artist._preprocess_math(run["text"])  # noqa: SLF001
            advance = renderer.get_text_width_height_descent(clean, prop, ismath)[0] if clean else 0
            top, inner, d = _line_metrics(artist, renderer, prop)
            rise = run.get("rise", 0) * artist.get_fontsize() * dpi / 72
            # over：与上一段叠放（同一个字的上下标），从它的起点画起
            start = pieces[-1][4] if run.get("over") else width
            pieces.append((clean, ismath, prop, {**run, "rise": rise}, start, advance))
            lift = rise if grow else 0
            width, below = max(width, start + advance), max(below, d - lift)
            above = max(above, (inner if rows else top) + lift)
            tall = max(tall, top + lift)
        if pitch and rows and len(pitch) == len(lines) - 1:
            step = pitch[len(rows) - 1] * artist.get_fontsize() * dpi / 72
            y = rows[-1][2] - step + above
            tall = above
        baseline = tall - y
        y -= above
        rows.append(("".join(p[3]["text"] for p in pieces), (width, tall, below), y, pieces))
        y -= below
    width = max(row[1][0] for row in rows)
    descent = rows[-1][1][2]
    ymin, ymax = rows[-1][2] - descent, 0.0
    align = artist._get_multialignment()  # noqa: SLF001
    share = {"left": 0.0, "center": 0.5, "right": 1.0}[align]
    offsets = [((width - row[1][0]) * share, row[2]) for row in rows]
    angle = artist.get_rotation()
    cos, sin = math.cos(math.radians(angle)), math.sin(math.radians(angle))

    def rotate(x, y):
        return cos * x - sin * y, sin * x + cos * y

    flat = [(0, ymin), (0, ymax), (width, ymax), (width, ymin)]
    turned = [rotate(*p) for p in flat]
    left, right = min(p[0] for p in turned), max(p[0] for p in turned)
    low, high = min(p[1] for p in turned), max(p[1] for p in turned)
    ha, va = artist.get_horizontalalignment(), artist.get_verticalalignment()
    mode = artist.get_rotation_mode()
    if mode != "anchor":
        if mode == "xtick":
            ha = artist._ha_for_angle(angle)  # noqa: SLF001
        elif mode == "ytick":
            va = artist._va_for_angle(angle)  # noqa: SLF001
        ox = {"left": left, "right": right, "center": (left + right) / 2}[ha]
        oy = {
            "bottom": low,
            "top": high,
            "center": (low + high) / 2,
            "baseline": low + descent,
            "center_baseline": low + (high - low) - baseline / 2,
        }[va]
    else:
        ox = {"left": 0, "right": width, "center": width / 2}[ha]
        oy = {
            "bottom": ymin,
            "top": ymax,
            "center": (ymin + ymax) / 2,
            "baseline": ymax - baseline,
            "center_baseline": ymax - baseline / 2,
        }[va]
        ox, oy = rotate(ox, oy)

    def place(x, y):
        rx, ry = rotate(x, y)
        return rx - ox, ry - oy

    bbox = Bbox.from_bounds(left - ox, low - oy, right - left, high - low)
    placed = [place(*at) for at in offsets]
    if _flat_lines():
        info = [
            (text, (w, tall + below), *at)
            for (text, (w, tall, below), _, _), at in zip(rows, placed, strict=True)
        ]
        tail = descent
    else:
        info = [(row[0], row[1], at) for row, at in zip(rows, placed, strict=True)]
        tail = (place(*flat[0]), (width, ymax - ymin))
    segments = []
    for row, (x, y) in zip(rows, offsets, strict=True):
        for clean, ismath, prop, run, start, advance in row[3]:
            line = None
            if run.get("underline") and advance:
                size = prop.get_size_in_points() * dpi / 72
                under = y - _UNDERLINE_DROP * size
                line = (place(x + start, under), place(x + start + advance, under))
            segments.append((clean, ismath, prop, run, place(x + start, y + run["rise"]), line))
    return bbox, info, tail, segments


def _draw_runs(artist, renderer, lines, base, pitch, *, grow=True) -> None:
    from matplotlib.colors import to_rgba
    from matplotlib.path import Path
    from matplotlib.transforms import IdentityTransform

    artist._renderer = renderer  # noqa: SLF001
    renderer.open_group("text", artist.get_gid())
    segments = _run_layout(artist, renderer, lines, pitch, grow=grow)[3]
    anchor = artist.get_transform().transform(artist.get_unitless_position())
    if artist.get_bbox_patch():
        artist.update_bbox_position_size(renderer)
        artist.get_bbox_patch().draw(renderer)
    height = renderer.get_canvas_width_height()[1]

    def device(point):
        x, y = anchor[0] + point[0], anchor[1] + point[1]
        return x, height - y if renderer.flipy() else y

    own = to_rgba(artist.get_color()) == base
    for clean, ismath, prop, run, at, under in segments:
        gc = renderer.new_gc()
        artist._set_gc_clip(gc)  # noqa: SLF001
        gc.set_alpha(artist.get_alpha())
        gc.set_url(artist.get_url())
        ink = to_rgba(run["color"] if own and "color" in run else artist.get_color())
        gc.set_foreground(ink, isRGBA=True)
        if clean.strip():
            renderer.draw_text(
                gc, *device(at), clean, prop, artist.get_rotation(), ismath=ismath, mtext=None
            )
        if under:
            # 路径走画布坐标（y 向上），翻转由后端自己做
            # 线宽按磅给，各后端自己换成像素
            gc.set_linewidth(prop.get_size_in_points() * _UNDERLINE_WIDTH)
            points = [(anchor[0] + p[0], anchor[1] + p[1]) for p in under]
            renderer.draw_path(gc, Path(points), IdentityTransform())
        gc.restore()
    renderer.close_group("text")
    artist.stale = False
