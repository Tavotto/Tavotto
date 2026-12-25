"""Bounded, static SVG import boundary shared by the writer and artifact inspector.

Only UTF-8 XML, static SVG and inert Matplotlib RDF metadata are accepted. This is
validation, not a lossy sanitizer: rejected input never becomes a partial figure.
Two normalization helpers exist. `strip_matplotlib_doctype` removes the exact inert
Matplotlib DTD declaration; worker callers use it before hashing, and static image import
may also use it before validating the complete remaining bytes. `repair_worker_ids`
renames ids the safe grammar rejects (non-ASCII / spaces from a user `set_gid`, duplicates);
only the trusted worker boundary calls it, and its output must still pass `parse_svg`.
"""

from __future__ import annotations

import base64
import binascii
import math
import re
import struct
import time
import unicodedata
from dataclasses import dataclass
from os import fstat
from pathlib import Path
from xml.etree import ElementTree as ET

SVG_NS = "http://www.w3.org/2000/svg"
XLINK_NS = "http://www.w3.org/1999/xlink"
_XML_NS = "http://www.w3.org/XML/1998/namespace"
_METADATA_NS = {
    "http://www.w3.org/1999/02/22-rdf-syntax-ns#",
    "http://purl.org/dc/elements/1.1/",
    "http://creativecommons.org/ns#",
}
_STATIC_ELEMENTS = {
    "svg",
    "g",
    "defs",
    "symbol",
    "use",
    "path",
    "rect",
    "circle",
    "ellipse",
    "line",
    "polyline",
    "polygon",
    "clipPath",
    "mask",
    "pattern",
    "marker",
    "linearGradient",
    "radialGradient",
    "stop",
    "image",
    "text",
    "tspan",
    "textPath",
    "title",
    "desc",
    "metadata",
    "style",
}
_CSS_PROPERTIES = {
    "fill",
    "fill-opacity",
    "fill-rule",
    "stroke",
    "stroke-opacity",
    "stroke-width",
    "stroke-linecap",
    "stroke-linejoin",
    "stroke-miterlimit",
    "stroke-dasharray",
    "stroke-dashoffset",
    "opacity",
    "overflow",
    "clip-path",
    "clip-rule",
    "mask",
    "marker-start",
    "marker-mid",
    "marker-end",
    "color",
    "color-interpolation",
    "color-rendering",
    "shape-rendering",
    "image-rendering",
    "text-rendering",
    "vector-effect",
    "paint-order",
    "display",
    "visibility",
    "font",
    "font-family",
    "font-size",
    "font-style",
    "font-weight",
    "font-variant",
    "font-stretch",
    "font-size-adjust",
    "text-anchor",
    "dominant-baseline",
    "alignment-baseline",
    "baseline-shift",
    "letter-spacing",
    "word-spacing",
    "text-decoration",
    "white-space",
    "stop-color",
    "stop-opacity",
}
_ID = re.compile(r"[A-Za-z_][A-Za-z0-9_.:-]*\Z")


def name_start(ch: str) -> bool:
    """XML 名字的起始字符（按 Unicode 类别；不含 `:`）。"""
    return ch == "_" or unicodedata.category(ch) in ("Lu", "Ll", "Lt", "Lm", "Lo", "Nl")


def name_char(ch: str) -> bool:
    """XML 名字里除起始位以外还能出现的字符（不含 `:`）。"""
    return name_start(ch) or ch in ".-" or unicodedata.category(ch) in ("Mn", "Mc", "Nd")


def _id_ok(value: str, unicode_ids: bool) -> bool:
    if _ID.fullmatch(value):
        return True
    return bool(
        unicode_ids and value and name_start(value[0]) and all(name_char(c) for c in value[1:])
    )


_URL = re.compile(r"url\(\s*(['\"]?)(#[A-Za-z_][A-Za-z0-9_.:-]*)\1\s*\)", re.I)
_SELECTOR = re.compile(r"[A-Za-z0-9_.*#\s,>\-]+\Z")
_RULE = re.compile(r"([^{}]+)\{([^{}]*)\}")
_BRACE = re.compile(r"[{}]")


