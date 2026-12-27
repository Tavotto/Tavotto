"""两段文字的字形有没有真的碰到（ADR 0199「排完才出现的重叠」的复核）。

`interference.detect` 按布局框判：框上下带着留白，子图缩小后序号「(a)」的框会擦到左上角刻度「1」的框，字形却没压着。
这里读**同一次渲染**的画布 SVG（`svg.fonttype = path`，文字就是字形轮廓），按轮廓比。只用标准库，Flask 进程直接用。

只能否决、不能新增，而且只在认得准时否决。下面任何一条都回 None，调用方照布局框那个结论：
SVG 读不到 / 解析不了；文字留成 `<text>`；组里有量不全的墨迹（描边、阴影这类 path effects，图片，没有定义的字形）；
找不到这段文字自己的字形；字形不在 manifest 的框里（SVG 与 manifest 不是同一次渲染）。
文字自带的无边底框、分式线、根号线算进墨迹。
"""

from __future__ import annotations

import math
import re
from pathlib import Path
from xml.etree import ElementTree

#: 复核得了的角色；图例按整块判，不看里面的字
ROLES = frozenset({"title", "axis_label", "ticklabel", "text"})
#: 字形最多超出布局框这么多（mm）：斜体、重音会略微出框
SLACK_MM = 0.3
#: 笔画只擦到这么深以内（mm，两段墨迹外沿互相咬进的较小边；约是 7 pt 数字高度的五分之一）不算压住：
#: 同一种写法图宽差几毫米，就会在「差一丝」与「擦到一丝」之间来回，不能因此多排几行
GRAZE_MM = 0.4
_SVG = "{http://www.w3.org/2000/svg}"
_HREF = "{http://www.w3.org/1999/xlink}href"
_TOKEN = re.compile(r"[MLQCZz]|[-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?")
_TRANSFORM = re.compile(r"(\w+)\(([^)]*)\)")
_STROKE = re.compile(r"(?:^|;)\s*stroke\s*:\s*(?!none)")
_IDENTITY = (1.0, 0.0, 0.0, 1.0, 0.0, 0.0)

Affine = tuple[float, float, float, float, float, float]
Loop = list[tuple[float, float]]


def _mul(m: Affine, n: Affine) -> Affine:
    a, b, c, d, e, f = m
    g, h, i, j, k, o = n
    return (a * g + c * h, b * g + d * h, a * i + c * j, b * i + d * j, a * k + c * o + e, b * k + d * o + f)  # fmt: skip


def _affine(text: str | None) -> Affine:
    out = _IDENTITY
    for name, args in _TRANSFORM.findall(text or ""):
        v = [float(x) for x in re.split(r"[\s,]+", args.strip())]
        if name == "matrix":
            step = tuple(v)
        elif name == "translate":
            step = (1.0, 0.0, 0.0, 1.0, v[0], v[1] if len(v) > 1 else 0.0)
        elif name == "scale":
            step = (v[0], 0.0, 0.0, v[1] if len(v) > 1 else v[0], 0.0, 0.0)
        elif name == "rotate" and len(v) == 1:
            t = math.radians(v[0])
            step = (math.cos(t), math.sin(t), -math.sin(t), math.cos(t), 0.0, 0.0)
        else:
            raise ValueError(name)
        out = _mul(out, step)
    return out


def _along(pts: list, t: float) -> tuple[float, float]:
    """贝塞尔曲线（控制点 2–4 个）在 `t` 处的点。"""
    while len(pts) > 1:
        pts = [
            (x0 + (x1 - x0) * t, y0 + (y1 - y0) * t)
            for (x0, y0), (x1, y1) in zip(pts, pts[1:], strict=False)
        ]
    return pts[0]


#: 路径命令 → （控制点个数, 取几段）；字形很小，这几段足够
_CURVES = {"M": (1, 1), "L": (1, 1), "Q": (2, 4), "C": (3, 6)}


