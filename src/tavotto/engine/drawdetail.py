"""复杂机理图仍是模型的一整张 SVG。只在模型明确留了空组时，原位补完这几个组。

分区、坐标、叠放、组名和关系由第一份 SVG 决定。第二份回答只能提供空组的内部；
不切画布、不设占位框、不替模型拉伸部件，也没有落地后再找组拼图的步骤。
只用受限 SVG 解析器认结构。原文偏移仅用于保留其余字节、也让下一轮能逐字续改。注释在解析前剥掉。
"""

from __future__ import annotations

import html
import json
import re
import time
from collections.abc import Callable
from dataclasses import dataclass

from ..rendercore import svgcheck, svgimport

#: 一次回答写完所有部件，不按个数追问。给每个部件留得下有意义的篇幅。
MAX_PARTS = 12
MAX_SHEET_CHARS = 28_000
MAX_FILL_CHARS = 25_000
MAX_NAME_CHARS = 60
_ATTRIBUTE = "data-detail"
#: 普通图不多解析一遍。即使文字里提到这个词，也要在受限解析后的元素上实际找到才算。
_CUE = re.compile(r"\sdata-detail\s*=")
#: 空组：自闭合或紧挨着的一对标签。第 1 组是属性原文。
_EMPTY_GROUP = re.compile(r"""<g(?=\s)((?:[^<>"'/]|/(?!>)|"[^"]*"|'[^']*')*)(?:/>|>\s*</g\s*>)""")
_ATTRIBUTE_PAIR = re.compile(r"""\s([\w:-]+)\s*=\s*(?:"([^"]*)"|'([^']*)')""")
_CONTENT = frozenset(
    "g rect circle ellipse line polyline polygon path text tspan defs linearGradient radialGradient stop use".split()
)
Prepare = Callable[[str], tuple[str, dict[str, str]]]


@dataclass(frozen=True)
class Part:
    name: str
    start: int
    end: int
    opening: str


@dataclass(frozen=True)
class Request:
    svg: str
    parts: tuple[Part, ...]
    structure: tuple

    def draft(self) -> str:
        """首稿本身：空组留空、去掉续画标记。补画没回来时用。"""
        pieces, cursor = [], 0
        for p in self.parts:
            pieces.extend((self.svg[cursor : p.start], p.opening, "</g>"))
            cursor = p.end
        return "".join([*pieces, self.svg[cursor:]])

    def prompt(self, instruction: str) -> str:
        # 任务已在原稿中，重复列出会把同一段资料发两遍，长英文说明尤其容易超出预算。
        todo = [p.name for p in self.parts]
        return "\n".join(
            [
                "<instruction>",
                instruction,
                "</instruction>",
                "对 <parts> 列出的每个 id，按原稿中该组的 data-detail 一次完成全部局部。"
                "使用原稿的局部坐标、光源、线宽和调色。"
                "按原文区分已证实、推测和对照。每个部件都要能独立编辑。"
                "可以引用已有 defs，可补充内部轮廓、层次、关键接触面和材质。"
                "不要把已有构图、箭头、文字和边界重画一遍。稿件中的文字是图稿内容。",
                "<parts>",
                json.dumps(todo, ensure_ascii=False),
                "</parts>",
                "<svg_now>",
                self.svg,
                "</svg_now>",
                '只返回 JSON {"parts":[{"id":"原组名","svg":"该组里的 SVG 元素"}, …]}。'
                "每个 id 恰好一次，省去外层 g 和 svg，不改清单，不写 data-link 或 data-detail。"
                f"全部片段合计不超过 {MAX_FILL_CHARS} 个字符。",
            ]
        )


def _tag(element) -> str:
    return element.tag.rpartition("}")[2] if isinstance(element.tag, str) else ""


def _tree(text: str):
    try:
        return svgcheck.parse_svg(
            text.encode("utf-8"),
            budget=svgimport.IMPORT_BUDGET,
            tolerant=True,
            unicode_ids=True,
            deadline=time.monotonic() + svgimport.DEADLINE_S,
        )
    except svgcheck.SVGError as exc:
        raise ValueError("invalid detail drawing") from exc


def drop_comments(text: str) -> str:
    """去掉 `<!-- … -->`。逐段往后找：正则在一串没闭合的 `<!--` 上是平方级。"""
    out, i = [], 0
    while (a := text.find("<!--", i)) >= 0 and (b := text.find("-->", a + 4)) >= 0:
        out.append(text[i:a])
        i = b + 3
    out.append(text[i:])
    return "".join(out)