def _iter_rules(css: str):
    """线性扫描 `选择器{声明}`，产出 (start, end, selector, body)，与 `_RULE.finditer` 同一语义。

    不能直接 `_RULE.finditer` / `.sub`：`[^{}]+` 无锚点，遇到「一大段没有花括号的文字」会在每个起点重试，平方级回溯（ReDoS）。
    这里只按花括号切一遍：选择器 = 上一个花括号之后的、非空的无花括号一段，后面紧跟 `{`、无花括号的声明、`}`。"""
    prev_end = 0  # 上一个花括号之后
    sel_start = open_at = -1  # 当前候选规则的起点 / `{` 的位置（-1 = 没有）
    sel = ""
    for m in _BRACE.finditer(css):
        if m.group() == "{":
            if m.start() > prev_end:
                sel_start, open_at, sel = prev_end, m.start(), css[prev_end : m.start()]
            else:
                open_at = -1
        elif open_at >= 0:
            yield sel_start, m.end(), sel, css[open_at + 1 : m.start()]
            open_at = -1
        prev_end = m.end()


_DECLARATION = re.compile(r"\s*([a-z][a-z-]*)\s*:\s*(.*)\Z", re.S | re.I)
_MATPLOTLIB_DOCTYPE = (
    b'<!DOCTYPE svg PUBLIC "-//W3C//DTD SVG 1.1//EN"\n'
    b'  "http://www.w3.org/Graphics/SVG/1.1/DTD/svg11.dtd">'
)
_MATPLOTLIB_DOCTYPE_ANY_EOL = re.compile(re.escape(_MATPLOTLIB_DOCTYPE).replace(b"\\\n", rb"\r?\n"))


@dataclass(frozen=True)
class SVGBudget:
    max_bytes: int = 32 * 1024 * 1024
    max_depth: int = 128
    max_elements: int = 200_000
    max_attributes: int = 64
    max_attribute_chars: int = 24 * 1024 * 1024
    max_text_chars: int = 4 * 1024 * 1024
    max_image_bytes: int = 16 * 1024 * 1024
    max_image_pixels: int = 100_000_000
    max_expanded_elements: int = 1_000_000
    #: `<style>` 里规则条数的上限（None = 不限，静态素材照旧；外部 SVG 导入会设，Codex 线程 4656678188）
    max_css_rules: int | None = None


class SVGError(ValueError):
    """Stable reason code, without reflecting document contents or paths."""

    def __init__(self, code: str):
        self.code = code
        super().__init__(code)


def read_svg_bytes(path: Path, budget: SVGBudget) -> bytes:
    """Size reads to the open file. A changing file must never yield a validated prefix."""
    with Path(path).open("rb") as stream:
        size = fstat(stream.fileno()).st_size
        if size > budget.max_bytes:
            raise SVGError("svg_resource_limit")
        data = stream.read(size + 1)
        if len(data) > size:
            # File grew after fstat. Complete the same bounded read as before,
            # retaining the overflow byte even when size was exactly the limit.
            data += stream.read(budget.max_bytes + 1 - len(data))
    if len(data) > budget.max_bytes:
        raise SVGError("svg_resource_limit")
    return data


def _declared_encoding(text: str) -> str | None:
    """XML 声明里的 encoding 值；没有声明或没写 encoding 回 None。

    先用字符串操作切出声明（到第一个 `?` 为止），再只在声明里找 encoding：
    整份文档不进任何带相邻重叠量词的正则（CodeQL py/polynomial-redos）。
    """
    head = text.lstrip()
    if head[:5].lower() != "<?xml" or (len(head) > 5 and (head[5].isalnum() or head[5] == "_")):
        return None
    end = head.find("?", 5)
    decl = head[5:] if end < 0 else head[5:end]
    found = re.search(r"\bencoding\s*=\s*(['\"])([^'\"]*)\1", decl, re.I)
    return found.group(2) if found else None


def _check_deadline(deadline: float) -> None:
    """墙钟过了 `deadline`（`time.monotonic()` 刻度，缺省 inf = 不限）就抛 `svg_timeout`。"""
    if time.monotonic() > deadline:
        raise SVGError("svg_timeout")


def strip_matplotlib_doctype(data: bytes) -> bytes:
    """Remove only Matplotlib's exact stock declaration, never a custom DTD/subset."""
    prolog = re.match(rb"\A(?:\xef\xbb\xbf)?\s*(?:<\?xml\b[^?]*\?>\s*)?", data)
    start = prolog.end()
    # 声明里的换行只认 LF 或 CRLF：Windows 上 matplotlib 以文本模式写文件，换行变成 CRLF（同一个声明）
    found = _MATPLOTLIB_DOCTYPE_ANY_EOL.match(data, start)
    if found:
        return data[:start] + data[found.end() :]
    return data


