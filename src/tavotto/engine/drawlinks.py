"""从零画的整张图：「谁作用于谁」逐条对照（ADR 0223 修订 2026-12-24）。

模型动笔前把要讲的关系写在 SVG 开头的 `<desc>` 里，一行一条 `1 | 从 -> 到 | 是什么`，画那条关系的箭头带 `data-link='1'`。
这里按**落到画布后的位置**逐条量：有没有画、有没有箭头头、方向反没反、指没指到。关系本身对不对由模型在看图修正时逐条答，
程序不判断；量不准的不说。纯函数，坐标是页面毫米。"""

from __future__ import annotations

import math
import re
from xml.etree import ElementTree as ET

#: 一份清单最多看多少条
MAX_LINKS = 40
#: 箭头的尖 / 尾离它该挨着的东西超过这么多才说
FAR_MM = 12.0
#: 方向反了：两端都要差出这么多才算
SURE_MM = 1.0
#: 从图外来、到图外去
OUTSIDE = ("", "-", "—", "–")

SVG_NS = "http://www.w3.org/2000/svg"
_NUMBER = re.compile(r"\d+")
_ARROW = re.compile(r"\s*(?:->|→|⟶|=>)\s*")


def _tag(el) -> str:
    return el.tag.rpartition("}")[2] if isinstance(el.tag, str) else ""


def _same(name: str) -> str:
    return re.sub(r"[_\s]+", " ", name).strip().casefold()


def _listed(root) -> list[dict]:
    """`<desc>` 里的清单；写得不成样子的行跳过。"""
    desc = next((c for c in root if _tag(c) == "desc"), None)
    out: list[dict] = []
    for line in re.split(r"[\n;；]", "".join(desc.itertext()) if desc is not None else ""):
        parts = [p.strip() for p in re.split(r"[|｜]", line)]
        if len(parts) < 2 or not (n := _NUMBER.search(parts[0])):
            continue
        ends = _ARROW.split(parts[1])
        if len(ends) != 2 or any(k["n"] == int(n.group()) for k in out):
            continue
        said = " | ".join(p for p in parts[2:] if p)[:80]
        out.append({"n": int(n.group()), "from": ends[0].strip(), "to": ends[1].strip(), "what": said})  # fmt: skip
    return out[:MAX_LINKS]


class _Drawing:
    """按名字、按 `data-link` 单独取出一部分，换成画布对象（位置与整张图里相同）。"""

    def __init__(self, text: str, names: dict[str, str], land):
        self.root = ET.fromstring(text)
        for e in self.root.iter():  # 去掉命名空间，写回去时才是 `<svg>` 而不是 `<ns0:svg>`
            e.tag = _tag(e) or e.tag
        self.up = {c: p for p in self.root.iter() for c in p}
        self.defs = [e for e in self.root.iter() if _tag(e) == "defs"]
        self.land = land
        hidden = {e for d in self.defs for e in d.iter()}
        self.named: dict[str, list] = {}
        self.linked: dict[int, list] = {}
        for e in self.root.iter():
            if e in hidden:
                continue
            for i in {e.get("id"), self._target(e)} - {None}:
                self.named.setdefault(_same(names.get(i, i)), []).append(e)
            for n in _NUMBER.findall(e.get("data-link") or ""):
                self.linked.setdefault(int(n), []).append(e)

    @staticmethod
    def _target(e) -> str | None:
        if _tag(e) != "use":
            return None
        ref = next((v for k, v in e.attrib.items() if k.rpartition("}")[2] == "href"), "")
        return ref.lstrip("#") or None

    def objects(self, els: list) -> list[dict]:
        out: list[dict] = []
        for e in els:
            chain, at = [], e
            while (at := self.up.get(at)) is not None:
                chain.append(at)
            inner = e
            for parent in chain:
                shell = ET.Element(parent.tag, parent.attrib)
                if parent is self.root:
                    shell.set("xmlns", SVG_NS)
                    shell.extend(self.defs)
                shell.append(inner)
                inner = shell
            out += self.land(ET.tostring(inner, encoding="unicode"))
        return out


def _gap(p: tuple, boxes: list[tuple]) -> float:
    return min(
        math.hypot(max(b[0] - p[0], 0, p[0] - b[2]), max(b[1] - p[1], 0, p[1] - b[3]))
        for b in boxes
    )


def _boxes(objs: list[dict]) -> dict | None:
    """一样东西占的地方：`all` 连名字一起（箭头常从名字旁边出发），`body` 只有实物。

    只有名字加括线、引线的（给一段区域起的名字）说不准它在哪，回 None。"""

    def solid(o: dict) -> bool:
        closed = o.get("type") == "path" and all(s.get("closed") for s in o["subpaths"])
        return o.get("type") == "shape" or closed or bool(o.get("fill"))

    drawn = [o for o in objs if o.get("type") != "text"]
    body = [o for o in drawn if solid(o)] if drawn else objs
    if not body:
        return None
    return {
        k: [(o["x"], o["y"], o["x"] + o["w"], o["y"] + o["h"]) for o in some]
        for k, some in (("all", objs), ("body", body))
    }


