"""整张示意图：模型直接写 SVG，程序照原样落成画布上可编辑的对象（ADR 0223 修订 2026-12-23）。

分工：**怎么画、画在哪、谁盖住谁全由模型定**，程序不挪位置、不改大小、不换前后顺序。程序只做三件事：
把写法收干净（`tidy`）、换成画布对象（`to_objects`，解析走 `rendercore.svgimport` 的受限解析器）、
量出确定的毛病给看图修正那一轮参考（`findings`）。

一个 SVG 单位 = 页面上 1 mm，原点 = 页面左上角。"""

from __future__ import annotations

import html
import math
import re

from .. import richtext
from ..rendercore import svgimport
from . import agentobjects, drawclean, drawdetail, drawlinks, mechcheck, scenecurves, vectorgeom

PT = svgimport.MM_PER_PT
#: 组最多几层、一条虚线最多几段（与 `profiles/agent_objects.json` 的预算同一个数，超出的收拢，不为它退回整张图）
MAX_DEPTH = 4
MAX_DASH = 12
#: 两端直线距离超过这么多，才认它是一根线而不是自己画的箭头头的一笔
HEAD_MM = 8.0
MIN_STROKE_PT, MAX_STROKE_PT = 0.1, 20.0
MIN_TEXT_PT, MAX_TEXT_PT = 3.0, 200.0
#: 淡到这个程度的线当底纹，字压在上面不算毛病
FAINT = 0.35


class SvgDrawError(ValueError):
    """这段 SVG 用不了。`detail` 是一句给模型看的原因。"""

    def __init__(self, detail: str):
        super().__init__(detail)
        self.detail = detail


# ------------------------------------------------------------------ 提示词
_WRITING = """## 先想清楚
- 这张图要讲明白什么：状态从什么变成什么、因为什么。每样东西、每个箭头都为它服务，用不上的不画；指令提到的都要画出来。
- **先列关系再画**：把图里每个表示流向、转化、作用、先后的箭头对应的「谁作用于谁」想准，写成 `<svg>` 里的第一个标签 `<desc>`，一行一条：`1 | 从谁 -> 到谁 | 是什么`。「谁」就是图上那样东西的 `<g>` 的 id；从图外来或到图外去的那一端写 `-`。画这条关系的箭头，在它的 `<g>` 上写 `data-link='1'`。清单里的每一条都要画出来，方向一致，尾挨着「从谁」、尖挨着「到谁」；没有这类箭头的图不写。
- 构图：主体要大，阅读顺序一眼看得出，留白匀称，各块对齐。需要时才配局部放大，放大的内容要和原处对得上，用细线连到取样的位置。
- 风格由你按题目选，不要每次都一样：可以是干净的平涂、克制的渐变与高光、精密的线稿加剖面线、浓淡分明的灰阶加一个强调色……选定以后全图一致：3–5 个主色，同一种东西处处同色、不同含义不同色；主轮廓、次轮廓、引线三档线宽。用户说了风格或配色就照用户的；页面上已有图的话与它协调。要耐看、克制、精致，像顶级期刊里的插图，不像演示文稿的模板；不要用大面积底色块和装饰性的外框来撑场面。
- 把微观结构真的画出来：由许多小单元组成的东西就画出那一堆，挨着的真的挨着，形状和大小有自然的变化。
- 科学关系要准：接触的真的接触，包在里面的真的在里面，谁盖住谁要对（后写的盖住先写的）；箭头的方向和指到的地方要对；同一样东西在各个阶段、放大图里长得一样。

## 文字
- 读者没看过指令：每样关键的东西头一次出现都标名字，放在旁边的空处，必要时用细引线指到它身上，引线不穿过别的字。
- 文字不压线、不压图形的边、不互相重叠，不超出它所在的框。先估宽再摆：一个拉丁字母约 0.55 个字号宽，一个汉字 1 个字号宽。
- 单位是毫米：正文字号 2.6–3.2，标题与步骤名 3.6–4.2，不小于 2.3。图上的字用指令要求的语言，没说就用指令的语言。不加指令里没有的数值。

## SVG 的写法
- 一个单位就是页面上的 1 毫米：`viewBox='0 0 {w} {h}'`，画面四周留 4 以上的边。
- 可用：g、rect（可 rx）、circle、ellipse、line、polyline、polygon、path、text、tspan、defs、linearGradient、radialGradient、use、transform。样式直接写成属性。
- 不用：filter、mask、clipPath、pattern、marker、image、foreignObject、style 标签、脚本、外部链接。边上被切掉一半的东西直接画成切好的形状；箭头的头自己画成小三角形（长是箭杆线宽的 4 倍、宽 3.4 倍，颜色相同），与箭杆放在同一个 g 里，箭杆只画到三角形的底边；一根箭杆配一个头，各写各的。
- **方便别人接着改**：说得出名字的每样东西是一个 `<g id='它的名字'>`（名字用图上文字的语言，字词之间用下划线，不重复），它的标签和引线也放在里面；步骤或区域再包一层，最多三层。
- 轮廓用尽量少的点：曲线的点落在最凸、最凹和转折的地方，中间交给曲线，不用一串短折线去凑；不相连的两样东西分开写，不塞进同一个 path。
- 重复很多次的小东西先在 defs 里定义一次，再用 `<use>`（defs 里的 id 会成为组名，同样写成看得懂的名字，不写缩写代号）；坐标最多两位小数。整段控制在 25000 个字符以内。
- 字体写在最外层：font-family='Arial, Helvetica, sans-serif'（适合衬线体的题目写 'Times New Roman, serif'）。文字的换行用带 x 和 dy 的 tspan。
- 属性一律用单引号。"""


