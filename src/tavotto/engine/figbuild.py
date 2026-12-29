"""图形配方 → 真正的 matplotlib Figure（契约：`docs/figure-recipe-contract.md`）。只做分发。

worker 平铺 import。这里与三个画法模块都不许读 `recipe["source"]`：画法只认配方，不认来源语言。
"""

from __future__ import annotations

import contextlib
import re

import matplotlib
from matplotlib import _mathtext, font_manager, mathtext
from matplotlib.backends.backend_agg import get_hinting_flag
from matplotlib.figure import Figure

import figaxes
import figguides
import figmarks
import figrecipe
import mixedtext
import overrides

_BODY_FONT = "Arial"
_OPENER = re.compile(r"\\math(?:it|bf|bfit|rm)$|[_^]$")


def _in_text_group(source: str, at: int) -> bool:
    """`at` 所在的最里层花括号是不是字体命令（`\\mathit{…}`）或上下标（`_{…}` `^{…}`）的。"""
    opened: list[bool] = []
    for brace in re.finditer(r"(?<!\\)[{}]", source[:at]):
        if brace[0] == "{":
            opened.append(bool(_OPENER.search(source, 0, brace.start())))
        elif opened:
            opened.pop()
    return bool(opened) and opened[-1]


def _draw_group_text_as_written() -> None:
    """字体命令和上下标里的字是文字，不是算式：R 原样画，matplotlib 会给标点和运算号加空、把
    连字符换成减号（「vs.」后面多出一截，「PD-1」里的横线变长，「2+」被撑开）。编辑框要求公式串用这种写法，
    所以只能在排版这一侧改。用的是私有接口，对不上就保持原样。"""
    parser = getattr(_mathtext, "Parser", None)
    plain = getattr(parser, "symbol", None)
    if plain is None or getattr(plain, "_tavotto", False):
        return

    def symbol(self, s, loc, toks):
        char = toks["sym"]
        if len(char) == 1 and not char.isalnum() and _in_text_group(s, loc):
            # 「-1」开头的横线仍是减号
            if char != "-" or s[loc - 1].isalnum():
                return [_mathtext.Char(char, self.get_state())]
        return plain(self, s, loc, toks)

    symbol._tavotto = True
    parser.symbol = symbol
    # 语法在建解析器时就绑定了方法：已经建过的要重建
    mathtext.MathTextParser._parser = None


def _pack_scripts_like_r() -> None:
    """R 的上下标前后不留缝，matplotlib 默认各留一点（Ca²⁺ 后面的字整体右移近 1 pt）。
    正文字体走的是这套基础常量；私有接口，没有就保持原样。"""
    constants = getattr(_mathtext, "FontConstantsBase", None)
    for name in ("script_space", "delta"):
        if hasattr(constants, name):
            setattr(constants, name, 0)


def _cramped_at(s: str, loc: int) -> float:
    """`loc` 处的上标在 R 里抬多高（x 高的倍数，plotmath.c 的 sigma13/14/15）：正文 0.95，上标与分子里 0.825，
    下标、分母、根号里（TeX 的 cramped）0.7。mathtext 自里向外排，只能从源串看外面套着什么。"""
    opened: list[str] = []
    head, pending = "", []
    for token in re.finditer(r"\\[A-Za-z]+|\\.|.", s[:loc]):
        piece = token.group()
        if piece == "{":
            opened.append(pending.pop(0) if pending else head)
            head = ""
        elif piece == "}":
            head = ""
            if opened:
                opened.pop()
        elif piece in ("\\frac", "\\dfrac"):
            pending = ["num", "den"]
        elif piece == "\\genfrac":
            pending = ["", "", "", "", "num", "den"]
        elif piece == "\\sqrt":
            head = "sqrt"
        else:
            head = piece if piece in "^_" else "" if head != "sqrt" else head
    if any(kind in ("_", "den", "sqrt") for kind in opened):
        return 0.7
    return 0.825 if any(kind in ("^", "num") for kind in opened) else 0.95