def _judge(link: dict, d: _Drawing, arrows_of) -> str | None:
    """这一条有什么量得准的毛病；没有 = None。"""
    els = d.linked.get(link["n"])
    if not els:
        return f"图上没有对应的箭头（没有哪个箭头写了 data-link='{link['n']}'）"
    ends, known = {}, True  # `known`：两头的位置都说得准（图外的那头不算）
    for k in ("from", "to"):
        if link[k] in OUTSIDE:
            continue
        found = d.named.get(_same(link[k]))
        if not found:
            return f"图上没有叫「{link[k]}」的东西（要和 g 的 id 一致）"
        if (boxes := _boxes(d.objects(found))) is None:
            known = False
        else:
            ends[k] = boxes
    arrows, ends_of_lines, sure = arrows_of(d.objects(els))
    if not arrows:
        return "这条线没有箭头头，看不出方向" if sure else None
    if link["from"] == link["to"] or not ends:
        return None

    def turned(tail, tip) -> bool:
        def nearer(p, q, k) -> bool:
            return k not in ends or _gap(p, ends[k]["body"]) + SURE_MM < _gap(q, ends[k]["body"])

        return nearer(tip, tail, "from") and nearer(tail, tip, "to")

    if known and all(turned(*a) for a in arrows):
        return "箭头画反了"
    # 尾：一条线可以断成几段画（中间让开标签），哪一段的端点挨着都算
    for k, at, said in (("to", [a[1] for a in arrows], "箭头的尖"), ("from", ends_of_lines, "箭头的尾")):  # fmt: skip
        if k in ends and (far := min(_gap(p, ends[k]["all"]) for p in at)) > FAR_MM:
            return f"{said}离「{link[k]}」还有 {far:.0f} mm"
    return None


def check(text: str, names: dict[str, str], land, arrows_of) -> list[dict]:
    """→ 每条关系 `{n, from, to, what, problem}`（`problem` 为 None = 量不出毛病）；没有清单 = 空。

    `text` / `names` 是 `svgdraw.tidy` 的回值；`land(一段 SVG)` → 画布对象；
    `arrows_of(对象)` → `([(尾, 尖), …], 所有线的端点, 确定没有箭头头)`，两头都有头的不分方向、不列。"""
    try:
        d = _Drawing(text, names, land)
    except ET.ParseError:
        return []
    return [{**k, "problem": _judge(k, d, arrows_of)} for k in _listed(d.root)]


#: 毛病的话 → 界面用的稳定码（界面按码翻译，不显示给模型看的原文）
_ISSUES = (("没有叫", "missing"), ("没有对应", "missing"), ("没有箭头头", "headless"), ("反了", "reversed"), ("还有", "far"))  # fmt: skip


def shown(text: str, names: dict[str, str], land, links: list[dict]) -> list[dict]:
    """给界面逐条核对用：`{n, from, to, what, issue, boxes}`。图外的那一头是空串；`boxes` 是箭头占的地方（页面毫米 `[x, y, w, h]`）。"""
    d = _Drawing(text, names, land)

    def box(el) -> list[float] | None:
        objs = [o for o in d.objects([el]) if o.get("type") != "text"]
        if not objs:
            return None
        x, y = min(o["x"] for o in objs), min(o["y"] for o in objs)
        return [
            round(v, 2)
            for v in (
                x,
                y,
                max(o["x"] + o["w"] for o in objs) - x,
                max(o["y"] + o["h"] for o in objs) - y,
            )
        ]

    def end(name: str) -> str:
        return "" if name in OUTSIDE else re.sub(r"_+", " ", name).strip()

    return [
        {
            "n": k["n"],
            "from": end(k["from"]),
            "to": end(k["to"]),
            "what": k["what"],
            "issue": next((c for w, c in _ISSUES if w in (k["problem"] or "")), None),
            "boxes": [b for el in d.linked.get(k["n"], []) if (b := box(el))],
        }
        for k in links
    ]


def said(link: dict) -> str:
    ends = [link[k] if link[k] not in OUTSIDE else "图外" for k in ("from", "to")]
    return f"{link['n']}. {ends[0]} → {ends[1]}" + (f"：{link['what']}" if link["what"] else "")


def problems(links: list[dict]) -> list[str]:
    return [f"关系 {said(k)}——{k['problem']}" for k in links if k["problem"]]
