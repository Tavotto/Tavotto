"""「画完后一句话继续改」的稿子：画布此刻的样子 ↔ 一段带编号的 SVG（ADR 0223 修订 2026-12-24）。

用户随时会手动改图，模型当初写的那段 SVG 很快就过时；所以每次都从画布现写一份稿子（`write`），每个对象一个标签、
带编号 `data-o`。模型只回逐处替换；`read` 逐个标签比对：

- 标签一个字没变的对象**原样还回**，连同 SVG 写不出来的字段（名字、锁定、箭头端型……）；
- 变了的，只把真正变了的那几项写回原对象：新旧两个标签各经同一个导入器落一次，比出差别再套上去，稿子写不准的地方不会混进来；
- 没有编号的是新画的，与从零画整张图同一条路落成对象；编号没了的 = 删掉。
"""

from __future__ import annotations

import copy
import math
import re
from xml.etree import ElementTree as ET
from xml.sax.saxutils import escape, quoteattr

from .. import richtext
from ..rendercore import svgimport
from . import agentobjects, drawlinks, svgdraw, vectorgeom
from .svgdraw import PT

#: 能写进稿子让模型改的；其余（子图、图片……）只留一个占位框，告诉模型那里有东西
EDITABLE = ("shape", "arrow", "path", "text")
#: 稿子里两位小数，落回来的差别小于这么多不算改过
_SAME_MM = 0.02
_SAME = 1e-3
_BOX = ("x", "y", "w", "h")
_SIDES = (("headStart", "data-head-start"), ("headEnd", "data-head-end"))
_FAMILY = {"serif": "Times New Roman, serif", "monospace": "Courier New, monospace"}
_ANCHOR = {"left": "start", "center": "middle", "right": "end"}


# ------------------------------------------------------------------ 画布 → 稿子
def _n(v: float) -> str:
    return f"{round(float(v), 2):g}"


def _alpha(o: dict, k: str) -> str:
    v = o.get(k)
    return "" if v is None or v == 1 else f" {k.replace('O', '-o')}='{float(v):g}'"


class _Defs:
    """渐变：同样的只写一份。"""

    def __init__(self) -> None:
        self.ids: dict[str, str] = {}

    def paint(self, grad: object, flat: object) -> str:
        if not isinstance(grad, dict) or not grad.get("stops"):
            return str(flat) if flat else "none"
        stops = "".join(
            f"<stop offset='{s['offset']:g}' stop-color='{s['color']}'"
            + (f" stop-opacity='{s['opacity']:g}'" if s.get("opacity") is not None else "")
            + "/>"
            for s in grad["stops"]
        )
        if grad.get("kind") == "radial":
            (cx, cy), r = grad.get("center") or (0.5, 0.5), grad.get("radius") or 0.5
            body = (
                f"<radialGradient id='@' cx='{cx:g}' cy='{cy:g}' r='{r:g}'>{stops}</radialGradient>"
            )
        else:
            (x1, y1), (x2, y2) = grad.get("from") or (0, 0), grad.get("to") or (1, 0)
            body = (
                f"<linearGradient id='@' x1='{x1:g}' y1='{y1:g}' x2='{x2:g}' y2='{y2:g}'>"
                f"{stops}</linearGradient>"
            )
        return f"url(#{self.ids.setdefault(body, f'grad{len(self.ids) + 1}')})"

    def text(self) -> str:
        body = "".join(b.replace("id='@'", f"id='{i}'") for b, i in self.ids.items())
        return f"<defs>{body}</defs>\n" if body else ""


def _d(subs: list[dict]) -> str:
    def at(p) -> str:
        return f"{_n(p[0])} {_n(p[1])}"

    out = []
    for s in subs:
        ns = s["nodes"]
        if not ns:
            continue
        out.append(f"M{at(ns[0]['p'])}")
        for a, b in [*zip(ns, ns[1:]), *([(ns[-1], ns[0])] if s["closed"] else [])]:
            if a["out"] == a["p"] and b["in"] == b["p"]:
                if b is not ns[0]:
                    out.append(f"L{at(b['p'])}")
            else:
                out.append(f"C{at(a['out'])} {at(b['in'])} {at(b['p'])}")
        if s["closed"]:
            out.append("Z")
    return "".join(out)