def repair_worker_ids(data: bytes, *, budget: SVGBudget | None = None) -> bytes:
    """Rename ids the safe grammar rejects in **trusted worker output**; anything else unchanged.

    Matplotlib writes a user `set_gid("面板 A")` verbatim as `id="面板 A"`; that is legal output
    but outside `_ID`. An invalid id gets a fresh name and its local references follow — only in
    structural positions: an exact `href="#…"`, `url(#…)` in attributes / declarations, and ID
    tokens of stylesheet selectors. Free text such as `stroke:#000000` is never touched (a gid
    `"000000"` must not turn black strokes into a dangling reference). A later duplicate gets a
    fresh name and references keep pointing at the first definition — the element every renderer
    resolves. A stylesheet selector naming a duplicated id matches *every* copy, which a rename
    cannot preserve, so such input is returned unchanged (and stays rejected).

    Returns `data` byte-for-byte when nothing needs renaming, the input does not parse, or the
    repair cannot keep the same meaning; the caller must run `parse_svg` on the result, so this
    never admits otherwise unsafe content. Arbitrary imported files never go through here.
    """
    budget = budget or SVGBudget()
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError:
        return data
    if len(data) > budget.max_bytes or re.search(r"<!\s*(?:DOCTYPE|ENTITY)\b", text, re.I):
        return data
    try:
        root = ET.fromstring(text, parser=ET.XMLParser(target=_BoundedBuilder(budget)))
    except (ET.ParseError, LookupError, SVGError):
        return data
    present = {v for n in root.iter() if (v := n.get("id")) is not None}
    claimed: set[str] = set()
    renamed: dict[str, str] = {}
    duplicated: set[str] = set()
    counter = 0

    def fresh() -> str:
        nonlocal counter
        while True:
            counter += 1
            name = f"tvid{counter}"
            if name not in present and name not in claimed:
                claimed.add(name)
                return name

    changed = False
    for node in root.iter():
        value = node.get("id")
        if value is None:
            continue
        if _ID.fullmatch(value) and value not in claimed:
            claimed.add(value)
        elif value not in renamed and not _ID.fullmatch(value):
            renamed[value] = fresh()
            node.set("id", renamed[value])
            changed = True
        else:
            duplicated.add(value)
            node.set("id", fresh())
            changed = True
    if not changed:
        return data

    def url(value: str) -> str:
        return _repair_urls(value, renamed)

    def selectors(css: str) -> str | None:
        def token(m: re.Match) -> str:
            name = m.group(1)
            if name in duplicated:
                raise LookupError(name)
            return "#" + renamed.get(name, name)

        out = []
        last = 0
        try:
            for start, end, sel, body in _iter_rules(css):
                head = _REPAIR_SELECTOR_ID.sub(token, sel)
                out.append(css[last:start] + head + "{" + url(body) + "}")
                last = end
        except LookupError:
            return None
        out.append(css[last:])
        return "".join(out)

    for node in root.iter():
        for key, value in list(node.attrib.items()):
            if key == "id":
                continue
            if _name(key)[1] == "href":
                if value.startswith("#") and value[1:] in renamed:
                    node.set(key, "#" + renamed[value[1:]])
            elif "url(" in value.lower():
                node.set(key, url(value))
        if _name(node.tag)[1] == "style" and node.text and "#" in node.text:
            repaired = selectors(node.text)
            if repaired is None:
                return data
            node.text = repaired
    for prefix, uri in (("", SVG_NS), ("xlink", XLINK_NS)):
        ET.register_namespace(prefix, uri)
    return ET.tostring(root, encoding="utf-8")


#: where a `url(` may start; the rest of the reference is scanned by hand in `_repair_urls`
_REPAIR_URL_START = re.compile(r"url\(", re.I)
_REPAIR_URL_STOP = re.compile(r"['\")]")
_REPAIR_URL_SPACE = re.compile(r"\s*")