def _raise_scripts_like_r() -> None:
    """上下标的抬高 / 下沉照 R（plotmath.c 的 RenderSup / RenderSub）：matplotlib 的上标比 R 低 0.25 个 x 高。
    只换它排版用的那几个常量，只在配方图的字体设置下换；私有接口，没有就保持原样。"""
    parser = getattr(_mathtext, "Parser", None)
    plain = getattr(parser, "subsuper", None)
    if plain is None or getattr(plain, "_tavotto", False):
        return

    def subsuper(self, s, loc, toks):
        if matplotlib.rcParams["mathtext.rm"] != _BODY_FONT:
            return plain(self, s, loc, toks)
        state = self.get_state()
        small, tall = (
            state.fontset.get_metrics(state.font, "rm", glyph, state.fontsize, state.dpi).iceberg
            for glyph in "xX"
        )
        consts = state.fontset.get_font_constants()
        drop = tall / (small * _mathtext.SHRINK_FACTOR)
        ours = {
            "sup1": _cramped_at(s, loc),
            "sub1": 0.35,
            "sub2": 0.45 * tall / small,
            "supdrop": 0.3861111 * drop,
            "subdrop": 0.05 * drop,
        }
        scripts = toks.get("subsuper", [])
        if len(scripts) == 2 and scripts[0] == "_":
            # 只有下标时 R 还看下标本身多高（RenderSub：高出 0.8 个**缩小后**的 x 高就再往下放）；
            # matplotlib 那一支量的是正文的 x 高，这里并进它的最小下沉量
            high = scripts[1].height * _mathtext.SHRINK_FACTOR / small
            ours["sub1"] = max(ours["sub1"], high - 0.8 * _mathtext.SHRINK_FACTOR)
        kept = {name: getattr(consts, name) for name in ours}
        for name, value in ours.items():
            setattr(consts, name, value)
        try:
            return plain(self, s, loc, toks)
        finally:
            for name, value in kept.items():
                setattr(consts, name, value)

    subsuper._tavotto = True
    parser.subsuper = subsuper
    mathtext.MathTextParser._parser = None


def use_defaults() -> None:
    """配方图的进程级绘图选项，建图与渲染都要在它之下：不读用户的 matplotlibrc（全局开了 LaTeX、改了线宽
    都不该影响一张 R 图）。字形微调（`text.hinting`）保持默认：关掉后字宽与 R 对不上，长标签整行错开。"""
    matplotlib.rcdefaults()
    # 配方图没有「脚本原来的输出设置」：快照留下的 PDF 会被导出直接用，一样按 TrueType 嵌字。
    # 与正文字体装没装无关，必须在下面的提前返回之前
    matplotlib.rcParams.update({"pdf.fonttype": 42, "ps.fonttype": 42})
    _draw_group_text_as_written()
    # 公式默认用 DejaVu：粗体比 R 的正文字体宽出一截。指到正文字体，没装时保持默认
    try:
        font_manager.findfont(_BODY_FONT, fallback_to_default=False)
    except ValueError:
        return
    _pack_scripts_like_r()
    _raise_scripts_like_r()
    # R 的 plotmath 从 Symbol 字体取希腊字母与运算符；画法串用 \\mathcal 指到它
    if symbol := figaxes.symbol_family():
        matplotlib.rcParams["mathtext.cal"] = symbol
    matplotlib.rcParams.update(
        {
            "mathtext.fontset": "custom",
            "mathtext.rm": _BODY_FONT,
            "mathtext.it": f"{_BODY_FONT}:italic",
            "mathtext.bf": f"{_BODY_FONT}:bold",
            "mathtext.bfit": f"{_BODY_FONT}:italic:bold",
            "mathtext.sf": _BODY_FONT,
            "mathtext.fallback": "stixsans",
        }
    )