def _style(o: dict, defs: _Defs) -> str:
    line = o["type"] == "arrow" or o.get("shape") == "line"
    out = "" if line else f" fill='{defs.paint(o.get('fillGradient'), o.get('fill'))}'"
    if not line and o.get("fill"):
        out += _alpha(o, "fillOpacity")
        if o.get("fillRule") == "evenodd":
            out += " fill-rule='evenodd'"
    if o.get("stroke") is not False:
        out += (
            f" stroke='{defs.paint(o.get('strokeGradient'), o.get('color'))}'"
            f" stroke-width='{round(float(o.get('strokePt') or 1) * PT, 3):g}'"
        )
        out += _alpha(o, "strokeOpacity")
        if o.get("dashPattern"):
            out += f" stroke-dasharray='{' '.join(_n(v * PT) for v in o['dashPattern'])}'"
        for k, name in (("lineCap", "stroke-linecap"), ("lineJoin", "stroke-linejoin")):
            if o.get(k):
                out += f" {name}='{o[k]}'"
    # 旧的 `head: end|both` 与新的端型字段同一个读法：稿子里要看得见画布上的头
    for (_, name), kind in zip(_SIDES, vectorgeom.arrow_heads(o)):
        if kind != "none":
            out += f" {name}='{kind}'"
    return out + _alpha(o, "opacity")


def _turn(o: dict) -> str:
    deg = float(o.get("rotationDeg") or 0)
    cx, cy = o["x"] + o["w"] / 2, o["y"] + o["h"] / 2
    return f" transform='rotate({deg:g} {_n(cx)} {_n(cy)})'" if deg else ""


def _words(o: dict) -> str:
    size = float(o["sizePt"]) * PT
    side = o.get("align") or "left"
    x = o["x"] + o["w"] * {"left": 0.0, "center": 0.5, "right": 1.0}.get(side, 0.0)
    y = o["y"] + svgimport.BASELINE_EM * size
    out = (
        f" x='{_n(x)}' y='{_n(y)}' font-size='{round(size, 3):g}' fill='{o.get('color') or '#000000'}'"
        f" text-anchor='{_ANCHOR.get(side, 'start')}'"
    )
    if o.get("fontFamily") != "sans-serif":
        out += f" font-family='{_FAMILY.get(o.get('fontFamily'), _FAMILY['serif'])}'"
    out += " font-weight='bold'" if o.get("bold") else ""
    out += " font-style='italic'" if o.get("italic") else ""
    body = []
    for k, row in enumerate(str(o.get("text") or "").split("\n")):
        runs = "".join(_run(r, size) for r in richtext.parse_runs(row, o.get("textFormat")))
        body.append(
            runs
            if not k
            else f"<tspan x='{_n(x)}' dy='{_n(svgimport.LINE_EM * size)}'>{runs}</tspan>"
        )
    return f"<text{out}{_alpha(o, 'opacity')}{_turn(o)}{{}}>{''.join(body)}</text>"


def _run(r, size: float) -> str:
    attrs = " font-weight='bold'" if r.bold else ""
    attrs += " font-style='italic'" if r.italic else ""
    if r.script:
        up = str(r.script).startswith(("sup", "^"))
        attrs += f" baseline-shift='{'super' if up else 'sub'}' font-size='{size * 0.7:.3g}'"
    return f"<tspan{attrs}>{escape(r.text)}</tspan>" if attrs else escape(r.text)


#: 文字底色在稿子里画成一个只读的矩形：模型看到的要与画布一致，才不会把浅色字改深
_GROUND = "data-bg"


def _ground(o: dict) -> str:
    if o.get("type") != "text" or not o.get("bg"):
        return ""
    return (
        f"<rect {_GROUND}='下一段文字的底色，改这一行不生效' x='{_n(o['x'])}' y='{_n(o['y'])}' "
        f"width='{_n(o['w'])}' height='{_n(o['h'])}' fill={quoteattr(str(o['bg']))}"
        f"{_alpha(o, 'opacity')}{_turn(o)}/>\n"
    )