def _page(page: dict | None) -> tuple[float, float]:
    page = page if isinstance(page, dict) else {}
    w, h = (page.get(k) for k in ("w", "h"))
    ok = all(isinstance(v, (int, float)) and not isinstance(v, bool) and v > 0 for v in (w, h))
    return (float(w), float(h)) if ok else (180.0, 120.0)


_COMPLEX = """## 信息多时怎样画
- 先沿原文理出主过程、并行分支、回路、对照和证据强弱。复杂题直接交付一张完整的科研插图。不要把各阶段缩成排成一行的方框，也别用成百个相同小点冒充结构。
- 让读者能从总览追到真正起作用的界面。需要多个尺度时，以共享形态或取样线连接实物、剖面、局部放大。放大处保持接触侧、朝向、空隙和相邻物。并列状态共享视角。空间与对应关系优先于装饰。
- 材质靠结构表达。在同一光源下区分迎光面、背光面、切口厚度、内壁和接触处的投影。光泽用收窄的渐变和局部高光，纹理顺着表面。透明层要能看见其后的结构。细线只解释局部，不能抢主轮廓。以学科和用户指定的风格为准。
- 用 `<defs><g id='部件'>…</g></defs>` 保存一套可编辑的轮廓、剖面和高光。`<use href='#部件' x='…' y='…'/>` 逐个放置。共享的细节只写一次，条件差异、文字和箭头单独画。必要时把一排再存为一个组复用。总计不要超过 2000 个可编辑对象。
- 重要的箭头在主稿逐支画明白，关系、图例和条件不要省。为每组留下短而稳定的名字。最后按目标栏宽检查，隐藏颜色也能读出关键差别。"""


def writing_rules(page: dict | None) -> str:
    w, h = _page(page)
    return _WRITING.replace("{w}", f"{w:g}").replace("{h}", f"{h:g}") + "\n\n" + _COMPLEX


SURE = "用户点的是「绘制机理图」：这次就是要从零画一整张，一定回 `draw_svg`；指令只有一个题目时，由你决定讲清它需要画哪些东西。"


_DETAIL = """优先在一个 SVG 内直接画完。仅在复杂轮廓确实一次写不下时，可以再用一次回答补充细节。
第一份 SVG 仍须完整闭合，先画出全部分区、叠放、主轮廓、关键关系、图例和文字。把暂未画完的部件写成 `<g id='唯一组名' data-detail='要画什么、局部坐标与尺寸、光源、材质和接触侧'/>`。在它外面写好 transform，或在 defs 里定义并用 use 放好每个实例。只在要续画的空组上写这个属性，最多 12 处。不要留空标签、待定箭头或让程序替你布局。下一问会一次补完所有空组。"""


def offer_block(page: dict | None, sure: bool = False) -> str:
    """接在第一问的用户内容后：从零画一整张图时直接写 SVG。小改动不受影响。"""
    return "\n".join(
        [
            "<whole_figure>",
            "指令是要**从零画一整张示意图**（要新增的东西在 5 个以上）时，不要用 `add` 逐条拼，也不受上面锚点、样式变量、条数那些写法的限制："
            '你就是一位资深科研插画师，直接写一整段 SVG，回 {"ops": [{"op": "draw_svg", "svg": "<svg …>…</svg>"}], "unhandled": []}。'
            "其余指令照旧，不要写 `draw_svg`。页面上已有的东西不用重画，也不要压在上面。",
            *([SURE] if sure else []),
            writing_rules(page),
            _DETAIL,
            "</whole_figure>",
        ]
    )