def _repair_urls(value: str, renamed: dict[str, str]) -> str:
    r"""Rewrite `url(#id)` / `url('#id')` / `url("#id")` fragments through `renamed`, in linear time.

    Same matches and output as `re.sub(r"url\(\s*(['\"]?)#([^'\")]+?)\1\s*\)", …, re.I)`
    (pinned by a differential test), without its quadratic rescans: every failed start rescans
    to the next quote / `)`, so `url(#a` repeated N times without a `)` cost O(N²) (#2119).
    The fragment never contains a quote or `)`, so it always ends at the next such stop char;
    that position is looked up once and reused by every later start that reaches it. (A quoted
    start's stop is always its own closing quote or the next start's opening quote, so the
    whitespace after it is scanned once per stop too.)
    """
    out: list[str] = []
    last = 0
    pos = 0
    stop = -1  # first quote / `)` at or after the current fragment start; len(value) = none
    n = len(value)
    while (m := _REPAIR_URL_START.search(value, pos)) is not None:
        start = m.start()
        i = _REPAIR_URL_SPACE.match(value, m.end()).end()
        quote = value[i] if i < n and value[i] in "'\"" else ""
        i += len(quote)
        end = -1
        if i < n and value[i] == "#":
            frag = i + 1
            if stop < frag:
                found = _REPAIR_URL_STOP.search(value, frag)
                stop = found.start() if found else n
            if stop > frag and stop < n:
                if quote:
                    if value[stop] == quote:
                        j = _REPAIR_URL_SPACE.match(value, stop + 1).end()
                        if j < n and value[j] == ")":
                            name, end = value[frag:stop], j + 1
                elif value[stop] == ")":
                    # lazy `+?` then `\s*\)`: the name drops its trailing whitespace, keeps ≥ 1 char
                    name = value[frag:stop].rstrip()
                    name = name or value[frag]
                    end = stop + 1
        if end < 0:
            pos = start + 1
            continue
        out.append(value[last:start])
        out.append(f"url({quote}#{renamed.get(name, name)}{quote})")
        last = pos = end
    out.append(value[last:])
    return "".join(out)


#: an ID token inside a selector: ends at a combinator, class / pseudo / attribute, list or rule
_REPAIR_SELECTOR_ID = re.compile(r"#([^\s,>+~.#:\[\]*{}()]+)")


class _BoundedBuilder(ET.TreeBuilder):
    def __init__(
        self,
        budget: SVGBudget,
        deadline: float = math.inf,
        comments: list[tuple[ET.Element | None, str]] | None = None,
    ):
        super().__init__()
        self.budget = budget
        self.deadline = deadline
        self.depth = self.elements = self.attribute_chars = self.text_chars = 0
        # 注释**不进树**（节点 id 按兄弟序号生成，树里多一个注释节点就会改掉别人的 id）：
        # 只在调用方要时旁录 (所在父元素, 文本)；文本照样计入 max_text_chars。
        self.comments = comments
        self._open: list[ET.Element] = []

    def start(self, tag, attrs):
        self.depth += 1
        self.elements += 1
        self.attribute_chars += sum(len(k) + len(v) for k, v in attrs.items())
        if (
            self.depth > self.budget.max_depth
            or self.elements > self.budget.max_elements
            or len(attrs) > self.budget.max_attributes
            or self.attribute_chars > self.budget.max_attribute_chars
        ):
            raise SVGError("svg_resource_limit")
        if not self.elements & 0x3FF:
            _check_deadline(self.deadline)
        element = super().start(tag, attrs)
        self._open.append(element)
        return element

    def end(self, tag):
        self.depth -= 1
        if self._open:
            self._open.pop()
        return super().end(tag)

    def comment(self, text):
        if self.comments is None:
            return None
        self.text_chars += len(text)
        if self.text_chars > self.budget.max_text_chars:
            raise SVGError("svg_resource_limit")
        self.comments.append((self._open[-1] if self._open else None, text))
        return None

    def data(self, data):
        self.text_chars += len(data)
        if self.text_chars > self.budget.max_text_chars:
            raise SVGError("svg_resource_limit")
        return super().data(data)

    def doctype(self, name, pubid, system):
        raise SVGError("svg_dtd_forbidden")

    def pi(self, target, data):
        raise SVGError("svg_processing_instruction_forbidden")


def _name(tag: str) -> tuple[str, str]:
    if tag.startswith("{"):
        return tuple(tag[1:].split("}", 1))
    return "", tag