def _loops(d: str, m: Affine) -> list[Loop]:
    """路径 → 若干折线环。"""
    a, b, c, dd, e, f = m
    out: list[Loop] = []
    pos = (0.0, 0.0)
    tokens = _TOKEN.findall(d)
    i, op = 0, ""
    while i < len(tokens):
        if tokens[i].isalpha():
            op = tokens[i].upper()
            i += 1
            if op == "Z":
                continue
        count, steps = _CURVES[op]
        nums = [float(x) for x in tokens[i : i + 2 * count]]
        i += 2 * count
        pts = [pos, *zip(nums[::2], nums[1::2], strict=True)]
        if op == "M":
            out.append([])
        for k in range(1, steps + 1):
            x, y = _along(pts, k / steps)
            out[-1].append((a * x + c * y + e, b * x + dd * y + f))
        pos = pts[-1]
    return [loop for loop in out if len(loop) > 1]


def _bounds(loops: list[Loop]) -> tuple[float, float, float, float]:
    xs = [x for loop in loops for x, _ in loop]
    ys = [y for loop in loops for _, y in loop]
    return min(xs), min(ys), max(xs), max(ys)


class PageText:
    """一张画布 SVG 里的全部文字字形（mm，y 向下）。"""

    def __init__(self, svg: str, size_mm: list):
        keep = ElementTree.TreeBuilder(insert_comments=True)  # matplotlib 把原文写在字形前的注释里
        root = ElementTree.fromstring(svg, parser=ElementTree.XMLParser(target=keep))
        view = [float(v) for v in root.get("viewBox", "").split()]
        self.size = (float(size_mm[0]), float(size_mm[1]))
        page = (self.size[0] / view[2], 0.0, 0.0, self.size[1] / view[3], 0.0, 0.0)
        self._defs = {p.get("id"): p for p in root.iter(f"{_SVG}path") if p.get("id")}
        #: 编号 → 字形环；量不全、或同一个编号出现两次的是 None
        self.by_id: dict[str, list[Loop] | None] = {}
        #: 没有自己编号的文字（刻度等，matplotlib 编成 `text_7`）：(原文, 外沿, 字形环或 None)
        self.anonymous: list[tuple[str, tuple | None, list[Loop] | None]] = []
        self._walk(root, page)

    def _walk(self, el, m: Affine) -> None:
        for child in el:
            if child.tag != f"{_SVG}g":
                continue
            inner = _mul(m, _affine(child.get("transform")))
            name = child.get("id") or ""
            if name.startswith("text_"):
                loops, sure = self._ink(child, inner)
                said = [c.text or "" for c in child.iter(ElementTree.Comment)]
                self.anonymous.append(
                    (
                        said[0].strip() if len(said) == 1 else "",
                        _bounds(loops) if loops else None,
                        loops if sure else None,
                    )  # fmt: skip
                )
            elif name and self._has_glyphs(child):
                loops, sure = self._ink(child, inner)
                self.by_id[name] = loops if sure and name not in self.by_id else None
            self._walk(child, inner)

    def _has_glyphs(self, group) -> bool:
        """这一组自己有没有字形（不看下层另有编号的组）。"""
        for child in group:
            if child.tag == f"{_SVG}use" and child.get(_HREF, "")[1:] in self._defs:
                return True
            if child.tag == f"{_SVG}g" and not child.get("id") and self._has_glyphs(child):
                return True
        return False

    def _ink(self, group, m: Affine) -> tuple[list[Loop], bool]:
        """(字形环, 量全了没有)。描边的线宽不在轮廓里，按没量全算。"""
        out: list[Loop] = []
        sure = True
        for child in group:
            if child.tag in (ElementTree.Comment, f"{_SVG}defs"):
                continue
            here = _mul(m, _affine(child.get("transform")))
            if child.tag == f"{_SVG}path":  # 底框、分式线、根号线
                out += _loops(child.get("d", ""), here)
                sure = sure and not _STROKE.search(child.get("style", ""))
            elif child.tag == f"{_SVG}use" and child.get(_HREF, "")[1:] in self._defs:
                glyph = self._defs[child.get(_HREF, "")[1:]]
                out += _loops(glyph.get("d", ""), _mul(here, _affine(glyph.get("transform"))))
            elif child.tag == f"{_SVG}g":
                loops, whole = self._ink(child, here)
                out += loops
                sure = sure and whole
            else:
                sure = False
        return out, sure and bool(out)

    def ink(self, el: dict) -> list[Loop] | None:
        """manifest 里这段文字的字形；认不准回 None。

        只有刻度文字没有自己的编号，才按「原文相同、落在框里」去认；别的文字找不到自己的编号就是量不了
        （比如带描边），不许拿恰好落在它框里的刻度顶替。
        """
        x, y, w, h = (float(v) for v in el["bbox"])
        W, H = self.size
        box = (x * W - SLACK_MM, y * H - SLACK_MM, (x + w) * W + SLACK_MM, (y + h) * H + SLACK_MM)

        def fits(b):
            return b[0] >= box[0] and b[1] >= box[1] and b[2] <= box[2] and b[3] <= box[3]

        if el["gid"] in self.by_id or el.get("role") != "ticklabel":
            loops = self.by_id.get(el["gid"])
            return loops if loops and fits(_bounds(loops)) else None
        near = [
            t for t in self.anonymous
            if t[1] is None or (t[1][0] < box[2] and t[1][2] > box[0] and t[1][1] < box[3] and t[1][3] > box[1])
        ]  # fmt: skip
        if any(loops is None for _said, _b, loops in near):
            return None  # 框边上有一段量不了的，说不定就是它
        text = next(str(e["value"]) for e in el["editable"] if e["prop"] == "text").strip()
        found = [loops for said, b, loops in near if said == text and fits(b)]
        return found[0] if len(found) == 1 else None