SHORTER = (
    "<repair>\n上一次写得太长，没有写完。保留主过程、所有分支、证据限定、放大关系和文字。"
    "用 `<use>` 复用细节，仍写不下的复杂部件按约定用 data-detail 留在准确位置。"
    "这一问完整闭合的 SVG 控制在 15000 个字符以内。\n</repair>"
)


AS_SVG = (
    "<repair>\n上一次用 `add` 一条条拼整张图，没有拼成。请改用 `<whole_figure>` 里的写法：只回一条 `draw_svg`，"
    "里面是整张图的 SVG。\n</repair>"
)


def built_from_items(proposal: dict, limit: int) -> bool:
    """整张图被模型用一大批 `add` 条目去拼（该写 `draw_svg` 而没写）：收下的和被丢掉的都算。"""
    ops = [*(proposal.get("ops") or []), *(u.get("op") for u in proposal.get("unhandled") or [])]
    return any(
        isinstance(op, dict)
        and op.get("op") == "add"
        and isinstance(op.get("items"), list)
        and len(op["items"]) > limit
        for op in ops
    )


def review_capacity(budget: int, length: int) -> int:
    return budget + min(length, drawdetail.MAX_SHEET_CHARS + drawdetail.MAX_FILL_CHARS)


def revise_parts_system(page: dict | None) -> str:
    return (
        "你在完成自己画的整张期刊插图。以下是首稿的规则，继续使用原有的视觉语言。\n"
        + writing_rules(page)
        + "\n这次只写指定组的内部，不重画整张 SVG 或另列关系。一个组里只包含能直接绘制的 SVG 内容。"
    )


def revise_system(page: dict | None) -> str:
    return "\n\n".join(
        [
            "你是一位资深科研插画师，正在检查自己为论文画的示意图。原来画图时的要求如下，修改时同样遵守。",
            writing_rules(page),
            "## 输出\n只输出一个 JSON 对象，不要解释，不要 Markdown 围栏：\n"
            '{"seen": [一句话, …], "links": [{"n": 1, "ok": true, "why": "一句话"}, …], "edits": [{"old": "原文里的一段", "new": "换成的内容"}, …]}\n'
            "- `seen`：先当一个没看过指令的读者把图从头看一遍，写下真的看到的毛病（最多 8 条，按严重程度排）。\n"
            "- `links`：有 `<links>` 时逐条答，一条也不跳过；`ok` 写 false 的必须有对应的 `edits`。没有 `<links>` 就给空的。\n"
            "- `edits`：逐条改。`old` 从现在的 SVG 里**逐字**抄一段，长到在全文只出现一次（通常抄整个标签）；`new` 是替换后的内容，"
            "空字符串 = 删掉；要新增就抄一个相邻的标签，在 `new` 里连它一起写。\n"
            "- 只改有毛病的地方，不重画、不换风格；已经合适就给空的 `edits`。",
        ]
    )


def _links_block(links: list[dict]) -> list[str]:
    if not links:
        return []
    return [
        "<links>",
        "这张图要讲的关系，逐条对照，每条都在 `links` 里答：先想这条关系本身对不对（科学上、与指令），再在图上找到它的箭头，看从哪到哪、旁边的字说的是不是它；"
        "最后想指令要讲的关系有没有漏。不对的、漏的都要在 `edits` 里改，清单和箭头一起改。",
        *[
            f"{drawlinks.said(k)}（{'程序量到：' + k['problem'] if k['problem'] else '程序没有量出毛病，两样东西挨着或套着时量不准，方向要自己看'}）"
            for k in links
        ],
        "</links>",
    ]


def revise_prompt(
    svg: str, instruction: str, found: list[str], with_image: bool, links: list[dict] | None = None
) -> str:
    return "\n".join(
        [
            "<instruction>",
            instruction.strip(),
            "</instruction>",
            "附图是这段 SVG 落到页面上之后的样子，以它为准。"
            if with_image
            else "这次没有附图，请对照坐标检查。",
            "依次看：指令提到的有没有漏画、画错；该看见的东西有没有被盖住；接触、包含、相接的地方有没有错位或裂缝；箭头的方向和落点；"
            "文字有没有压住线、图形或别的字，有没有超出框；引线有没有指准、有没有穿过别的字；有没有认不出是什么又没标名字的东西；布局是否偏在一边、留白是否匀称。",
            *_links_block(links or []),
            *(["程序量出来的问题：", *[f"- {line}" for line in found]] if found else []),
            "<svg_now>",
            svg,
            "</svg_now>",
        ]
    )