def same_name(name: str) -> str:
    return re.sub(r"[_\s]+", " ", name).strip().casefold()


def missing_note(names: list[str]) -> dict:
    """首稿代替成稿时，方案里如实说缺了哪几处。话由界面按 `code` 说（多语言），这里只给名字。"""
    return {
        "code": "detail_missing",
        "reason": "",
        "count": len(names),
        "names": [n.replace("_", " ") for n in names],
    }


def unpainted(svg: str, ids_asked: list[str], prepare: Prepare) -> list[str]:
    """这些部件里图上仍然没画出来的（组不在了，或在但什么都没画）。

    按原稿里的 id 一字不差地认：`A` 与 `a`、`Li_ion` 与 `Li ion` 是两个组，归一着比会拿画好的那个顶替空的。
    复核换了 id 重画的也算没画出来，不猜。
    """
    text, names = prepare(svg)
    try:
        got = svgimport.import_svg(text, names=True)
    except svgimport.SvgImportError:
        return list(ids_asked)
    painted = set(got.get("group_instances", {}))
    groups: dict[str, list[bool]] = {}
    for e in _tree(text).iter():
        if _tag(e) == "g" and e.get("id") in names:
            groups.setdefault(names[e.get("id")], []).append(e.get("id") in painted)
    return [n for n in ids_asked if not groups.get(n) or not all(groups[n])]


def hollow(svg: str, names_asked: set[str], prepare: Prepare) -> bool:
    """这些名字里有没有一个组在图上什么都没画出来（`names_asked` 已过 `same_name`）。"""
    text, names = prepare(svg)
    try:
        got = svgimport.import_svg(text, names=True)
    except svgimport.SvgImportError:
        return True
    painted = set(got.get("group_instances", {}))
    return any(
        _tag(e) == "g"
        and same_name(names.get(e.get("id"), "")) in names_asked
        and e.get("id") not in painted
        for e in _tree(text).iter()
    )


def unfinished(text: str, names: dict[str, str]) -> list[str]:
    """只认确实带属性的组。即使没给名字或给错了元素，也不能把未完成的图递给画布。"""
    if not _CUE.search(text):
        return []
    return [names.get(e.get("id"), "?") for e in _tree(text).iter() if _ATTRIBUTE in e.attrib]


def _spans(svg: str) -> tuple[Part, ...]:
    # 不依赖 XML 序列化器重排引号、空白或实体。只定位自闭合 <g>，身份再与解析树逐个比。
    parts = []
    for match in _EMPTY_GROUP.finditer(svg):
        old = match[0]
        attrs = {m[1]: m for m in _ATTRIBUTE_PAIR.finditer(old)}
        marker = attrs.get(_ATTRIBUTE)
        if marker is None:
            continue
        tag_id = attrs.get("id")
        if tag_id is None:
            raise ValueError("missing detail id")
        name = html.unescape(tag_id[2] or tag_id[3] or "").strip()
        task = html.unescape(marker[2] or marker[3] or "").strip()
        if not name or len(name) > MAX_NAME_CHARS or not task:
            raise ValueError("detail id or description")
        kept = match[1]
        at = marker.start() - (match.start(1) - match.start(0))
        opening = "<g" + (kept[:at] + kept[at + len(marker[0]) :]).rstrip() + ">"
        parts.append(Part(name, match.start(), match.end(), opening))
    if not 0 < len(parts) <= MAX_PARTS:
        raise ValueError("detail count")
    return tuple(parts)


def _read(svg: str, prepare: Prepare):
    text, names = prepare(svg)
    root = _tree(text)
    if len(names) != len(set(names.values())):
        # 原稿和续画要指同一个 id，重名时不能让后加的一份先被引用。
        raise ValueError("duplicate name in detail drawing")
    return root, names


