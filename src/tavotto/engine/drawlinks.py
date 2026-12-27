"""关系清单与落在画布上的连线逐条对照（ADR 0223）。

`<desc>` 里的 `1 | 从 -> 到 | 是什么` 对应 `data-link='1'`。没有指定其它关系时仍用原来的单向语义。
只报告能从毫米坐标、组名和端点量出的矛盾。证据是否支持这条关系由作者和审图模型判断。
"""

from __future__ import annotations

import math
import re
from typing import NamedTuple
from xml.etree import ElementTree as ET

from ..rendercore import svgimport
from . import drawclean, drawterminals

MAX_LINKS = 40
#: 连线的端点离它该挨着的东西超过这么多才说
FAR_MM = 12.0
#: 方向反了：两端都要差出这么多才算
SURE_MM = 1.0
OUTSIDE = ("", "-", "—", "–")

SVG_NS = "http://www.w3.org/2000/svg"
_NUMBER = re.compile(r"\d+")
# 长记号优先。半角连字符、短横线常出现在化合物名中，不能认成关系。
_OPERATOR = re.compile(r"<->|<=>|->|=>|→|⟶|⇌|↔|⇄|⇆|⊣")
_BOTH = ("↔", "⇌")
_SYMBOL = {"<->": "↔", "<=>": "↔", "⇌": "⇌", "↔": "↔", "⇄": "↔", "⇆": "↔", "⊣": "⊣", "—": "—"}


class _Issue(NamedTuple):
    code: str
    message: str


def _tag(el) -> str:
    return el.tag.rpartition("}")[2] if isinstance(el.tag, str) else ""


def _same(name: str) -> str:
    # 画布会把下划线显示成空格。保留大小写，Co 和 CO 可能是两个实体。
    return re.sub(r"[_\s]+", " ", name).strip()


def _numbers(value: str):
    for match in _NUMBER.finditer(value):
        # 清单和标注用同一范围。超长数字不截断成另一个编号，也不交给 int。
        if len(match.group()) <= 9:
            yield int(match.group())


def _relation(pair: str) -> tuple[str, str, str] | None:
    parts = _OPERATOR.findall(pair)
    if len(parts) > 1:
        return None
    if parts:
        op = parts[0]
    elif pair.count("—") == 1:
        op = "—"
    else:
        return None
    left, _, right = pair.partition(op)
    left, right = left.strip(), right.strip()
    # 认到明确记号以后，名字里的长横只是名字（电子—空穴对、Michaelis—Menten）。
    if left in OUTSIDE and right in OUTSIDE:
        return None
    return left, right, _SYMBOL.get(op, "→")


def _listed(root) -> list[dict]:
    desc = next((c for c in root if _tag(c) == "desc"), None)
    if desc is None:
        return []
    seen: set[int] = set()
    out: list[dict] = []
    # 只有接着另一条编号记录时分号才分行。「研究中相关；未证明因果」是一整句。
    for line in re.split(r"[\r\n]|[;；](?=[ \t]*\d+[ \t]*[|｜])", "".join(desc.itertext())):
        parts = [p.strip() for p in re.split(r"[|｜]", line, maxsplit=2)]
        if len(parts) < 2 or (n := next(_numbers(parts[0]), None)) is None or n in seen:
            continue
        if (relation := _relation(parts[1])) is None:
            continue
        left, right, symbol = relation
        # 条件、否定和出处经常在句末，不在说明中间截断。
        what = parts[2] if len(parts) == 3 else ""
        link = {"n": n, "from": left, "to": right, "what": what}
        if symbol != "→":  # 旧的单向清单保持原来的回包
            link["symbol"] = symbol
        out.append(link)
        seen.add(n)
        if len(out) == MAX_LINKS:
            break
    return out