def apply_edits(svg: str, edits: object) -> str:
    """照 `edits` 逐条替换；抄错的、在原文里不止一处的跳过，不猜。"""
    for e in edits if isinstance(edits, list) else []:
        old, new = (e.get("old"), e.get("new")) if isinstance(e, dict) else (None, None)
        if isinstance(old, str) and isinstance(new, str) and old and svg.count(old) == 1:
            svg = svg.replace(old, new)
    return svg


# ------------------------------------------------------------------ 收干净
_DROP = "filter|mask|pattern|image|foreignObject|script|style|animate|animateTransform|animateMotion|set|metadata"
_DROP_OPEN = re.compile(rf"<({_DROP})\b")
_DROP_CLOSE = {name: re.compile(rf"</{name}\s*>") for name in _DROP.split("|")}
_DROP_ATTR = re.compile(r"""\s(?:filter|mask|clip-path|class|on\w+)\s*=\s*(?:"[^"]*"|'[^']*')""")
_ROOT = re.compile(r"<svg\b([^>]*)>", re.S)
# 引号里的值写成「不含本引号」而不是 `.*?`：后者遇到没闭合的写法会平方级回溯
_VALUE = r"""(?:"([^"]*)"|'([^']*)')"""
_ID = re.compile(rf"(\sid\s*=\s*){_VALUE}")
_REF = re.compile(r"""(url\(\s*["']?#)([^)"']+)|(\s(?:xlink:)?href\s*=\s*["']#)([^"']+)""")
_AMP = re.compile(r"&(?!(?:amp|lt|gt|quot|apos|#\d+|#x[0-9A-Fa-f]+);)")
_ENTITY = re.compile(r"&([A-Za-z][A-Za-z0-9]*);")


def _attr(attrs: str, name: str) -> str | None:
    m = re.search(rf"(?<![\w-]){name}\s*=\s*{_VALUE}", attrs)
    return m.group(m.lastindex) if m else None


def _drop_comments(text: str) -> str:
    """去掉 `<!-- … -->`。逐段往后找：正则在一串没闭合的 `<!--` 上是平方级。"""
    out, i = [], 0
    while (a := text.find("<!--", i)) >= 0 and (b := text.find("-->", a + 4)) >= 0:
        out.append(text[i:a])
        i = b + 3
    out.append(text[i:])
    return "".join(out)


def _drop_elements(text: str) -> str:
    """去掉 `_DROP` 里的元素（自闭合的，或到它的第一个结束标签为止）；没闭合的留着。一遍扫完。"""
    out, i, gt = [], 0, -1
    unclosed: set[str] = set()  # 找过一次没有结束标签的，后面的同名标签也不会有
    for m in _DROP_OPEN.finditer(text):
        if m.start() < i:
            continue
        if gt < m.end():
            gt = text.find(">", m.end())
            if gt < 0:
                break
        name = m.group(1)
        if text[gt - 1] == "/":
            end = gt + 1
        elif name in unclosed:
            continue
        elif close := _DROP_CLOSE[name].search(text, gt + 1):
            end = close.end()
        else:
            unclosed.add(name)
            continue
        out.append(text[i : m.start()])
        i = end
    out.append(text[i:])
    return "".join(out)


def _entities(text: str) -> str:
    """HTML 才有的实体（`&nbsp;`、`&alpha;`）换成字，落单的 `&` 转义。"""

    def one(m: re.Match) -> str:
        if m.group(1) in ("amp", "lt", "gt", "quot", "apos"):
            return m.group(0)
        got = html.unescape(m.group(0))
        return m.group(0) if got == m.group(0) else got

    return _AMP.sub("&amp;", _ENTITY.sub(one, text))