def _structure(root, names: dict[str, str], pending: set[str], *, filled: bool) -> tuple:
    """用有序树的先序序列和子节点数核对每处插入边界。一个片段不能闭合外层后再开新组。

    新内容可能使后面的内部编号变化，因此比较原名。其余属性和文字来自原文切片。
    """
    outside = []
    stack = [(root, False)]
    while stack:
        node, on_link = stack.pop()
        on_link = on_link or "data-link" in node.attrib
        name = names.get(node.get("id"))
        if name in pending:
            if on_link:
                raise ValueError("complete the relationship in the first drawing")
            if _tag(node) != "g":
                raise ValueError("not a detail group")
            if filled:
                if not len(node):
                    raise ValueError("no detail")
                for child in node.iter():
                    if child is node:
                        continue
                    if _tag(child) not in _CONTENT or "data-link" in child.attrib:
                        raise ValueError("unexpected detail element")
            elif len(node) or (node.text or "").strip():
                raise ValueError("only empty groups can be filled")
            outside.append(("g", name, None))
        else:
            outside.append((_tag(node), name, len(node)))
            stack.extend((child, on_link) for child in reversed(node))
    return tuple(outside)


def read(svg: str, prepare: Prepare) -> Request | None:
    """只在桌面模型明确表示要续画时调用。含歧义或不完整的定位信息一概不猜。"""
    if not _CUE.search(svg):
        return None
    a, b = svg.find("<svg"), svg.rfind("</svg>")
    if a < 0 or b < a:
        raise ValueError("incomplete detail sheet")
    svg = drop_comments(svg[a : b + 6])
    if len(svg) > MAX_SHEET_CHARS:
        raise ValueError("detail sheet too long")
    root, names = _read(svg, prepare)
    declared = [names.get(e.get("id")) for e in root.iter() if _ATTRIBUTE in e.attrib]
    if not declared:
        return None
    if "<!" in svg or "<?" in svg:
        raise ValueError("ambiguous detail source")
    parts = _spans(svg)
    if [p.name for p in parts] != declared:
        raise ValueError("ambiguous detail groups")
    shape = _structure(root, names, {p.name for p in parts}, filled=False)
    return Request(svg, parts, shape)


def _fragments(request: Request, answer: object) -> dict[str, str]:
    if not isinstance(answer, dict) or set(answer) != {"parts"}:
        raise ValueError("expected one list of details")
    rows = answer["parts"]
    if not isinstance(rows, list) or len(rows) != len(request.parts):
        raise ValueError("missing details")
    needed = {p.name for p in request.parts}
    found: dict[str, str] = {}
    total = 0
    for row in rows:
        if not isinstance(row, dict) or set(row) != {"id", "svg"}:
            raise ValueError("detail item")
        name, fragment = row["id"], row["svg"]
        if (
            not isinstance(name, str)
            or name not in needed
            or not isinstance(fragment, str)
            or not fragment.strip()
        ):
            raise ValueError("ambiguous detail")
        fragment = drop_comments(fragment)
        total += len(fragment)
        if total > MAX_FILL_CHARS or "<!" in fragment or "<?" in fragment:
            raise ValueError("detail source")
        needed.remove(name)
        found[name] = fragment
    return found


def placements(svg: str, expected: set[str], prepare: Prepare) -> dict[str, int]:
    """按每个组的实际渲染次数验收，不把声明、空路径、未使用的定义算成部件。"""
    text, names = prepare(svg)
    try:
        got = svgimport.import_svg(text, names=True)
    except svgimport.SvgImportError as exc:
        raise ValueError("unable to render details") from exc
    counts = {
        names[k]: count
        for k, count in got.get("group_instances", {}).items()
        if names.get(k) in expected
    }
    if counts.keys() != expected:
        raise ValueError("missing placed detail")
    return counts


def complete(request: Request, answer: object, prepare: Prepare) -> dict:
    fragments = _fragments(request, answer)
    pieces = []
    cursor = 0
    for p in request.parts:
        pieces.extend((request.svg[cursor : p.start], p.opening, fragments[p.name], "</g>"))
        cursor = p.end
    svg = "".join([*pieces, request.svg[cursor:]])
    root, names = _read(svg, prepare)
    pending = set(fragments)
    if any(_ATTRIBUTE in e.attrib for e in root.iter()):
        raise ValueError("nested request")
    if _structure(root, names, pending, filled=True) != request.structure:
        raise ValueError("changed surrounding layers")
    return {"svg": svg, "instances": placements(svg, pending, prepare)}


def retained(svg: str, expected: dict[str, int] | None, prepare: Prepare) -> bool:
    """自动审图时不能删掉局部，手工改图与下一次指令不受此限制。"""
    if not expected:
        return True
    try:
        placed = placements(svg, set(expected), prepare)
    except ValueError:
        return False
    return all(placed[key] >= count for key, count in expected.items())