def _tag(o: dict, defs: _Defs) -> str:
    """一个对象 → 一个标签；`{}` 留给编号。"""
    if o.get("type") not in EDITABLE:
        return (
            f"<rect{{}} data-kind='{escape(str(o.get('type')))}' x='{_n(o['x'])}' y='{_n(o['y'])}' "
            f"width='{_n(o['w'])}' height='{_n(o['h'])}' fill='none'/>"
        )
    if o["type"] == "text":
        return _words(o)
    tail = _style(o, defs) + _turn(o)
    if o["type"] == "arrow" or o.get("shape") == "line":
        a, b = o.get("start") or {"rx": 0, "ry": 0.5}, o.get("end") or {"rx": 1, "ry": 0.5}
        (x1, y1), (x2, y2) = (
            (o["x"] + p["rx"] * o["w"], o["y"] + p["ry"] * o["h"]) for p in (a, b)
        )
        return f"<line{{}} x1='{_n(x1)}' y1='{_n(y1)}' x2='{_n(x2)}' y2='{_n(y2)}'{tail}/>"
    if o.get("shape") == "rect":
        r = f" rx='{_n(o['cornerRadius'])}'" if o.get("cornerRadius") else ""
        return f"<rect{{}} x='{_n(o['x'])}' y='{_n(o['y'])}' width='{_n(o['w'])}' height='{_n(o['h'])}'{r}{tail}/>"
    if o.get("shape") == "ellipse":
        rx, ry = o["w"] / 2, o["h"] / 2
        size = f"r='{_n(rx)}'" if abs(rx - ry) < 0.005 else f"rx='{_n(rx)}' ry='{_n(ry)}'"
        name = "circle" if abs(rx - ry) < 0.005 else "ellipse"
        return f"<{name}{{}} cx='{_n(o['x'] + rx)}' cy='{_n(o['y'] + ry)}' {size}{tail}/>"
    # 其余形状（多边形、星形……）按轮廓写
    path = o if o["type"] == "path" else vectorgeom.to_path_object(o)
    return f"<path{{}} d='{_d(vectorgeom.path_to_mm(path)) if path else ''}'{tail}/>"


def _chain(o: dict) -> list[str]:
    path = o.get("groupPath") or ([o["groupId"]] if o.get("groupId") else [])
    return [g for g in path if isinstance(g, str)]


def write(
    objects: list[dict],
    page: dict | None,
    only: set[str] | None = None,
    links: dict[str, str] | None = None,
) -> str:
    """画布对象 → 稿子。`only` = 只许改这些 id：它们带 `data-pick`。`links` = 对象 id → 它画的是第几条关系（上一轮写的）。"""
    w, h = svgdraw._page(page)  # noqa: SLF001
    defs, rows, opened = _Defs(), [], []
    groups: dict[str, int] = {}
    for k, o in enumerate(objects):
        if o.get("hidden"):
            continue  # 看不见的不写进去；读回来时原样放回
        chain = _chain(o)
        same = 0
        while same < min(len(chain), len(opened)) and chain[same] == opened[same]:
            same += 1
        rows += ["</g>"] * (len(opened) - same)
        for g in chain[same:]:
            name = str((o.get("groupNames") or {}).get(g) or "").strip()
            label = f" id={quoteattr(name)}" if name else ""
            rows.append(f"<g{label} data-g='{groups.setdefault(g, len(groups) + 1)}'>")
        opened = chain
        mark = (
            f" data-o='{k + 1}'"
            + (" data-lock='1'" if o.get("locked") else "")
            + (" data-pick='1'" if only and o.get("id") in only else "")
        )
        if links and o.get("id") in links:
            mark += f" data-link='{links[o['id']]}'"
        rows.append(_ground(o) + _tag(o, defs).replace("{}", mark, 1))
    rows += ["</g>"] * len(opened)
    return (
        f"<svg viewBox='0 0 {w:g} {h:g}' font-family='Arial, Helvetica, sans-serif'>\n"
        + defs.text()
        + "\n".join(rows)
        + "\n</svg>"
    )


# ------------------------------------------------------------------ 稿子 → 画布
class _Leaf:
    """稿子里的一个标签，连同它外面各层 `<g>` 的写法。"""

    def __init__(self, el: ET.Element, outer: list[ET.Element], styles: tuple[str, ...]):
        self.el, self.outer, self.styles = el, outer, styles
        self.n = el.get("data-o")
        self.link = next((v for e in (el, *reversed(outer)) if (v := e.get("data-link"))), None)
        self.heads = {k: el.get(a) for k, a in _SIDES}
        self.attrs = {k: v for k, v in el.attrib.items() if not k.startswith("data-")}

    def bare(self) -> str:
        # 只为真正要导入的标签写 XML。标签后面的空白或解释文字不属于它。
        el = ET.Element(self.el.tag, self.attrs)
        el.text = self.el.text
        el.extend(self.el)
        return ET.tostring(el, encoding="unicode")

    def key(self, defs: dict[str, str]) -> tuple:
        """用已解析的值逐项比，不给每个未改的部件做一次 XML 往返。"""
        # tspan 的 tail 属于文字。这里保留子树原貌，不让标签和文字之间的分隔符混淆。
        children = tuple(ET.tostring(c, encoding="unicode") for c in self.el)
        paint = ()
        if defs:
            refs = [*self.attrs.values(), *self.styles, *children]
            paint = tuple(
                defs.get(ref, "") for field in refs for ref in re.findall(r"#([\w-]+)", field)
            )
        return self.el.tag, self.attrs, self.el.text, children, self.styles, self.heads, paint


