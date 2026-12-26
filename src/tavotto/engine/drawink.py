"""在画布毫米上量字的位置、遮挡和严重缺乏对比的地方。只读，不移动对象。

先比外接框，再在文字自身坐标中量线和在页面坐标中量遮挡。斜排的两个长词即使外接框
互相穿过，也未必真的碰在一起。复杂底图的颜色不猜。
"""

from __future__ import annotations

import math
from collections.abc import Iterator
from dataclasses import dataclass
from functools import cached_property

from .. import richtext
from ..rendercore import svgimport
from . import interference, palettecolor, scenecurves, vectorgeom

PT = svgimport.MM_PER_PT
#: 只报基本看不清的同色字。属于审图提示，不是期刊的验收标准。
LOW_CONTRAST = 2.0
#: 产品的审阅提示线，不代表某一家期刊的投稿要求。
SMALL_PT = 5.5
#: 字框左右各给两套排字的细微差别留出的距离
INSET_MM = 0.3
#: 淡线当底纹
FAINT = 0.35

Point = tuple[float, float]
Box = tuple[float, float, float, float]


def _measure(o: dict) -> Iterator[tuple[float, float, float]]:
    """逐段的 (宽、字号、基线偏移)，单位毫米。换行单独作为零字号的段。"""
    from ..rendercore import facade

    size = float(o["sizePt"])
    fam = o.get("fontFamily") or "serif"
    for run in richtext.parse_runs(str(o.get("text") or ""), o.get("textFormat")):
        em, rise = richtext.run_metrics(run.script, size)
        bold = bool(o.get("bold") or run.bold)
        italic = bool(o.get("italic") or run.italic)
        for i, text in enumerate(run.text.split("\n")):
            if i:
                yield 0, 0, 0
            if text:
                width = float(facade.text_width(text, em, bold, italic, fam)) * PT
                yield width, em * PT, rise * PT


def _rows(o: dict) -> Iterator[list[tuple[float, float, float]]]:
    row = []
    for run in _measure(o):
        if run[1]:
            row.append(run)
        else:
            yield row
            row = []
    yield row


def fit(o: dict) -> dict:
    """按实测行宽扩缩文字框。沿排字方向挪中心，使左、中、右对齐基准点保持不动。"""
    width = max(sum(r[0] for r in row) for row in _rows(o)) + 2 * INSET_MM
    align = {"left": 0.0, "center": 0.5, "right": 1.0}[o["align"]]
    x, y = _middle(o)
    distance = (o["w"] - width) * (align - 0.5)
    u, v = _rotate((x + distance, y), (x, y), vectorgeom.rotation_of(o))
    return {**o, "w": width, "x": u - width / 2, "y": v - o["h"] / 2}


def _rotate(p: Point, pivot: Point, deg: float) -> Point:
    return vectorgeom.rotate_about(p, pivot, deg) if deg else p


def _middle(o: dict) -> Point:
    return o["x"] + o["w"] / 2, o["y"] + o["h"] / 2


def _corners(box: Box):
    x, y, u, v = box
    return (x, y), (u, y), (u, v), (x, v)


def _near(a: Box, b: Box) -> bool:
    return a[0] <= b[2] and b[0] <= a[2] and a[1] <= b[3] and b[1] <= a[3]


def _grow(box: Box, r: float) -> Box:
    return box[0] - r, box[1] - r, box[2] + r, box[3] + r