def _safe_ids(text: str) -> tuple[str, dict[str, str]]:
    """每个 id 换成 `n1`、`n2`…（名字里有空格、重名都不要紧），引用跟着换。→ `(文本, 新 id → 原来的名字)`。"""
    names: dict[str, str] = {}
    first: dict[str, str] = {}

    def define(m: re.Match) -> str:
        new = f"n{len(names) + 1}"
        old = m.group(m.lastindex)
        names[new] = html.unescape(old).strip()
        first.setdefault(old, new)
        quote = m.group(0)[len(m.group(1))]  # 原来用哪种引号照旧
        return f"{m.group(1)}{quote}{new}{quote}"

    text = _ID.sub(define, text)

    def point(m: re.Match) -> str:
        head, old = (m.group(1), m.group(2)) if m.group(1) else (m.group(3), m.group(4))
        # 一个不存在的 #n1 不能碰巧指向整理后刚叫 n1 的第一个对象。
        return head + first.get(old.strip(), "unknown_ref")

    return _REF.sub(point, text), names


def _prepare_detail(svg: str) -> tuple[str, dict[str, str]]:
    # 补完组前按同一规则映射原名，但不宽容地删标签。危险写法和损坏片段应被整份拒绝。
    return _safe_ids(_entities(svg))


def detail_request(svg: str) -> drawdetail.Request | None:
    return drawdetail.read(svg, _prepare_detail)


def fill_details(request: drawdetail.Request, answer: object) -> dict:
    svg, counts = drawdetail.complete(request, answer, _prepare_detail)
    return {"svg": svg, "instances": counts}


def kept_details(svg: str, expected: dict[str, int] | None) -> bool:
    if not expected:
        return True
    try:
        placed = drawdetail.placements(svg, set(expected), _prepare_detail)
        return all(placed.get(key, 0) >= count for key, count in expected.items())
    except ValueError:
        return False


def tidy(svg: object, page: dict | None) -> tuple[str, dict[str, str]]:
    """模型写的 SVG → 导入器收得下的一段：去掉用不上的写法，尺寸写成毫米。→ `(文本, id → 名字)`。"""
    if not isinstance(svg, str):
        raise SvgDrawError("`svg` 要写成一段文本")
    a, b = svg.find("<svg"), svg.rfind("</svg>")
    if a < 0 or b < a:
        raise SvgDrawError("没有完整的 <svg>…</svg>")
    text = _DROP_ATTR.sub("", _drop_elements(_drop_comments(svg[a : b + 6])))
    text, names = _safe_ids(_entities(text))
    root = _ROOT.match(text)
    if root is None:
        raise SvgDrawError("<svg> 标签写得不完整")
    attrs = root.group(1)
    box = [float(v) for v in re.findall(r"-?\d+(?:\.\d+)?", _attr(attrs, "viewBox") or "")]
    pw, ph = _page(page)
    if len(box) != 4 or box[2] <= 0 or box[3] <= 0:
        box = [0.0, 0.0, pw, ph]
    # 一个单位 = 1 mm；写成别的单位（画面比页面大）就等比缩进页面
    k = min(1.0, pw / box[2], ph / box[3])
    if k == 1.0:  # 只写了页面里的一块：补成整页，位置不变
        box = [0.0, 0.0, max(pw, box[0] + box[2]), max(ph, box[1] + box[3])]
    for name in ("viewBox", "width", "height", "preserveAspectRatio", "xmlns", "x", "y"):
        attrs = re.sub(rf"(?<![\w:-]){name}\s*=\s*{_VALUE}", "", attrs)
    head = (
        f"<svg xmlns='http://www.w3.org/2000/svg' viewBox='{' '.join(f'{v:g}' for v in box)}' "
        f"width='{box[2] * k:g}mm' height='{box[3] * k:g}mm' {attrs.strip().rstrip('/')}>"
    )
    cleaned = head + text[root.end() :]
    try:
        missing = drawdetail.unfinished(cleaned, names)
    except ValueError as exc:
        raise SvgDrawError("含 data-detail 的 SVG 不完整，请核对标签和本地引用") from exc
    if missing:
        keys = "、".join(k[:60] for k in missing[: drawdetail.MAX_PARTS])
        raise SvgDrawError(
            f"还有未完成的组（{keys}）。请在原位补完这些组、去掉 data-detail 后再提交，"
            "用 edits 只替换这几个空组即可。"
        )
    return cleaned, names


# ------------------------------------------------------------------ 换成画布对象
def _plain(o: dict) -> str:
    text = str(o.get("text") or "")
    if o.get("textFormat") == "latex":
        return re.sub(r"\\[a-z]+\{([^{}]*)\}", r"\1", text).replace("\\", "")
    return text