def _g_attrs(g: ET.Element) -> str:
    return "".join(
        f" {k}={quoteattr(v)}"
        for k, v in g.attrib.items()
        if k != "id" and not k.startswith("data-")
    )


def _parse(svg: str) -> tuple[ET.Element, list[_Leaf], dict[str, str]]:
    # 稿子是模型写的：先拒绝一切 DTD / 实体声明，再交给解析器（与 `svgcheck.parse_svg` 同一条，实体展开因此到不了）
    # 查的必须是交给解析器的那一份：`_entities` 会把 `<&excl;DOCTYPE` 换成真的声明
    text = svgdraw._entities(svg)  # noqa: SLF001
    if re.search(r"<!\s*(?:DOCTYPE|ENTITY)\b", text, re.I):
        raise svgdraw.SvgDrawError("不能写 DOCTYPE 或实体声明，直接写字")
    try:
        root = ET.fromstring(text)
    except ET.ParseError:
        raise svgdraw.SvgDrawError(svgdraw._why(svg, "xml")) from None  # noqa: SLF001
    for el in root.iter():
        el.tag = str(el.tag).rsplit("}", 1)[-1]
    leaves: list[_Leaf] = []

    def walk(el: ET.Element, outer: list[ET.Element], styles: tuple[str, ...]) -> None:
        for c in el:
            if c.tag == "g":
                walk(c, [*outer, c], (*styles, _g_attrs(c)))
            elif c.tag not in ("defs", "desc", "title", "metadata") and c.get(_GROUND) is None:
                leaves.append(_Leaf(c, outer, styles))

    walk(root, [], ())
    defs = {
        c.get("id") or "": ET.tostring(c, encoding="unicode").strip()
        for d in root.iter("defs")
        for c in d
    }
    return root, leaves, defs


def _import(leaves: list[_Leaf], root: ET.Element, defs: dict[str, str], page) -> list[dict]:
    """几个相邻的标签按原来的分组落成画布对象。已有的组用 `=编号` 当名字，落完再认回来。"""
    rows, opened = [], []
    for leaf in leaves:
        same = 0
        while same < min(len(leaf.outer), len(opened)) and leaf.outer[same] is opened[same]:
            same += 1
        rows += ["</g>"] * (len(opened) - same)
        for g in leaf.outer[same:]:
            name = f"={g.get('data-g')}" if g.get("data-g") else g.get("id")
            rows.append(f"<g{f' id={quoteattr(name)}' if name else ''}{_g_attrs(g)}>")
        opened = leaf.outer
        rows.append(leaf.bare())
    rows += ["</g>"] * len(opened)
    box, fam = root.get("viewBox") or "", root.get("font-family") or "Arial, sans-serif"
    # 导入器直接保留单成员具名组。片段可能位于任意层级，不能把里面的白色遮挡当整页纸。
    return svgdraw.to_objects(
        f"<svg viewBox={quoteattr(box)} font-family={quoteattr(fam)}><defs>{''.join(defs.values())}</defs>"
        f"{''.join(rows)}</svg>",
        page,
        fragment=True,
    )


def _lines(leaf: _Leaf) -> list[_Leaf]:
    """一个多行 `<text>`（`_words` 的写法：换行的 tspan 带 `dy`、x 与整段相同）→ 每行一个单行的标签。"""
    el = leaf.el
    if el.tag != "text":
        return [leaf]
    first = ET.Element("text", el.attrib)
    first.text = el.text
    rows = [first]
    for c in el:
        if c.tag == "tspan" and c.get("dy") is not None and c.get("x") in (None, el.get("x")):
            more = {k: v for k, v in c.attrib.items() if k not in ("x", "dy")}
            row = ET.Element("text", {**el.attrib, **more})
            row.text = c.text
            row.extend(list(c))
            if c.tail and c.tail.strip():
                if len(row):
                    row[-1] = copy.copy(row[-1])
                    row[-1].tail = (row[-1].tail or "") + c.tail
                else:
                    row.text = (row.text or "") + c.tail
            rows.append(row)
        else:
            rows[-1].append(c)
    return [_Leaf(row, leaf.outer, leaf.styles) for row in rows] if len(rows) > 1 else [leaf]