@dataclass
class _Ink:
    local: Box
    pivot: Point
    deg: float

    @cached_property
    def corners(self) -> list[Point]:
        return [_rotate(p, self.pivot, self.deg) for p in _corners(self.local)]

    @cached_property
    def bounds(self) -> Box:
        if not self.deg:
            return self.local
        xs, ys = zip(*self.corners)
        return min(xs), min(ys), max(xs), max(ys)

    @cached_property
    def oriented(self) -> tuple:
        x, y, u, v = self.local
        center = _rotate(((x + u) / 2, (y + v) / 2), self.pivot, self.deg)
        a = math.radians(self.deg)
        return (*center, math.cos(a), math.sin(a), (u - x) / 2, (v - y) / 2)

    def overlaps(self, other: _Ink) -> bool:
        a, b = self.bounds, other.bounds
        if min(a[2], b[2]) - max(a[0], b[0]) <= 0.2 or min(a[3], b[3]) - max(a[1], b[1]) <= 0.2:
            return False
        if self.deg or other.deg:
            return interference._boxes_overlap(self.oriented, other.oriented)  # noqa: SLF001
        return True

    def sees(self, a: Point, b: Point, box: Box) -> bool:
        if self.deg:
            a, b = _rotate(a, self.pivot, -self.deg), _rotate(b, self.pivot, -self.deg)
        return _crosses(a, b, box)


def _ink(o: dict) -> list[_Ink]:
    # 现有版面上的 mathtext 公式另有排版器。不能拿源码的字宽诊断公式遮挡。
    text = str(o.get("text") or "")
    if "$" in text and any(run.math for run in richtext.parse_runs(text, o.get("textFormat"))):
        return []
    size = float(o["sizePt"]) * PT
    baseline = o["y"] + svgimport.BASELINE_EM * size
    pivot, deg = _middle(o), vectorgeom.rotation_of(o)
    align = {"left": 0.0, "center": 0.5, "right": 1.0}.get(o.get("align"), 0)
    out = []
    for row in _rows(o):
        span = sum(r[0] for r in row)
        # 已有文字框可能比字本身宽得多。超出文字框时可能自动折行，不能拿推算的行去报错。
        if span > o["w"] + 0.01:
            return []
        x = o["x"] + INSET_MM + align * (o["w"] - span - 2 * INSET_MM)
        for w, em, rise in row:
            if w > 0:
                top = baseline - rise - 0.72 * em
                out.append(_Ink((x, top, x + w, top + 0.74 * em), pivot, deg))
            x += w
        baseline += size * svgimport.LINE_EM
    return out


def _crosses(a: Point, b: Point, box: Box) -> bool:
    """线段有没有从框里穿过（Liang–Barsky）。"""
    x0, y0 = a
    x1, y1 = b
    if (
        (x0 < box[0] and x1 < box[0])
        or (x0 > box[2] and x1 > box[2])
        or (y0 < box[1] and y1 < box[1])
        or (y0 > box[3] and y1 > box[3])
    ):
        return False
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
    return hi > lo


def _alpha(o: dict, key: str) -> float:
    def value(name):
        return float(o[name]) if o.get(name) is not None else 1.0

    return value("opacity") * value(key)


def _inside_shape(o: dict, point: Point) -> bool:
    mid = _middle(o)
    x, y = _rotate(point, mid, -vectorgeom.rotation_of(o))
    dx, dy = abs(x - mid[0]), abs(y - mid[1])
    w, h = o["w"] / 2, o["h"] / 2
    if w <= 0 or h <= 0 or dx > w or dy > h:
        return False
    if o.get("shape") == "ellipse":
        return (dx / w) ** 2 + (dy / h) ** 2 <= 1
    if o.get("shape") != "rect":
        return False
    r = min(w, h, float(o.get("cornerRadius") or 0))
    return not r or math.hypot(max(0, dx - w + r), max(0, dy - h + r)) <= r