def _width_mm(o: dict) -> float:
    """文字真正有多宽：与画布、导出同一套字体度量；上下标按缩小后的字号。"""
    from ..rendercore import facade

    size, fam = float(o["sizePt"]), o.get("fontFamily") or "serif"
    total = 0.0
    for run in richtext.parse_runs(
        str(o["text"]), o.get("textFormat")
    ):  # 逐段量：一行里可以有粗有细
        em, _ = richtext.run_metrics(run.script, size)
        bold, italic = bool(o.get("bold") or run.bold), bool(o.get("italic") or run.italic)
        total += float(facade.text_width(run.text, em, bold, italic, fam)) if run.text else 0.0
    return total * PT


def _fit_text(o: dict) -> dict:
    """导入器按估的字宽定框；换成量出来的宽度，不让它折行。对齐的那一边不动。"""
    out = dict(o)
    out["sizePt"] = min(max(float(o["sizePt"]), MIN_TEXT_PT), MAX_TEXT_PT)
    w = _width_mm(out) + 0.6  # 两套排字的细小差别
    shift = {"left": 0.0, "center": 0.5, "right": 1.0}[o["align"]]
    if not o.get("rotationDeg"):
        out["x"] = o["x"] + (o["w"] - w) * shift
    else:  # 绕中心转：沿文字的方向挪
        import math

        d = (o["w"] - w) * (shift - 0.5)
        t = math.radians(float(o["rotationDeg"]))
        cx = o["x"] + o["w"] / 2 + d * math.cos(t)
        out["x"], out["y"] = cx - w / 2, o["y"] + d * math.sin(t)
    out["w"] = w
    return out


def _is_backdrop(o: dict, page: dict | None) -> bool:
    """铺满整页的白底：页面本来就是白的，留着只会挡住点选。"""
    pw, ph = _page(page)
    return (
        o.get("type") == "shape"
        and o.get("shape") == "rect"
        and str(o.get("fill") or "").lower() in ("#fff", "#ffffff")
        and (o.get("stroke") is False)
        and o["w"] >= pw * 0.97
        and o["h"] >= ph * 0.97
    )


def _shown_name(raw: str) -> str:
    return re.sub(r"[_\s]+", " ", raw).strip()[:60]


def _chains(objs: list[dict], names: dict[str, str]) -> None:
    """组 id 链 → 组名链（同名的编号区分）；没有名字的那层不单独成组。"""
    given: dict[str, str] = {}
    used: set[str] = set()
    for o in objs:
        path = list(o.pop("groupPath", None) or ([o["groupId"]] if o.get("groupId") else []))
        o.pop("groupId", None)
        chain = []
        for gid in path:
            if gid not in given:
                base = _shown_name(names.get(gid, ""))
                name, n = base, 2
                while name and name in used:
                    name, n = f"{base} {n}", n + 1
                used.add(name)
                given[gid] = name
            if given[gid]:
                chain.append(given[gid])
        if chain:
            o["groupPath"] = (
                [*chain[: MAX_DEPTH - 1], chain[-1]] if len(chain) > MAX_DEPTH else chain
            )


def _within(o: dict) -> dict:
    """数值收进画布对象的允许范围（极细的线、很多段的虚线），不为它退回整张图。"""
    out = dict(o)
    if out.get("stroke") is False:
        out["strokePt"] = 1
    if "strokePt" in out:
        out["strokePt"] = min(max(float(out["strokePt"]), MIN_STROKE_PT), MAX_STROKE_PT)
    if len(out.get("dashPattern") or ()) > MAX_DASH:
        out["dashPattern"] = out["dashPattern"][:MAX_DASH]
    return out


def to_objects(svg: object, page: dict | None) -> list[dict]:
    """→ 画布对象（`agentobjects.validate_new_objects` 的形状：局部 id、组名链）。用不了抛 `SvgDrawError`。"""
    return _landed(*tidy(svg, page), page)


def _landed(text: str, ids: dict[str, str], page: dict | None) -> list[dict]:
    try:
        got = svgimport.import_svg(text, names=True)
    except svgimport.SvgImportError as exc:
        raise SvgDrawError(_why(text, exc.code)) from None
    objs = [o for o in got["objects"] if not o.get("clipMask")]
    if not objs:
        raise SvgDrawError("里面没有画出东西" + "".join(f"（{c}）" for c in got["unsupported"]))
    out = []
    for o in objs:
        o = _fit_text(o) if o["type"] == "text" else _within(mechcheck.as_native(o))
        if not _is_backdrop(o, page):
            out.append(o)
    out = drawclean.tidy_paths(out, agentobjects.table()["budgets"]["max_objects"])
    _chains(out, {g: ids.get(n, "") for g, n in (got.get("group_names") or {}).items()})
    for o in out:
        if o["type"] == "text":
            o["name"] = _plain(o)[:60] or "文字"
    return out