class _Drawing:
    """按名字、按 `data-link` 单独落图。只在这一次量图期间复用，不跨图、页面或编辑轮次。"""

    def __init__(self, root: ET.Element, names: dict[str, str], land, *, fragments=True):
        self.root = root
        if fragments:
            for e in root.iter():
                e.tag = _tag(e) or e.tag
        self.up = {c: p for p in root.iter() for c in p}
        self.defs = [e for e in root.iter() if _tag(e) == "defs"]
        self.land = land
        hidden = self.hidden = {e for d in self.defs for e in d.iter()}
        self.ids = {e.get("id"): e for e in root.iter() if e.get("id")}
        self.named: dict[str, list] = {}
        self.linked: dict[int, list] = {}
        self._objects: dict[ET.Element, list[dict]] = {}
        self._boxes: dict[str, dict | None] = {}
        for e in root.iter():
            if e in hidden:
                continue
            for i in {e.get("id"), self._target(e)} - {None}:
                self.named.setdefault(_same(names.get(i, i)), []).append(e)
            for n in set(_numbers(e.get("data-link") or "")):
                self.linked.setdefault(n, []).append(e)

    def selected(self, links):
        """只取清单涉及的实体和连线。共享端点、多个序号、嵌套元素都用同一次转换。"""
        for link in links:
            yield from self.linked.get(link["n"], ())
            for k in ("from", "to"):
                if link[k] not in OUTSIDE:
                    # 和 `_judge` 用同一套认名规则，否则只差大小写的端点取不到实物、量不出方向
                    yield from self.named.get(self.key(link[k]), ())

    def collect(self, got: dict, measure) -> None:
        for element, (start, end) in got["spans"].items():
            self._objects[element] = measure(got["objects"][start:end]) if start < end else []

    @staticmethod
    def _target(e) -> str | None:
        if _tag(e) != "use":
            return None
        ref = next((v for k, v in e.attrib.items() if k.rpartition("}")[2] == "href"), "")
        return ref.lstrip("#") or None

    def _borrowed(self, el: ET.Element) -> list[ET.Element]:
        """`<use>` 引到 `defs` 之外的东西：单拎 `el` 落图会画不出来，把引到的元素一并带上。"""
        have = set(el.iter())
        out, todo = [], [el, *self.defs]
        while todo:
            for e in todo.pop().iter():
                target = self.ids.get(self._target(e))
                if target is None or target in have or target in self.hidden:
                    continue
                inside = set(target.iter())
                if el not in inside:
                    have |= inside
                    out.append(target)
                    todo.append(target)
        return out

    def objects(self, el: ET.Element) -> list[dict]:
        if el not in self._objects:
            inner = at = el
            extra = ET.Element("defs")
            extra.extend(self._borrowed(el))
            while (at := self.up.get(at)) is not None:
                shell = ET.Element(at.tag, at.attrib)
                if at is self.root:
                    shell.set("xmlns", SVG_NS)
                    # `el` 里自带的 `<defs>` 不能再抄一份：id 重复会让整段读不进来。
                    nested = {e for d in self.defs for e in d.iter() if e is not d}
                    own = set(el.iter()) | nested
                    shell.extend(d for d in self.defs if d not in own)
                    if len(extra):
                        shell.append(extra)
                shell.append(inner)
                inner = shell
            self._objects[el] = self.land(ET.tostring(inner, encoding="unicode"))
        return self._objects[el]

    def key(self, name: str) -> str | None:
        """图上的哪个名字。先逐字对；对不上、且忽略大小写后只有一个时才认它（Co 与 CO 同在时仍分得开）。"""
        key = _same(name)
        if key in self.named:
            return key
        near = [k for k in self.named if k.casefold() == key.casefold()]
        return near[0] if len(near) == 1 else None

    def bounds(self, key: str) -> dict | None:
        if key not in self._boxes:
            self._boxes[key] = _boxes([o for el in self.named[key] for o in self.objects(el)])
        return self._boxes[key]

    def highlights(self, n: int) -> list[list[float]]:
        out = []
        for el in self.linked.get(n, ()):
            objs = [o for o in self.objects(el) if o.get("type") != "text"]
            if not objs:
                continue
            x, y = min(o["x"] for o in objs), min(o["y"] for o in objs)
            w = max(o["x"] + o["w"] for o in objs) - x
            h = max(o["y"] + o["h"] for o in objs) - y
            out.append([round(v, 2) for v in (x, y, w, h)])
        return out


def _gap(p: tuple, boxes: list[tuple]) -> float:
    return min(
        math.hypot(max(b[0] - p[0], 0, p[0] - b[2]), max(b[1] - p[1], 0, p[1] - b[3]))
        for b in boxes
    )


def _boxes(objs: list[dict]) -> dict | None:
    """`all` 连名字一起，`body` 只有实物。只有名字加括线、引线时说不准，回 None。"""

    def solid(o: dict) -> bool:
        closed = o.get("type") == "path" and all(s.get("closed") for s in o["subpaths"])
        return (
            o.get("type") == "shape"
            or closed
            or (bool(o.get("fill")) and not drawclean.line_texture(o))
        )

    drawn = [o for o in objs if o.get("type") != "text"]
    body = [o for o in drawn if solid(o)] if drawn else objs
    if not body:
        return None
    return {
        k: [(o["x"], o["y"], o["x"] + o["w"], o["y"] + o["h"]) for o in some]
        for k, some in (("all", objs), ("body", body))
    }