@dataclass
class _Layer:
    index: int
    obj: dict

    @cached_property
    def stroke(self) -> float:
        o = self.obj
        if o.get("stroke") is False or _alpha(o, "strokeOpacity") < FAINT:
            return 0
        return float(o.get("strokePt") or 0) * PT / 2

    @cached_property
    def bounds(self) -> Box:
        x, y, w, h = vectorgeom.rotated_box(self.obj)
        return _grow((x, y, x + w, y + h), self.stroke)

    @cached_property
    def closed(self) -> bool:
        o = self.obj
        return o["type"] == "shape" or (
            o["type"] == "path" and all(s.get("closed") for s in o["subpaths"])
        )

    @cached_property
    def segments(self) -> list[tuple[Point, Point]]:
        o = self.obj
        if o["type"] == "arrow":
            a, b = (
                (o["x"] + o[k]["rx"] * o["w"], o["y"] + o[k]["ry"] * o["h"])
                for k in ("start", "end")
            )
            mid, deg = _middle(o), vectorgeom.rotation_of(o)
            return [(_rotate(a, mid, deg), _rotate(b, mid, deg))]
        path = o if o["type"] == "path" else vectorgeom.to_path_object(o)
        out = []
        for s in vectorgeom.world_subpaths(path) if path else ():
            points = scenecurves.flatten(s)
            out.extend(zip(points, points[1:]))
        return out

    @cached_property
    def contrast_bounds(self) -> tuple[str, ...]:
        """只在整个不透明渐变都看不清字时提示，不能只看色标处的对比度。

        sRGB 任一分量都在色标的最小值和最大值之间，相对亮度随各分量单调增加。
        以两个包住所有可能背景色的明暗端点给对比度设上界。透明度由 covers 先查。
        """
        gradient = self.obj.get("fillGradient")
        if not gradient:
            return (self.obj["fill"],)
        colors = []
        for stop in gradient.get("stops", ()):
            rgb = palettecolor.hex_to_rgb01(stop.get("color"))
            if rgb is None:
                return ()
            colors.append(rgb)
        if len(colors) < 2:
            return ()
        return tuple(
            "#" + "".join(f"{round(bound(channel) * 255):02x}" for channel in zip(*colors))
            for bound in (min, max)
        )

    def covers(self, ink: _Ink) -> bool:
        """文字整段在不透明的填充里才算。凹形或带孔的路径不能只看外框。"""
        o = self.obj
        if not o.get("fill") or _alpha(o, "fillOpacity") < 1 or not self.closed:
            return False
        gradient = o.get("fillGradient") or {}
        if any(stop.get("opacity", 1) < 1 for stop in gradient.get("stops", ())):
            return False
        if o["type"] == "shape":
            return all(_inside_shape(o, p) for p in ink.corners)
        if any(ink.sees(a, b, ink.local) for a, b in self.segments):
            return False
        # 没有一条边穿过文字，测一个点即可。奇偶规则计次数，非零规则计绕数。
        x, y = ink.oriented[:2]
        winding = 0
        for (x0, y0), (x1, y1) in self.segments:
            if (y0 <= y < y1 or y1 <= y < y0) and x0 + (x1 - x0) * (y - y0) / (y1 - y0) > x:
                winding += 1 if y0 < y1 else -1
        return bool(winding % 2) if o.get("fillRule") == "evenodd" else winding != 0

    def _clear_center(self, ink: _Ink, box: Box) -> bool:
        """椭圆与圆角矩形都包住四边中点组成的菱形。连同描边余量仍在其中就不用展开轮廓。"""
        o = self.obj
        if o["type"] != "shape" or o.get("shape") not in ("ellipse", "rect"):
            return False
        # 以内描边的中线为界，居中和外描边也成立。不从填充色或文字中心推断。
        rx, ry = o["w"] / 2 - self.stroke, o["h"] / 2 - self.stroke
        if rx <= 0 or ry <= 0:
            return False
        mid, deg = _middle(o), vectorgeom.rotation_of(o)
        for point in _corners(box):
            x, y = _rotate(_rotate(point, ink.pivot, ink.deg), mid, -deg)
            if abs(x - mid[0]) / rx + abs(y - mid[1]) / ry >= 1 - 1e-8:
                return False
        return True

    def strikes(self, ink: _Ink) -> bool:
        if not self.stroke:
            return False
        left, top, right, bottom = ink.local
        inset = min(0.2, (bottom - top) / 4)
        top, bottom = top + inset, bottom - inset
        x, y = ink.oriented[:2]
        u, v, w, h = self.bounds
        if self.closed and u < x < w and v < y < h:
            # 带字的圆片、方框，边擦到文字框的四角不算穿字。
            top = bottom = (top + bottom) / 2
        box = _grow((left, top, right, bottom), self.stroke)
        if self._clear_center(ink, box):
            return False
        return any(ink.sees(a, b, box) for a, b in self.segments)