def _arrows(objs: list[dict]) -> tuple[list[tuple], list[tuple], bool]:
    """单向箭头的 `(尾, 尖)`；所有线的端点；最后一项：确实只有光秃秃的线。

    自己画的头没认出来时不敢说没有：这一组里只要还有闭合的、填色的、很短的东西（空心三角、两笔的 V），就当量不准。"""
    out, tips, bare = [], [], bool(objs)
    for o in objs:
        if o.get("type") == "text":
            continue
        heads = [(o.get(f"head{w}") or "none") != "none" for w in ("Start", "End")]
        ends = drawclean.line_ends(o)  # 闭合的、填色的、几段拼的没有端点
        bare = bare and not any(heads) and bool(ends) and math.dist(*ends) > HEAD_MM
        if ends:
            tips += ends
            if heads[0] != heads[1]:
                out.append(ends if heads[1] else ends[::-1])
    return out, tips, bare


def _land_part(page: dict | None):
    def land(part: str) -> list[dict]:
        try:
            return _landed(part, {}, page)
        except SvgDrawError:
            return []

    return land


def links(svg: object, page: dict | None) -> list[dict]:
    """模型写在图里的「谁作用于谁」，逐条对照图上的箭头（`drawlinks.check`）。读不进来的图 = 空。"""
    try:
        return drawlinks.check(*tidy(svg, page), _land_part(page), _arrows)
    except SvgDrawError:
        return []


def shown_links(svg: object, page: dict | None) -> list[dict]:
    """同一份清单，给界面逐条核对用（`drawlinks.shown`）；没有清单 = 空。"""
    got = links(svg, page)
    return drawlinks.shown(*tidy(svg, page), _land_part(page), got) if got else []


def _why(text: str, code: str) -> str:
    """解析不了时给模型的一句：XML 写错的指出在哪。"""
    from xml.parsers import expat

    try:
        expat.ParserCreate().Parse(text, True)
    except expat.ExpatError as exc:
        # 没写完的，出错的位置在最后一行之后
        line = (text.splitlines() or [""])[min(max(exc.lineno, 1), len(text.splitlines()) or 1) - 1]
        near = line[max(0, exc.offset - 60) : exc.offset + 20]
        return f"XML 写法不对（{expat.errors.messages.get(exc.code, exc.code)}），在「{near}」附近"
    return f"读不进来（{code}）"


# ------------------------------------------------------------------ 量得准的毛病
def _ink(o: dict) -> tuple[float, float, float, float]:
    """文字的字面大致占的框（去掉行距）。"""
    size = float(o["sizePt"]) * PT
    top = o["y"] + (svgimport.BASELINE_EM - 0.72) * size
    return o["x"] + 0.3, top, o["x"] + o["w"] - 0.3, top + 0.74 * size


def _segments(o: dict) -> list[tuple[float, float, float, float]]:
    """看得见的线：直线、曲线与折线、图形的描边。淡得像底纹的不算。"""
    if o.get("type") == "arrow":
        ends = [
            (o["x"] + o[k]["rx"] * o["w"], o["y"] + o[k]["ry"] * o["h"]) for k in ("start", "end")
        ]
        return [(*ends[0], *ends[1])]
    faint = min(
        float(o.get(k) if o.get(k) is not None else 1) for k in ("opacity", "strokeOpacity")
    )
    if o.get("type") not in ("path", "shape") or o.get("stroke") is False or faint < FAINT:
        return []
    path = o if o["type"] == "path" else vectorgeom.to_path_object(o)
    out = []
    for s in vectorgeom.path_to_mm(path) if path else ():
        line = scenecurves.flatten(s)
        if s["closed"] and line:
            line = [*line, line[0]]
        out += [(*a, *b) for a, b in zip(line, line[1:])]
    return out


def _seen_from(o: dict, segs: list[tuple]) -> list[tuple]:
    """转过角度的文字：把线转到文字自己的方向上再比。"""
    deg = float(o.get("rotationDeg") or 0)
    if not deg:
        return segs
    mid = (o["x"] + o["w"] / 2, o["y"] + o["h"] / 2)
    return [
        (*vectorgeom.rotate_about(s[:2], mid, -deg), *vectorgeom.rotate_about(s[2:], mid, -deg))
        for s in segs
    ]