def _mismatch(symbol: str, marks: drawterminals.Terminals) -> _Issue | None:
    """先核对端点的种类，方向、远近另量。分段画的光杆不算额外的箭头。

    认出来的多余标记是确定的矛盾，旁边有认不准的东西也照报；只有「缺了什么」要全部认得准才说。"""
    if symbol == "—" and (marks.double or marks.stopped or marks.directed):
        return _Issue("terminal", "清单列的是无向关系，连线却有方向标记")
    if symbol == "⊣" and (marks.directed or marks.double):
        return _Issue("terminal", "清单列的是 ⊣，请核对受作用一端的横线")
    if symbol == "→" and (marks.double or marks.stopped):
        return _Issue("terminal", "清单列的是单向箭头，图上的端点标记不同")
    if not marks.certain or symbol == "—":
        return None
    if symbol == "⊣":
        if not marks.stopped:
            return _Issue("terminal", "清单列的是 ⊣，请核对受作用一端的横线")
    elif symbol in _BOTH:
        if marks.stopped or (not marks.double and len(marks.directed) < 2):
            return _Issue("terminal", "清单列的是双向关系，请核对有没有两个相反的箭头")
    elif not marks.directed:
        return _Issue("headless", "这条线没有箭头头，看不出方向")
    return None


def _one_sided(tail: tuple, tip: tuple, ends: dict) -> bool:
    """两端落在同一个实物框内，另一端的距离却与清单相反。

    液体包住孔口、局部画在大剖面里时经常如此。不能从大框证明方向错误，
    但要把另一侧的相反证据留给审图。多个分散的对象不合成一个大框。
    """
    if len(ends) != 2:
        return False

    def inside(region, other, near, far):
        return any(
            x <= min(tail[0], tip[0])
            and max(tail[0], tip[0]) <= right
            and y <= min(tail[1], tip[1])
            and max(tail[1], tip[1]) <= bottom
            for x, y, right, bottom in ends[region]["body"]
        ) and _gap(far, ends[other]["body"]) + SURE_MM < _gap(near, ends[other]["body"])

    return inside("from", "to", tip, tail) or inside("to", "from", tail, tip)


def _opposed(arrows: list[drawterminals.Line], ends: dict) -> bool:
    """单向清单下同时有去程和回程。仅采信各自都走完两端的有向线。

    分两段给文字让路、折返绕开障碍物、回路、自环或叠在同一物体里的局部机制，
    都不能单凭两支箭的夹角判断。两侧都要靠近各自的实物，并且各有明确距离差。
    """
    if len(arrows) < 2 or len(ends) != 2:
        return False
    source, target = ends["from"]["body"], ends["to"]["body"]
    forward = backward = False
    for tail, tip in arrows:
        a, b = _gap(tail, source), _gap(tip, source)
        c, d = _gap(tail, target), _gap(tip, target)
        if max(a, d) <= FAR_MM and a + SURE_MM < b and d + SURE_MM < c:
            forward = True
        if max(b, c) <= FAR_MM and b + SURE_MM < a and c + SURE_MM < d:
            backward = True
        if forward and backward:
            return True
    return False