def _css_value(value: str) -> list[str]:
    # Reject escapes/comments rather than attempting a second, incomplete CSS lexer.
    if any(token in value for token in ("\\", "/*", "*/", "@", "{", "}", "<", ">")):
        raise SVGError("svg_unsafe_css")
    refs = [m.group(2)[1:] for m in _URL.finditer(value)]
    rest = _URL.sub("", value)
    if re.search(r"url\s*\(|expression\s*\(|var\s*\(|javascript\s*:|vbscript\s*:", rest, re.I):
        raise SVGError("svg_external_resource")
    # Color functions are the only functions needed by static figure presentation.
    if any(
        f.lower() not in ("rgb", "rgba", "hsl", "hsla")
        for f in re.findall(r"(?<![\w-])([\w-]+)\s*\(", rest)
    ):
        raise SVGError("svg_unsafe_css")
    return refs


def _declarations(css: str, deadline: float = math.inf) -> list[str]:
    refs: list[str] = []
    for n, part in enumerate(css.split(";")):
        if not n & 0xFF:
            _check_deadline(deadline)  # 一个 `style` 属性 / 一条规则里可以塞几十万条声明
        if not part.strip():
            continue
        match = _DECLARATION.fullmatch(part)
        if not match or match.group(1).lower() not in _CSS_PROPERTIES:
            raise SVGError("svg_unsafe_css")
        refs.extend(_css_value(match.group(2)))
    return refs


_TRAILING_SPACE = re.compile(r"\s*")


def _stylesheet(
    css: str,
    max_rules: int | None = None,
    deadline: float = math.inf,
    counted: list[int] | None = None,
) -> list[str]:
    """逐条规则校验。只用下标推进：不切片复制剩余全文（原来每条规则 `css[pos:].strip()` 复制一遍，几十万条短规则平方级）。"""
    refs: list[str] = []
    pos = 0
    rules = 0
    while pos < len(css):
        if _TRAILING_SPACE.match(css, pos).end() == len(css):
            break
        rules += 1
        if counted is not None:
            counted[0] += 1
        if max_rules is not None and rules > max_rules:
            raise SVGError("svg_resource_limit")
        if not rules & 0xFF:
            _check_deadline(deadline)
        match = _RULE.match(css, pos)
        if not match or not _SELECTOR.fullmatch(match.group(1).strip()):
            raise SVGError("svg_unsafe_css")
        if any(not selector.strip() for selector in match.group(1).split(",")):
            raise SVGError("svg_unsafe_css")
        refs.extend(_declarations(match.group(2), deadline))
        pos = match.end()
    return refs


def check_image_data(value: str, budget: SVGBudget) -> tuple[int, int]:
    match = re.fullmatch(r"data:image/(png|jpeg);base64,([A-Za-z0-9+/=\s]+)", value)
    if not match:
        raise SVGError("svg_external_resource")
    encoded = re.sub(r"\s", "", match.group(2))
    if len(encoded) > (budget.max_image_bytes + 2) // 3 * 4:
        raise SVGError("svg_resource_limit")
    try:
        raw = base64.b64decode(encoded, validate=True)
    except (ValueError, binascii.Error) as exc:
        raise SVGError("svg_invalid_image") from exc
    if len(raw) > budget.max_image_bytes:
        raise SVGError("svg_resource_limit")
    width = height = 0
    if match.group(1) == "png":
        if len(raw) < 33 or raw[:8] != b"\x89PNG\r\n\x1a\n" or raw[8:16] != b"\0\0\0\rIHDR":
            raise SVGError("svg_invalid_image")
        width, height = struct.unpack(">II", raw[16:24])
    else:
        if raw[:2] != b"\xff\xd8":
            raise SVGError("svg_invalid_image")
        pos = 2
        while pos + 4 <= len(raw):
            if raw[pos] != 0xFF:
                break
            marker = raw[pos + 1]
            if marker == 0xFF:
                pos += 1
                continue
            if marker in (0xD9, 0xDA):
                break
            length = int.from_bytes(raw[pos + 2 : pos + 4], "big")
            if length < 2 or pos + 2 + length > len(raw):
                break
            if marker in (0xC0, 0xC1, 0xC2) and length >= 8:
                height, width = struct.unpack(">HH", raw[pos + 5 : pos + 9])
                break
            pos += 2 + length
    if width <= 0 or height <= 0:
        raise SVGError("svg_invalid_image")
    if width * height > budget.max_image_pixels:
        raise SVGError("svg_resource_limit")
    return len(raw), width * height