def _middle(box: tuple, line: dict) -> tuple:
    """字写在一个小圆、小框里：它的边擦过字框的四角不算，压到字的中线才算。"""
    x, y = (box[0] + box[2]) / 2, (box[1] + box[3]) / 2
    inside = (
        line.get("type") in ("shape", "path")
        and (line["type"] == "shape" or all(s.get("closed") for s in line["subpaths"]))
        and line["x"] < x < line["x"] + line["w"]
        and line["y"] < y < line["y"] + line["h"]
    )
    return (box[0], y, box[2], y) if inside else box


def _grown(box: tuple, line: dict) -> tuple:
    """线有粗细：框往外放半个线宽，等于让线带着粗细去碰。"""
    r = float(line.get("strokePt") or 0) * PT / 2
    return box[0] - r, box[1] - r, box[2] + r, box[3] + r


def _near(o: dict, text: dict) -> bool:
    """外框挨得着才细算（转过的文字按对角线放宽）。"""
    pad = max(text["w"], text["h"]) / 2 if text.get("rotationDeg") else 0.0
    return (
        o["x"] <= text["x"] + text["w"] + pad
        and text["x"] - pad <= o["x"] + o["w"]
        and o["y"] <= text["y"] + text["h"] + pad
        and text["y"] - pad <= o["y"] + o["h"]
    )


def _crosses(seg: tuple, box: tuple) -> bool:
    """线段有没有从框里穿过（Liang–Barsky）。"""
    x0, y0, x1, y1 = seg
    lo, hi = 0.0, 1.0
    for p, q in (
        (x0 - x1, x0 - box[0]),
        (x1 - x0, box[2] - x0),
        (y0 - y1, y0 - box[1]),
        (y1 - y0, box[3] - y0),
    ):
        if p == 0:
            if q < 0:
                return False
        elif p < 0:
            lo = max(lo, q / p)
        else:
            hi = min(hi, q / p)
    return hi - lo > 0 and lo < hi


def _shielded(between: list[dict], box: tuple) -> bool:
    """线与字之间垫着不透明的图形（字写在圆片、色块上，线从下面过）：不算穿字。"""
    x, y = (box[0] + box[2]) / 2, (box[1] + box[3]) / 2
    return any(
        o.get("type") in ("shape", "path")
        and o.get("fill")
        and o.get("fillOpacity") in (None, 1)
        and o["x"] <= x <= o["x"] + o["w"]
        and o["y"] <= y <= o["y"] + o["h"]
        for o in between
    )


def findings(objs: list[dict], page: dict | None, most: int = 12) -> list[str]:
    """画布对象里确定的毛病：字超出页面、字压字、线（直的弯的、图形的描边）穿过字、字太小。看不准的不说。"""
    pw, ph = _page(page)
    texts = [o for o in objs if o.get("type") == "text"]
    out = []
    boxes = [(_plain(o), _ink(o), o) for o in texts]
    lines = [(k, o, s) for k, o in enumerate(objs) if (s := _segments(o))]
    order = {id(o): k for k, o in enumerate(objs)}
    for n, (said, b, o) in enumerate(boxes):
        turned = bool(o.get("rotationDeg"))
        if not turned and (b[0] < 0 or b[1] < 0 or b[2] > pw or b[3] > ph):
            out.append(f"「{said}」超出页面")
        if float(o["sizePt"]) < 5.5:
            out.append(f"「{said}」只有 {o['sizePt'] * PT:.1f} mm，印出来看不清")
        for other, c, q in boxes[n + 1 :]:
            if turned or q.get("rotationDeg"):
                continue
            if min(b[2], c[2]) - max(b[0], c[0]) > 0.2 and min(b[3], c[3]) - max(b[1], c[1]) > 0.2:
                out.append(f"「{said}」与「{other}」重叠")
        core = (b[0], b[1] + 0.2, b[2], b[3] - 0.2)
        if any(
            _near(line, o)
            and any(_crosses(s, _grown(_middle(core, line), line)) for s in _seen_from(o, segs))
            and not _shielded(objs[k + 1 : order[id(o)]], core)
            for k, line, segs in lines
        ):
            out.append(f"有线从「{said}」上穿过")
    return out[:most]