def _block(rows: list[dict | None]) -> dict | None:
    """逐行落出来的文字对象（同一个落点，空行 = None）→ 一个多行对象。各行字号、颜色、字体不一 = None。"""
    full = [r for r in rows if r]
    if not full or any(
        r["type"] != "text"
        or any(r.get(k) != full[0].get(k) for k in ("sizePt", "color", "fontFamily"))
        for r in full
    ):
        return None
    bold, italic = all(r["bold"] for r in full), all(r["italic"] for r in full)
    runs = [
        [
            x._replace(
                bold=(x.bold or r["bold"]) and not bold,
                italic=(x.italic or r["italic"]) and not italic,
            )
            for x in richtext.parse_runs(r["text"], r.get("textFormat"))
        ]
        if r
        else []
        for r in rows
    ]
    latex = any(r.get("textFormat") for r in full) or any(
        x.bold or x.italic or x.script for row in runs for x in row
    )
    # 各行落点相同、对齐相同：最宽那行的框左右就是整块的框；往下（随旋转）接上其余各行
    wide = max(full, key=lambda r: r["w"])
    w, h = wide["w"], wide["h"]
    turn = math.radians(float(wide.get("rotationDeg") or 0))
    down = (len(rows) - 1) * h / 2
    cx = wide["x"] + w / 2 - math.sin(turn) * down
    cy = wide["y"] + h / 2 + math.cos(turn) * down
    out = {
        **wide,
        "x": cx - w / 2,
        "y": cy - h * len(rows) / 2,
        "h": h * len(rows),
        "text": "\n".join(
            richtext.serialize_latex(row) if latex else "".join(x.text for x in row) for row in runs
        ),
        "bold": bold,
        "italic": italic,
    }
    out["name"] = " ".join("".join(x.text for x in row) for row in runs if row)[:60]
    if latex:
        out["textFormat"] = "latex"
    return out


def _one(leaf: _Leaf, root, defs, page) -> dict | None:
    lines = _lines(leaf)
    if len(lines) > 1:
        rows: list[dict | None] = []
        for line in lines:
            got = _import([line], root, defs, page) if "".join(line.el.itertext()).strip() else []
            if len(got) > 1:
                return None
            rows.append(got[0] if got else None)
        return _block(rows)
    got = _import([leaf], root, defs, page)
    if len(got) != 1:
        return None
    for k, v in leaf.heads.items():
        if v:
            got[0][k] = v
        elif leaf.n:
            got[0].pop(k, None)
    return got[0]


def _close(a: object, b: object, tol: float = _SAME) -> bool:
    if isinstance(a, bool) or isinstance(b, bool):
        return a is b
    if isinstance(a, (int, float)) and isinstance(b, (int, float)):
        return math.isclose(a, b, abs_tol=tol)
    if isinstance(a, dict) and isinstance(b, dict):
        return a.keys() == b.keys() and all(_close(a[k], b[k], tol) for k in a)
    if isinstance(a, list) and isinstance(b, list):
        return len(a) == len(b) and all(_close(x, y, tol) for x, y in zip(a, b))
    return a == b


def _path_delta(o: dict, was: dict, now: dict) -> list | None:
    """给锚点及两侧手柄的两个分量各自换算成毫米。仅平移或等比例改框时不替换路径。

    只在三份路径的拓扑一致时保留原路径上未动过的高精度坐标。点数或子路径有变化时
    应用新的完整轮廓，不能把旧点按编号错套到新位置上。
    """
    old, new, author = was["subpaths"], now["subpaths"], o.get("subpaths") or []
    if old == new:
        return None
    if len(old) != len(new):
        return new
    spans = [max(float(obj[k]) for obj in (o, was, now)) for k in ("w", "h")]

    def same(p, q, axis):
        return abs(p - q) * spans[axis] <= _SAME_MM

    changed = False
    keep = len(author) == len(old)
    for i, (a, b) in enumerate(zip(old, new)):
        if a.get("closed") != b.get("closed") or len(a["nodes"]) != len(b["nodes"]):
            return new
        if keep and (
            len(author[i]["nodes"]) != len(a["nodes"]) or author[i].get("closed") != a.get("closed")
        ):
            keep = False
        for left, right in zip(a["nodes"], b["nodes"]):
            if left.keys() != right.keys() or left.get("smooth") != right.get("smooth"):
                return new
            for key in ("p", "in", "out"):
                if key in left:
                    changed |= any(
                        not same(x, y, j) for j, (x, y) in enumerate(zip(left[key], right[key]))
                    )
    if not changed:
        return None
    if not keep:
        return new
    result = copy.deepcopy(new)
    for source, a, b in zip(author, old, result):
        for original, left, right in zip(source["nodes"], a["nodes"], b["nodes"]):
            for key in ("p", "in", "out"):
                if key in original and key in left:
                    for j, (x, y) in enumerate(zip(left[key], right[key])):
                        if x == y and same(original[key][j], x, j):
                            right[key][j] = original[key][j]
    return result