def _references(nodes, edges, refs, ids, budget, deadline: float = math.inf):
    for index, names in refs.items():
        for name in names:
            if name not in ids:
                raise SVGError("svg_missing_reference")
            edges[index].append(ids[name])
    # Child and resource edges together catch use -> ancestor recursion as well as
    # indirect gradient/pattern cycles. Memoized expansion also bounds exponential use DAGs.
    done: dict[int, int] = {}
    active: set[int] = set()
    tick = 0
    for root in range(len(nodes)):
        stack = [(root, False)]
        while stack:
            tick += 1
            if not tick & 0x3FF:
                _check_deadline(
                    deadline
                )  # 全图遍历：几万个节点 + 引用边，慢机器上整段不查墙钟会多等一截
            node, finish = stack.pop()
            if node in done:
                continue
            if finish:
                count = 1 + sum(done[child] for child in edges[node])
                if count > budget.max_expanded_elements:
                    raise SVGError("svg_resource_limit")
                done[node] = count
                active.remove(node)
                continue
            if node in active:
                raise SVGError("svg_reference_cycle")
            active.add(node)
            stack.append((node, True))
            stack.extend((child, False) for child in reversed(edges[node]))


#: 编辑器写进来的、对画面没有作用的 CSS 声明（Illustrator 的 `enable-background`、Inkscape 的 `-inkscape-*`、clipPath 里 use 上的
#: `overflow`……）。只在 `tolerant` 模式里**删掉**它们再验证；其余没见过的属性照旧拒绝。
_INERT_CSS = {
    "enable-background",
    "overflow",
    "line-height",
    "text-align",
    "font-variation-settings",
    "font-feature-settings",
    "-inkscape-font-specification",
    "-inkscape-stroke",
    "solid-color",
    "solid-opacity",
}
_INERT_CSS_VALUES = {("isolation", "auto"), ("mix-blend-mode", "normal")}
#: 公共 SVG DTD 声明（没有内部子集，所以没有实体）：Illustrator 老版本的「另存为」会写它
_PUBLIC_SVG_DOCTYPE = re.compile(
    r"<!DOCTYPE\s+svg\s+PUBLIC\s+\"[^\"\[\]<>]*\"\s+\"[^\"\[\]<>]*\"\s*>", re.I
)


_INERT_DECLARATION = re.compile(r"\s*(-?[a-z][a-z-]*)\s*:\s*(.*)\Z", re.S | re.I)


def _inert(decl: str) -> bool:
    m = _INERT_DECLARATION.fullmatch(decl)
    if not m:
        return False
    prop, value = m.group(1).lower(), m.group(2).strip().lower()
    return prop in _INERT_CSS or (prop, value) in _INERT_CSS_VALUES


def _drop_inert(css_body: str, deadline: float = math.inf) -> str:
    kept = []
    for n, d in enumerate(css_body.split(";")):
        if not n & 0xFF:
            _check_deadline(deadline)
        if d.strip() and not _inert(d):
            kept.append(d)
    return ";".join(kept)


def _tolerate(root: ET.Element, deadline: float = math.inf) -> None:
    """`tolerant` 模式的清理（外部 SVG 导入用，ADR 0189）：编辑器的私有命名空间元素与属性、整段 metadata、对画面没作用的
    CSS 声明删掉；**安全规则一条不放**——脚本、事件属性、外链、DTD / 实体、引用环、预算照旧由后面的验证拒绝。"""
    # 每个父节点一趟过滤、整体替换子节点列表：逐个 `parent.remove(child)` 每次都要线性找一遍，大量保留节点后跟大量要删的节点时
    # 是平方级（Codex 线程 4656770810）；墙钟按子节点计数检查，一个父节点下挂几万个子节点也查得到
    tick = 0
    for parent in list(root.iter()):
        kept = []
        dropped = False
        for child in parent:
            tick += 1
            if not tick & 0xFF:
                _check_deadline(deadline)
            ns, tag = _name(child.tag) if isinstance(child.tag, str) else ("", "")
            if (
                not isinstance(child.tag, str)
                or (ns not in ("", SVG_NS))
                or (tag == "metadata" and ns in ("", SVG_NS))
            ):
                dropped = True
            else:
                kept.append(child)
        if dropped:
            parent[:] = kept
    for tick, node in enumerate(root.iter()):
        if not tick & 0xFF:
            _check_deadline(deadline)
        for key in list(node.attrib):
            ans, _attr = _name(key)
            if ans not in ("", _XML_NS, XLINK_NS):
                del node.attrib[key]
        if "style" in node.attrib:
            node.set("style", _drop_inert(node.get("style") or "", deadline))
        if _name(node.tag)[1] == "style" and node.text:
            text, out, last = node.text, [], 0
            for n, (start, end, sel, body) in enumerate(_iter_rules(text)):
                if not n & 0xFF:
                    _check_deadline(deadline)
                out.append(text[last:start] + sel + "{" + _drop_inert(body, deadline) + "}")
                last = end
            out.append(text[last:])
            node.text = "".join(out)