def _inside(p: tuple[float, float], loops: list[Loop]) -> bool:
    x, y = p
    hit = False
    for loop in loops:
        for (x0, y0), (x1, y1) in zip(loop, [*loop[1:], loop[0]], strict=True):
            if (y0 > y) != (y1 > y) and x < (x1 - x0) * (y - y0) / (y1 - y0) + x0:
                hit = not hit
    return hit


def _cross(a: list[Loop], b: list[Loop]) -> bool:
    def edges(loops):
        for loop in loops:
            yield from zip(loop, [*loop[1:], loop[0]], strict=True)

    def side(p, q, r):
        return (q[0] - p[0]) * (r[1] - p[1]) - (q[1] - p[1]) * (r[0] - p[0])

    near = list(edges(b))
    for p, q in edges(a):
        lo_x, hi_x = sorted((p[0], q[0]))
        lo_y, hi_y = sorted((p[1], q[1]))
        for r, s in near:
            if max(r[0], s[0]) < lo_x or min(r[0], s[0]) > hi_x:
                continue
            if max(r[1], s[1]) < lo_y or min(r[1], s[1]) > hi_y:
                continue
            if side(p, q, r) * side(p, q, s) <= 0 and side(r, s, p) * side(r, s, q) <= 0:
                return True
    return False


def touching(a: list[Loop], b: list[Loop], graze: float = GRAZE_MM) -> bool:
    """两段字压在一起了没有：轮廓相交（或一个落在另一个的实心里）且咬进超过 `graze`；
    一段的中心在另一段的外沿里也算（字与字穿插，没碰到也读不清）。"""
    ba, bb = _bounds(a), _bounds(b)
    bite = min(min(ba[k + 2], bb[k + 2]) - max(ba[k], bb[k]) for k in (0, 1))
    if bite <= 0:
        return False
    for inner, outer in ((ba, bb), (bb, ba)):
        cx, cy = (inner[0] + inner[2]) / 2, (inner[1] + inner[3]) / 2
        if outer[0] <= cx <= outer[2] and outer[1] <= cy <= outer[3]:
            return True
    if bite <= graze:
        return False
    if any(_inside(loop[0], b) for loop in a) or any(_inside(loop[0], a) for loop in b):
        return True
    return _cross(a, b)


def clear_pairs(
    manifest: dict, svg_path: str | None, pairs: list[tuple], graze: float = GRAZE_MM
) -> set[tuple]:
    """`pairs`（每项两个 gid）里字形确实没压在一起的那些；认不准的不在里面。"""
    els = {e.get("gid"): e for e in manifest.get("elements") or [] if isinstance(e, dict)}
    pairs = [p for p in pairs if len(p) == 2 and all((els.get(g) or {}).get("role") in ROLES for g in p)]  # fmt: skip
    if not pairs or not svg_path:
        return set()
    try:
        page = PageText(Path(svg_path).read_text(encoding="utf-8"), manifest["size_mm"])
        out = set()
        for pair in pairs:
            a, b = (page.ink(els[g]) for g in pair)
            if a and b and a is not b and not touching(a, b, graze):
                out.add(pair)
        return out
    except (
        OSError,
        ValueError,
        KeyError,
        IndexError,
        TypeError,
        StopIteration,
        ElementTree.ParseError,
    ):
        return set()