def _merge(o: dict, was: dict, now: dict) -> dict | None:
    """`was` → `now` 的差别套到原对象上。换了种类、或原对象不是按这种几何存的 = None（整个换掉）。"""
    if was["type"] != now["type"]:
        return None
    out = dict(o)
    skip = {"id", "type", "name", "groupId", "groupPath", "groupNames", *_BOX}
    for k in (was.keys() | now.keys()) - skip:
        if k == "subpaths" and k in was and k in now:
            delta = _path_delta(o, was, now)
            if delta is None:
                continue
            if o["type"] != now["type"]:
                return None
            out[k] = delta
            continue
        if _close(was.get(k), now.get(k)):
            continue
        if k in ("subpaths", "shape", "start", "end") and o["type"] != now["type"]:
            return None
        if k in now:
            out[k] = now[k]
        else:
            out.pop(k, None)
    for k in _BOX:
        if abs(now[k] - was[k]) > _SAME_MM / 2:
            out[k] = o[k] + (now[k] - was[k])
    if o["type"] == "arrow" and any(was.get(k) != now.get(k) for k, _ in _SIDES):
        out.pop("head", None)  # 旧字段不再作数，免得删掉的头又从它那里冒出来
        out.update({k: now.get(k, "none") for k, _ in _SIDES})
    if o["type"] == "text" and out.get("text") != o.get("text"):
        # 文字与它的写法是一对：原对象是旧标记、稿子落出来的是 LaTeX 子集时不能只换文字
        if now.get("textFormat"):
            out["textFormat"] = now["textFormat"]
        else:
            out.pop("textFormat", None)
        out["name"] = now.get("name") or o.get("name")
    return out


def _fixed(o: dict, only: set[str] | None) -> bool:
    return (
        o.get("type") not in EDITABLE or bool(o.get("locked")) or bool(only and o["id"] not in only)
    )