def parse_svg(
    data: bytes,
    *,
    budget: SVGBudget | None = None,
    tolerant: bool = False,
    deadline: float = math.inf,
    unicode_ids: bool = False,
    comments: list[tuple[ET.Element | None, str]] | None = None,
) -> ET.Element:
    """Parse a bounded safe static SVG, validating every local resource reference.

    `unicode_ids`（读**我们自己写出的 SVG** 的口子才传：SVG 导出把对象 / 组的名字原样写进 `id`，中文也行，ADR 0208 §七之三）：
    `id` 属性另认 Unicode 的 XML 名字；这些 id 只是标记，任何引用的语法仍只认 ASCII（指向它的引用照旧失败）。缺省关：
    其它调用方（worker 输出、场景解析）里 `面板` 之类仍是 `svg_invalid_id`。

    `tolerant`（外部 SVG 导入，ADR 0189）：先删掉公共 SVG DTD 声明（没有内部子集）、编辑器私有命名空间、metadata 与对画面没作用的
    CSS 声明，再做与严格模式**完全相同**的验证。实体、外链、脚本、事件属性、引用环、预算不放宽。

    `comments`（只读旁录，缺省不收）：传一个空列表，解析时把每条 XML 注释按 ``(所在父元素, 文本)``
    追加进去——matplotlib 把文字转轮廓后，刻度数字只剩在注释里（`svgaxes` 读它）。注释不进树、
    不改任何验证；文本计入同一份 `max_text_chars` 预算。验证失败时列表内容作废。"""
    budget = budget or SVGBudget()
    _check_deadline(deadline)
    if len(data) > budget.max_bytes:
        raise SVGError("svg_resource_limit")
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise SVGError("svg_encoding_unsupported") from exc
    if "\x00" in text:
        raise SVGError("svg_encoding_unsupported")
    if tolerant:
        text = _PUBLIC_SVG_DOCTYPE.sub("", text, count=1)
    if re.search(r"<!\s*(?:DOCTYPE|ENTITY)\b", text, re.I):
        raise SVGError("svg_dtd_forbidden")
    encoding = _declared_encoding(text)
    if encoding is not None and encoding.lower().replace("-", "") != "utf8":
        raise SVGError("svg_encoding_unsupported")
    try:
        root = ET.fromstring(
            text, parser=ET.XMLParser(target=_BoundedBuilder(budget, deadline, comments))
        )
    except (ET.ParseError, LookupError) as exc:
        raise SVGError("svg_unparseable") from exc
    _check_deadline(deadline)
    if _name(root.tag) not in ((SVG_NS, "svg"), ("", "svg")):
        raise SVGError("svg_invalid_root")
    if tolerant:
        _tolerate(root, deadline)
    nodes = list(root.iter())
    indices = {id(node): i for i, node in enumerate(nodes)}
    edges = [[indices[id(child)] for child in node] for node in nodes]
    _check_deadline(deadline)
    ids: dict[str, int] = {}
    refs: dict[int, list[str]] = {}
    metadata: set[int] = set()
    image_bytes = image_pixels = 0
    css_rules = [0]  # 全文档 `<style>` 规则累计
    for index, node in enumerate(nodes):
        if not index & 0xFF:
            _check_deadline(deadline)
        ns, tag = _name(node.tag)
        in_metadata = index in metadata or (ns in ("", SVG_NS) and tag == "metadata")
        if in_metadata:
            metadata.update(edges[index])
        if ns not in ("", SVG_NS):
            if not in_metadata or ns not in _METADATA_NS:
                raise SVGError("svg_foreign_namespace")
        elif tag not in _STATIC_ELEMENTS:
            raise SVGError("svg_unsafe_element")
        if tag == "style":
            if node.get("type", "text/css") != "text/css" or len(node):
                raise SVGError("svg_unsafe_css")
            left = None if budget.max_css_rules is None else budget.max_css_rules - css_rules[0]
            refs[index] = _stylesheet(node.text or "", left, deadline, css_rules)
        for key, value in node.attrib.items():
            ans, attr = _name(key)
            if attr.lower().startswith("on") or (ans == _XML_NS and attr == "base"):
                raise SVGError("svg_unsafe_attribute")
            if ans not in ("", _XML_NS, XLINK_NS) and not (in_metadata and ans in _METADATA_NS):
                raise SVGError("svg_foreign_namespace")
            if ans == _XML_NS and attr not in ("lang", "space"):
                raise SVGError("svg_unsafe_attribute")
            if attr == "id":
                if ans or not _id_ok(value, unicode_ids) or value in ids:
                    raise SVGError("svg_invalid_id")
                ids[value] = index
            elif attr == "href":
                if value.startswith("#") and _ID.fullmatch(value[1:]):
                    refs.setdefault(index, []).append(value[1:])
                elif tag == "image" and ns in ("", SVG_NS):
                    size, pixels = check_image_data(value, budget)
                    image_bytes += size
                    image_pixels += pixels
                    if (
                        image_bytes > budget.max_image_bytes
                        or image_pixels > budget.max_image_pixels
                    ):
                        raise SVGError("svg_resource_limit")
                else:
                    raise SVGError("svg_external_resource")
            elif attr == "style":
                refs.setdefault(index, []).extend(_declarations(value, deadline))
            elif attr.lower() in ("src", "base"):
                raise SVGError("svg_external_resource")
            elif attr in _CSS_PROPERTIES or (
                not in_metadata and re.search(r"url\s*\(|\\", value, re.I)
            ):
                refs.setdefault(index, []).extend(_css_value(value))
        if tag in ("image", "use", "textPath") and not any(
            _name(k)[1] == "href" for k in node.attrib
        ):
            raise SVGError("svg_missing_reference")
    _check_deadline(deadline)
    _references(nodes, edges, refs, ids, budget, deadline)
    return root