def _judge(link: dict, d: _Drawing) -> _Issue | None:
    symbol = link.get("symbol", "→")
    els = d.linked.get(link["n"])
    if not els or not any(_tag(c) not in ("g", "title", "desc") for el in els for c in el.iter()):
        noun = "箭头" if symbol == "→" else "连线"
        return _Issue("missing", f"图上没有对应的{noun}（没有哪条线写了 data-link='{link['n']}'）")
    ends, known, found = {}, True, {}
    for k in ("from", "to"):
        if link[k] in OUTSIDE:
            continue
        if (key := d.key(link[k])) is None:
            return _Issue("missing", f"图上没有叫「{link[k]}」的东西（要和 g 的 id 一致）")
        found[k] = key
        if (boxes := d.bounds(key)) is None:
            known = False
        else:
            ends[k] = boxes
    parts = [o for el in els for o in d.objects(el)]
    if not parts:
        return _Issue("missing", f"标着 data-link='{link['n']}' 的元素没有画出连线")
    marks = drawterminals.measure(parts)
    if issue := _mismatch(symbol, marks):
        return issue
    if found.get("from") == found.get("to") or not ends:
        return None

    def turned(tail, tip) -> bool:
        def nearer(p, q, k) -> bool:
            return k not in ends or _gap(p, ends[k]["body"]) + SURE_MM < _gap(q, ends[k]["body"])

        return nearer(tip, tail, "from") and nearer(tail, tip, "to")

    uncertain = False

    def against(tail, tip) -> bool:
        """这一支确定是反着画的（旁边另有画对的也算）：尖顶着来源，整支的起点在目标那边。"""
        tails = drawterminals.origins(tail, tip, marks.plain)
        if not all(turned(t, tip) for t in tails):
            return False
        if "from" in ends and _gap(tip, ends["from"]["all"]) > FAR_MM:
            return False
        return "to" not in ends or any(_gap(t, ends["to"]["all"]) <= FAR_MM for t in tails)

    if symbol in _BOTH or symbol == "—":
        if not marks.certain:
            return None
        arrows = marks.directed
        if (
            symbol in _BOTH
            and known
            and not marks.double
            and arrows
            and (all(turned(t, p) for t, p in arrows) or all(turned(p, t) for t, p in arrows))
        ):
            return _Issue("terminal", "清单列的是双向关系，箭头却指向同一端")
        points = (
            marks.points
            if symbol == "—"
            else ([p for pair in marks.double for p in pair] + [p for _, p in arrows])
        )
        checks = [("to", points, "连线端点"), ("from", points, "连线端点")]
    else:
        arrows = marks.stopped if symbol == "⊣" else marks.directed
        if not arrows:
            return None
        if known and (all(turned(*a) for a in arrows) or any(against(*a) for a in arrows)):
            return _Issue("reversed", "端横线画反了" if symbol == "⊣" else "箭头画反了")
        if known and len(arrows) == 1:
            uncertain = _one_sided(*arrows[0], ends)
        if symbol == "→" and known and marks.certain and _opposed(arrows, ends):
            return _Issue(
                "terminal", "清单列的是单向关系，两端却有方向相反的箭头，请核对去程和回程"
            )
        # 中间可能断开给文字让位，尾端只要有一段挨着就算。
        tip, tail = ("端横线", "连线的尾") if symbol == "⊣" else ("箭头的尖", "箭头的尾")
        checks = [("to", [a[1] for a in arrows], tip), ("from", marks.points, tail)]
    for k, at, said in checks:
        if k in ends and at and (far := min(_gap(p, ends[k]["all"]) for p in at)) > FAR_MM:
            return _Issue("far", f"{said}离「{link[k]}」还有 {far:.0f} mm")
    if uncertain:
        return _Issue("overlap", "两端都在同一外框里，另一对象更靠近相反的一端，请核对重叠处的方向")
    return None


def check(
    text: str, names: dict[str, str], land, *, shown: bool = False, measure=None
) -> list[dict]:
    """整稿一次读取、一次按范围落图。续画带原生箭头的内部写法，仍由续画入口逐条读回。"""
    try:
        root = ET.fromstring(text)
    except ET.ParseError:
        return []
    links = _listed(root)
    if not links:
        return []
    if measure is None:
        d = _Drawing(root, names, land)
    else:

        def choose(tree):
            nonlocal d
            d = _Drawing(tree, names, land, fragments=False)
            return d.selected(links)

        try:
            got = svgimport.import_svg(text, select=choose)
        except svgimport.SvgImportError:
            return []
        if "spans" not in got:
            return []
        d.collect(got, measure)

    def end(name: str) -> str:
        return "" if name in OUTSIDE else re.sub(r"_+", " ", name).strip()

    out = []
    for link in links:
        issue = _judge(link, d)
        if shown:
            out.append(
                {
                    **link,
                    "from": end(link["from"]),
                    "to": end(link["to"]),
                    "issue": issue.code if issue else None,
                    "boxes": d.highlights(link["n"]),
                }
            )
        else:
            out.append({**link, "problem": issue.message if issue else None})
    return out


def still_drawn(text: str, numbers: set[int]) -> bool:
    """图上还有没有线带着这些编号。清单里删掉一条，对应的标记也得一起拿掉，否则错线留着、却没人再核它。"""
    return any(
        numbers & set(_numbers(e.get("data-link") or "")) for e in ET.fromstring(text).iter()
    )