def _faint(o: dict, background: str) -> bool:
    color = o.get("color")
    return (
        _alpha(o, "fillOpacity") == 1
        and palettecolor.hex_to_rgb01(color) is not None
        and palettecolor.hex_to_rgb01(background) is not None
        and palettecolor.contrast_ratio(color, background) < LOW_CONTRAST
    )


def _warnings(ink: _Ink, index: int, o: dict, layers: list[_Layer], paper: bool) -> set[str]:
    """从最上层往下找。盖住字的色块、衬在字下的色块和穿字的线是三件事。"""
    out = set()
    unknown = False
    for layer in reversed(layers):
        if not _near(ink.bounds, layer.bounds):
            continue
        bg = layer.obj
        if layer.strikes(ink):
            out.add("line")
            unknown = True
        if not bg.get("fill"):
            continue
        if not layer.covers(ink):
            unknown = True
            continue
        if layer.index > index:
            return {"hidden"}
        if not unknown and (colors := layer.contrast_bounds) and all(_faint(o, c) for c in colors):
            out.add("contrast")
        break
    else:
        if paper and not unknown and _faint(o, "#ffffff"):
            out.add("paper")
    return out


def review(objects: list[dict], page: tuple[float, float], most: int, plain) -> list[str]:
    if most <= 0:
        return []
    labels = []
    layers = []
    paper = True
    for i, o in enumerate(objects):
        if o.get("hidden") or o.get("opacity") == 0:
            continue
        if o.get("type") == "text" and str(o.get("text") or "").strip():
            labels.append((i, o, plain(o), _ink(o)))
        elif o.get("type") in {"shape", "path", "arrow"}:
            layers.append(_Layer(i, o))
        elif o.get("type") != "text":
            paper = False  # 旧版面有论文图、位图等，下面不一定是白纸。
    pw, ph = page
    small_count = sum(float(obj["sizePt"]) < SMALL_PT for _, obj, _, _ in labels)
    out = []
    for n, (index, obj, label, runs) in enumerate(labels):
        if any(x < 0 or y < 0 or x > pw or y > ph for run in runs for x, y in run.corners):
            out.append(f"「{label}」超出页面")
        if float(obj["sizePt"]) < SMALL_PT:
            note = f"「{label}」只有 {obj['sizePt'] * PT:.1f} mm，印出来看不清"
            # 反馈可能截断。第一次给出整页数量，也保留逐项诊断与原有的复核计数。
            if small_count > 1:
                note = (
                    f"按 {pw:g} × {ph:g} mm 排版时有 {small_count} 处文字小于 {SMALL_PT:g} pt，"
                    f"请按最终栏宽分行或分区。{note}"
                )
                small_count = 0
            out.append(note)
        for _, _, other, rest in labels[n + 1 :]:
            if any(a.overlaps(b) for a in runs for b in rest):
                out.append(f"「{label}」与「{other}」重叠")
            if len(out) >= most:
                return out[:most]
        issues = set()
        for run in runs:
            issues.update(_warnings(run, index, obj, layers, paper))
        if "line" in issues:
            out.append(f"有线从「{label}」上穿过")
        if "hidden" in issues:
            out.append(f"「{label}」有字被后画的图形遮住")
        if "contrast" in issues:
            out.append(f"「{label}」和底色对比度过低")
        elif "paper" in issues:
            out.append(f"「{label}」印在白纸上对比度过低")
        if len(out) >= most:
            break
    return out[:most]