_ID_REF = re.compile(r"#([A-Za-z_][\w.:-]*)")


def canonical_digest(data: bytes, *, budget: SVGBudget | None = None) -> str:
    """Matplotlib 每次保存都不同的两处（`<metadata>` 里的日期、随机盐生成的元素 id）抹平后的 SVG 摘要。

    用来回答「这份 SVG 与活 Figure 此刻的序列化是不是同一张图」：解析走严格解析器（拒 DTD / 活动内容，
    先只去掉 matplotlib 的惰性声明）；`<metadata>` 子树丢弃；`id` 按首次出现的顺序重编号，所有
    `#id` 引用（`href` / `url(#…)` / 样式）同步改写；其余字节（路径数据、坐标、样式）一个不动。
    相等 = 画出来的内容相同，不是「文件名对得上」。
    """
    root = parse_svg(strip_matplotlib_doctype(data), budget=budget)
    meta = f"{{{SVG_NS}}}metadata"
    for parent in root.iter():
        for child in list(parent):
            if child.tag == meta:
                parent.remove(child)
    ids: dict[str, str] = {}
    for node in root.iter():
        value = node.get("id")
        if value is not None and value not in ids:
            ids[value] = f"i{len(ids)}"

    def rewrite(text: str) -> str:
        return _ID_REF.sub(lambda m: "#" + ids.get(m.group(1), m.group(1)), text)

    for node in root.iter():
        for key, value in list(node.attrib.items()):
            node.set(key, ids[value] if key == "id" else rewrite(value))
        if node.text:
            node.text = rewrite(node.text)
        if node.tail:
            node.tail = rewrite(node.tail)
    import hashlib

    return hashlib.sha256(ET.tostring(root, encoding="utf-8")).hexdigest()