def traces(text: str, measure) -> tuple[list[drawterminals.Trace], dict[int, list]]:
    """整张图上看得见的东西，以及各编号的线上都有哪些。按落地后的几何认，不看写法。

    各编号的线在整稿里按范围取（和 `check(measure=…)` 同一种落法）：单拎一段落图时，引用写在
    `defs` 之外的 `<use>` 什么都画不出来，那条线就认不出了。整图另导一次，带 `select` 的只落所选。"""

    def choose(tree):
        nonlocal d
        d = _Drawing(tree, {}, None, fragments=False)
        return [el for els in d.linked.values() for el in els]

    d = None
    try:
        got = svgimport.import_svg(text, select=choose)
        whole = svgimport.import_svg(text)["objects"]
    except svgimport.SvgImportError:
        return [], {}
    if "spans" not in got:
        return [], {}
    d.collect(got, measure)

    def seen(objects):
        return [t for o in objects if (t := drawterminals.trace(o))]

    by_number = {n: seen(o for el in els for o in d.objects(el)) for n, els in d.linked.items()}
    return seen(measure(whole)), by_number


def rejected_line_hidden(before, after, listed: set[int], votes: dict[int, bool]) -> bool:
    """被判不对的那一条，它原来的线还画在图上，却没人再核它，或并进了判为正确的编号。

    `before` / `after` 是改稿前后的 `traces`，`listed` 是改后清单里的编号。线删掉重画的不算。
    """
    whole, now = after
    for n, ok in votes.items():
        if ok:
            continue
        for line in before[1].get(n, ()):
            if not any(line.same(t) for t in whole):
                continue
            owners = {k for k in listed if any(line.same(t) for t in now.get(k, ()))}
            had = {k for k, some in before[1].items() if any(line.same(t) for t in some)}
            if not owners or any(votes.get(k) is True for k in owners - had):
                return True
    return False


def said(link: dict) -> str:
    ends = [link[k] if link[k] not in OUTSIDE else "图外" for k in ("from", "to")]
    return f"{link['n']}. {ends[0]} {link.get('symbol', '→')} {ends[1]}" + (
        f"：{link['what']}" if link["what"] else ""
    )


def problems(links: list[dict]) -> list[str]:
    return [f"关系 {said(k)}——{k['problem']}" for k in links if k["problem"]]


def verdicts(links: list[dict], answers: object) -> dict[int, bool] | None:
    """审图模型对原清单各编号的判定；没有逐条答全时是 None。

    只看原清单里核对的编号：补充的新编号、超出核对范围的编号忽略不计。编号写成数字字符串照认。
    判为正确可以不写 `why`；判为不对必须写，否则算漏答。
    """
    listed = {k["n"] for k in links}
    if not listed:
        return {}
    if not isinstance(answers, list):
        return None
    out: dict[int, bool] = {}
    for item in answers:
        if not isinstance(item, dict):
            return None
        n, ok, why = item.get("n"), item.get("ok"), item.get("why")
        if isinstance(n, str) and _NUMBER.fullmatch(n.strip()) and len(n.strip()) <= 9:
            n = int(n)
        if type(n) is not int or n not in listed:
            continue
        said_why = isinstance(why, str) and bool(why.strip())
        if n in out or not isinstance(ok, bool) or not (ok or said_why):
            return None
        out[n] = ok
    return out if out.keys() == listed else None


def _claim(link: dict) -> tuple[str, str, str, str]:
    return (
        _same(link["from"]),
        link.get("symbol", "→"),
        _same(link["to"]),
        " ".join(link["what"].split()),
    )


def _broken(link: dict) -> bool:
    """图上确定的毛病。`far` 只是几何距离的轻微疑点，不为它推翻整稿。"""
    return link.get("issue") not in (None, "far")


def worse(was: list[dict], now: list[dict], votes: dict[int, bool] | None = None) -> bool:
    """只用于自动看图修正，不限制作者手动续改。两边都要带 `issue` 码（`check(..., shown=True)`）。

    原有关系默认不许丢，也不许新增缺失、缺头、反向、端点不符；距离疑点不算。
    模型刚判定正确的关系还要保留两端、语义和说明。只有它对某个编号明确回了 `ok=false` 并写了理由，
    这一轮才可以删掉或改写那一条（两条合并成一条时，被合并的编号都要如此）。
    """
    if not was:
        return False
    votes = votes or {}
    old = {k["n"]: k for k in was}
    new = {k["n"]: k for k in now}
    if any(votes.get(n) is not False for n in old.keys() - new.keys()):
        return True
    for n, link in new.items():
        original = old.get(n)
        if _broken(link) and not (original and _broken(original)):
            return True
        if votes.get(n) is True and original and _claim(original) != _claim(link):
            return True
    return False