#: 字宽逐字量过相同的替代字体：请求的族 → (替代, 是否只在全是 ASCII 时成立)。没量过的不收。
#: Helvetica / Times / Courier 与后两者只在 ASCII 上逐字相同（希腊字母、间隔号等不同）
_SAME_WIDTH = {
    "Arial": (("Liberation Sans", False),),
    "Liberation Sans": (("Arial", False),),
    "Helvetica": (("Arial", True), ("Liberation Sans", True)),
    "Times New Roman": (("Liberation Serif", False),),
    "Liberation Serif": (("Times New Roman", False),),
    "Times": (("Times New Roman", True), ("Liberation Serif", True)),
    "Courier New": (("Liberation Mono", False),),
    "Liberation Mono": (("Courier New", False),),
    "Courier": (("Courier New", True), ("Liberation Mono", True)),
}
_GENERIC = {"sans", "sans-serif", "sans serif", "serif", "mono", "monospace"}
#: 从这里往上是中日韩文字与全角标点：各家字体都是一字一格
_CJK_FROM = 0x2E80


def _face(family: str, bold: bool, italic: bool):
    """这个族的这一张脸（字体对象）；族没装、或装着但没有要的粗 / 斜体回 None。
    matplotlib 找不到时自己会换一张、只记一行日志，所以这里不许它回退，还要看拿到的脸对不对。"""
    if not overrides.font_installed(family):
        return None
    try:
        path = font_manager.findfont(
            font_manager.FontProperties(
                family=[family],
                weight="bold" if bold else "normal",
                style="italic" if italic else "normal",
            ),
            fallback_to_default=False,
        )
    except ValueError:
        return None
    face = overrides.open_font_face(str(path), overrides.font_face_index(path))
    flags = getattr(face.style_flags, "value", face.style_flags)  # 新版是枚举旗标
    # 中文字体的「粗」常是 Semibold：旗标不置位，看字重
    heavy = flags & 2 or (face.get_sfnt_table("OS/2") or {}).get("usWeightClass", 400) >= 600
    if (italic and not flags & 1) or (bold and not heavy):
        return None
    return face


def _draws(face, words: list) -> bool:
    """位图渲染器取不取得出这些字：有的系统字体（macOS 的 Courier）装着、查得到字，一微调字形就报错。"""
    chars = {c for s in words for c in s if face.get_char_index(ord(c))}
    face.set_size(12, 200)
    try:
        for char in sorted(chars):
            face.load_char(ord(char), flags=get_hinting_flag())
    except RuntimeError:
        return False
    return True


def _texts(node, default: str):
    """配方里每一处带字的节点：(族, 粗, 斜, 这个节点自己的全部字符串)。"""
    if isinstance(node, list):
        for item in node:
            yield from _texts(item, default)
        return
    if not isinstance(node, dict):
        return
    words = []
    for value in node.values():
        for item in value if isinstance(value, list) else [value]:
            if isinstance(item, str):
                words.append(item)
            elif isinstance(item, list):
                words.extend(s for s in item if isinstance(s, str))
        yield from _texts(value, default)
    spread = [
        v if isinstance(v, list) and v else [v]
        for v in (node.get("family") or default, node.get("weight"), node.get("style"))
    ]
    for k in range(max(map(len, spread))):
        family, weight, style = (v[k % len(v)] for v in spread)
        yield family or default, weight == "bold", style in ("italic", "oblique"), words


def _is_formula(text: str) -> bool:
    count = len(re.findall(r"(?<!\\)\$", text))
    return count > 0 and count % 2 == 0