def read(
    old: str, new: str, objects: list[dict], page: dict | None, only: set[str] | None = None
) -> dict:
    """改过的稿子 → `{rows, links, changed, removed, added, kept_out}`。

    `links` 与 `rows` 一一对应：这个对象画的是第几条关系（`data-link`），没有 = None。
    `rows` 是改后的对象，从下到上：原来的带着自己的 id；新画的没有 id，`groupPath` 是组名，已有的组写成 `=组 id`。
    `only` 之外的原对象不许动，被动了的原样留着、数进 `kept_out`。读不成抛 `SvgDrawError`。"""
    root0, leaves0, defs0 = _parse(old)
    root, leaves, defs = _parse(new)
    before = {leaf.n: leaf for leaf in leaves0}
    gids = {
        g.get("data-g"): gid
        for k, o in enumerate(objects)
        if str(k + 1) in before
        for g, gid in zip(before[str(k + 1)].outer, _chain(o))
    }
    rows: list[dict] = []
    links: list[str | None] = []
    batch = 0
    seen: set[str] = set()
    changed, kept_out, added = [], [], 0
    run: list[_Leaf] = []

    def flush() -> None:
        nonlocal added, batch
        if run:
            batch += 1
            alone = run[0] if len(run) == 1 and any(run[0].heads.values()) else None
            one = _one(alone, root, defs, page) if alone else None
            for o in [one] if one else _import(run, root, defs, page):
                # 无名组的占位按各次导入的序号编，分开导入的两组不能认成一个
                path = [
                    f"={gids[g[1:]]}"
                    if g.startswith("=") and g[1:] in gids
                    else f"{g}.{batch}"
                    if g.startswith(agentobjects.UNNAMED_GROUP)
                    else g
                    for g in o.pop("groupPath", None) or []
                ]
                rows.append({**{k: v for k, v in o.items() if k != "id"}, "groupPath": path})
                links.append(run[0].link)
                added += 1
            run.clear()

    for leaf in leaves:
        if leaf.n not in before or leaf.n in seen:
            headed = any(leaf.heads.values())  # 箭头的头写在属性里，要一根一根落
            if headed or (run and run[0].link != leaf.link):
                flush()
            run.append(leaf)
            if headed:
                flush()
            continue
        flush()
        seen.add(leaf.n)
        o = objects[int(leaf.n) - 1]
        was = before[leaf.n]
        if leaf.key(defs) == was.key(defs0):
            rows.append(o)
            links.append(leaf.link)
            continue
        if _fixed(o, only):
            kept_out.append(o["id"])
            rows.append(o)
            links.append(None)
            continue
        a, b = _one(was, root0, defs0, page), _one(leaf, root, defs, page)
        got = _merge(o, a, b) if a and b else None
        if got is None:
            # 换了种类：旧的去掉，在原处落新的
            seen.discard(leaf.n)
            changed.append(o["id"])
            run.append(leaf)
            flush()
            added -= 1
            seen.add(leaf.n)
            continue
        if got != o:
            changed.append(o["id"])
        rows.append(got)
        links.append(leaf.link)
    flush()
    removed = []
    # 一次找齐原来的邻居，再按修改后的前后顺序放回隐藏、锁定和选区外的对象。
    # 整个换掉的对象还没有 id，不是旧对象的邻居。连续的隐藏对象保留原有的次序。
    present = {o["id"] for o in rows if o.get("id")}
    restore: dict[str | None, list] = {}
    previous = None
    for k, o in enumerate(objects, 1):
        if str(k) in seen:
            if o["id"] in present:
                previous = o["id"]
            continue
        hidden = str(k) not in before
        if hidden or _fixed(o, only):
            if not hidden:
                kept_out.append(o["id"])
            restore.setdefault(previous, []).append(o)
        else:
            removed.append(o["id"])
    if restore:
        ordered = restore.pop(None, [])
        marked: list[str | None] = [None] * len(ordered)
        for item, link in zip(rows, links):
            ordered.append(item)
            marked.append(link)
            if extra := restore.get(item.get("id")):
                ordered.extend(extra)
                marked.extend([None] * len(extra))
        rows, links = ordered, marked
    return {
        "rows": rows,
        "links": links,
        "changed": changed,
        "removed": removed,
        "added": added,
        "kept_out": kept_out,
    }


# ------------------------------------------------------------------ 提示词
_HOW = """## 稿子
- `<svg_now>` 是这张图此刻的样子，用户可能已经手动改过，以它为准。每个标签的 `data-o` 是对象编号，`data-g` 是组编号：改原来的东西时编号留着，新画的东西不写编号，也不抄别人的编号。
- 线和路径上的 `data-head-start` / `data-head-end` 就是箭头的头，画面上已经带着；改方向、换箭头改它，不要再另画三角形。新画的箭头也这样写，值用 `triangle`。
- 带 `data-kind` 的框是图片或子图，在稿子里只占个位置，不能改；别压在它上面。带 `data-lock` 的是用户锁定的，不要动。

## 怎么改
- 只做用户要的，以及因此**必须**跟着动的：腾出位置、挪开被盖住的字和箭头、让相连的线重新接上、同名标签和图例保持一致。其余一个字不动，不顺手美化，不换风格。
- 新画的东西与图上同类的画法、线宽、字号、配色一致，图上新加的字用图里原有文字的语言，放进合适的 `<g>`；新的一组用看得懂的名字作 id。
- 先想清楚改完整张图是什么样，再动手：每样被影响的东西都要有对应的 `edits`，不留半截的箭头、悬空的引线、盖了一半的图形。

## 输出
只输出一个 JSON 对象，不要解释，不要 Markdown 围栏：
{"edits": [{"old": "稿子里的一段", "new": "换成的内容"}, …], "unhandled": [{"reason": "一句话"}, …], "notes": ["一句话", …], "links": ["1 | 从谁 -> 到谁 | 是什么", …]}
- `old` 从 `<svg_now>` 里**逐字**抄，长到全文只出现一次（抄到 `data-o='…'` 就够了，通常抄整个标签）；`new` 是替换后的内容，空字符串 = 删掉。要新增，就抄一个相邻的标签，在 `new` 里连它一起写。
- 同一种写法处处都要换（例如整张图换配色），写一条 `{"old": "fill='#5d6670'", "new": "fill='#444444'", "all": true}`，全文一起换。
- 要挪动一整组，在它的 `<g … data-g='…'>` 上加 `transform='translate(dx dy)'`，不用逐个改。
- `unhandled`：**没做到**的，用用户的语言各说一句原因；都做到了就给空的。
- `notes`：已经照做，但与科学常识不符、用户最好再核对的，用用户的语言说一句；没有就给空的，不要用它复述改了什么。
- `links`：这次**新画或改了去向**的连线，按单向 ->、双向 ↔、可逆 ⇌、抑制 ⊣、无向关联 — 逐条列出。保留原文的证据强度和适用条件，并在 `new` 里给对应的线写上 `data-link='1'`（对应序号）。「谁」写它所在 `<g>` 的 id，图外的一端写 `-`。没有就给空的。"""