def _resolve_fonts(recipe: dict) -> dict:
    """开画前逐个字体确认，返回要替换的 {请求的族: 替代}。画不成原样就抛 `RecipeError`，调用方退回原来的画法。"""
    # 没写族名时画法用的是进程缺省（`use_defaults` 之后即 matplotlib 自带的 DejaVu Sans）
    default = (recipe.get("font") or {}).get("family") or "DejaVu Sans"
    nodes = list(
        _texts([recipe.get(k) for k in ("font", "panels", "marks", "guides", "texts")], default)
    )
    strings = [s for *_, words in nodes for s in words]
    ascii_only = all(ord(c) < 128 or ord(c) >= _CJK_FROM for s in strings for c in s)
    swaps: dict[str, str] = {}
    for family, bold, italic, words in nodes:
        if str(family).lower() in _GENERIC:
            raise figrecipe.RecipeError(f"font: no concrete family name ({family!r})")
        used = swaps.get(family, family)
        face = _face(used, bold, italic)
        if face is None and not overrides.font_installed(family):
            for alternate, only_ascii in _SAME_WIDTH.get(family, ()):
                if (ascii_only or not only_ascii) and _face(alternate, bold, italic):
                    swaps[family], used = alternate, alternate
                    face = _face(alternate, bold, italic)
                    break
        if face is None:
            style = "".join([" bold" * bold, " italic" * italic])
            raise figrecipe.RecipeError(f"font not installed: {family}{style}")
        if not _draws(face, words):
            raise figrecipe.RecipeError(f"font cannot be drawn: {used}")
        # 正文字体里没有的字（中文等）由回退链接手：链上也没有就是一排豆腐块
        missing = {c for s in words for c in s if ord(c) > 127 and not face.get_char_index(ord(c))}
        for name in overrides.fallback_tail() if missing else ():
            other = _face(name, False, False)
            if other is None:
                continue
            found = {c for c in missing if other.get_char_index(ord(c))}
            if (
                bold
                and any(ord(c) >= _CJK_FROM for c in found)
                and _face(name, True, False) is None
            ):
                raise figrecipe.RecipeError(f"font not installed: {name} bold")
            missing -= found
        if missing:
            raise figrecipe.RecipeError(f"font: no installed font has {''.join(sorted(missing))!r}")
    if any(_is_formula(s) for s in strings):
        # 公式的字体是进程级的一套（`use_defaults`），正文与它不是同宽的一家时画出来是两种字
        try:
            font_manager.findfont(_BODY_FONT, fallback_to_default=False)
            family_of_formulas = {_BODY_FONT, "Liberation Sans", "Helvetica"}
        except ValueError:
            family_of_formulas = {"DejaVu Sans"}
        else:
            # 装着正文字体却没调 `use_defaults`：公式会悄悄落到 DejaVu，量出来和画出来的宽都是错的
            if matplotlib.rcParams["mathtext.rm"] != _BODY_FONT:
                raise figrecipe.RecipeError("font: call figbuild.use_defaults() before building")
        other = sorted({str(f) for f, *_ in nodes} - family_of_formulas)
        if other:
            raise figrecipe.RecipeError(f"font: formulas cannot be set in {other[0]}")
    return swaps


def build(recipe: dict) -> Figure:
    figrecipe.validate(recipe)
    # 版面按量到的字宽字高摆：量字时就要和最终渲染一样分段排（中文 + 上下标）
    armed = mixedtext.armed()
    mixedtext.arm()
    try:
        swaps = _resolve_fonts(recipe)
        # 走产品现有的字体替换：文字仍记着请求的族名（属性页按它标「未安装」），后面接替代
        with (
            overrides.chart_font_substitutes({k: ("", v) for k, v in swaps.items()})
            if swaps
            else contextlib.nullcontext()
        ):
            return _build(recipe)
    finally:
        if not armed:
            mixedtext.disarm()


def _build(recipe: dict) -> Figure:
    width, height = recipe["size"]
    fig = Figure(figsize=(width / 72, height / 72))
    fig.patch.set_facecolor(recipe.get("background") or "none")
    figaxes.stroke_patch(fig.patch, recipe.get("background_line"))
    axes = {panel["id"]: figaxes.add_panel(fig, recipe, panel) for panel in recipe["panels"]}
    drawn = {}
    for order, mark in enumerate(recipe["marks"]):
        drawn[mark["id"]] = figmarks.draw(
            axes[mark["panel"]], recipe, mark, zorder=2 + order * 0.01
        )
    for ax in axes.values():
        figmarks.keep_dashes_whole(ax)
    # 画完系列再定坐标范围与刻度：画法会触发自动缩放
    for panel in recipe["panels"]:
        figaxes.finish_panel(fig, axes[panel["id"]], recipe, panel)
    figguides.add_guides(fig, axes, recipe, drawn)
    figguides.add_texts(fig, axes, recipe)
    figaxes.check_widths(fig)
    return fig