_FRESH = '用户此刻打开的是「绘制机理图」。如果这句话要的是**另画一张新图**，而不是改这一张，就只回 `{"fresh": true}`。'

_LOOK = (
    "你刚按这句话改过一轮，附图与 `<svg_now>` 是改完的样子。先当一个没看过指令的读者把整张图看一遍，再检查：要改的是否都改到了；"
    "新画的有没有盖住、压住别的东西，有没有留下半截的箭头、悬空的引线；箭头的方向与落点；文字有没有重叠、出框；新旧两部分是否协调。"
    "只改真的有毛病的地方，写法同上；没有毛病就给空的 `edits`。"
)

_PICKED = "用户选中了一部分（带 `data-pick='1'` 的标签）：只改这些和新画的东西，别的不许动。"


def system(page: dict | None) -> str:
    return "\n\n".join(
        [
            "你是一位资深科研插画师。用户的论文示意图已经画好，现在要照用户的一句话修改它。画图的要求如下，新画的部分同样遵守（其中列关系、`data-link`、手画箭头头的写法这次不用）。",
            svgdraw.writing_rules(page),
            _HOW,
        ]
    )


def prompt(
    draft: str,
    instruction: str,
    *,
    picked: bool = False,
    fresh: bool = False,
    look: bool = False,
    with_image: bool = False,
    found: list[str] | None = None,
    listed: list[str] | None = None,
) -> str:
    return "\n".join(
        [
            "<instruction>",
            instruction.strip(),
            "</instruction>",
            *([_PICKED] if picked else []),
            *([_FRESH] if fresh else []),
            *([_LOOK if with_image else _LOOK.replace("附图与 ", "")] if look else []),
            *(["程序量出来的问题：", *[f"- {line}" for line in found]] if found else []),
            *(
                ["上一轮列的 `links`（有增改就保留原编号并回完整的一份，没有就给空的）：", *listed]
                if listed
                else []
            ),
            "<svg_now>",
            draft,
            "</svg_now>",
        ]
    )


def apply_edits(draft: str, edits: object) -> tuple[str, list[str]]:
    """照 `edits` 逐条替换 → `(改后的稿子, 没对上的那几条的 old)`。抄错的、不止一处又没写 `all` 的不猜。"""
    missed = []
    for e in edits if isinstance(edits, list) else []:
        old, new = (e.get("old"), e.get("new")) if isinstance(e, dict) else (None, None)
        if not (isinstance(old, str) and isinstance(new, str) and old):
            continue
        n = draft.count(old)
        if n == 1 or (n and e.get("all") is True):
            draft = draft.replace(old, new)
        else:
            missed.append(old)
    return draft, missed


def shown_links(draft: str, listed: list[str], page: dict | None) -> list[dict]:
    """这次新画、改了去向的箭头，逐条给界面核对（`drawlinks.check`）。"""
    # drawlinks 只在端点名字中处理下划线。公式、下标和文献标识中的下划线照原文保留。
    lines = [v.replace("\n", " ") for v in listed if isinstance(v, str) and v.strip()]
    if not lines:
        return []
    at = draft.index(">") + 1
    text, names = svgdraw.tidy(
        f"{draft[:at]}<desc>{escape(chr(10).join(lines))}</desc>{draft[at:]}", page
    )

    def land(part: str) -> list[dict]:
        try:
            root, leaves, defs = _parse(part)
            out: list[dict] = []
            for leaf in leaves:
                headed = any(leaf.heads.values())
                got = _one(leaf, root, defs, page) if headed else None
                out += [got] if got else _import([leaf], root, defs, page)
            return out
        except svgdraw.SvgDrawError:
            return []

    return drawlinks.check(text, names, land, shown=True)
