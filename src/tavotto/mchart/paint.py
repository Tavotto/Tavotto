"""把一页矢量 PDF 读成描边、填充、文字三类图元，并逐个认领两页之间的图元。

MATLAB 导出的页与我们画面导出的页走同一个读法。坐标一律磅、原点在左上角。
裁剪区裁进几何里；叠放次序见 ``layers``。
"""

from __future__ import annotations

import ctypes
import itertools
import math
import re
from pathlib import Path

from ..rendercore.svgfonts import cjk_substitute
from . import TOLERANCE_PT, greek, key, layers

_PATTERN = (0, 0, 0, 255)  # 图案填充在 pdfium 里没有颜色，报成黑
# 位图核对：每磅两个像素；同色处的容差（实测 JPEG 误差至多 14），细格子的容差（实测 99% 在 6 以内）
_RASTER, _PICTURE_SLACK, _FINE_SLACK = 2, 20, 10
_COLOR_SLACK, _WIDTH_SLACK, _CELL = 3, 0.1, 4.0


def _color(raw, obj, getter):
    values = [ctypes.c_uint() for _ in range(4)]
    if not getter(obj, *values):
        return None
    return tuple(v.value for v in values)


def _multiply(inner, outer):
    a, b, c, d, e, f = inner
    A, B, C, D, E, F = outer
    return (
        a * A + b * C,
        a * B + b * D,
        c * A + d * C,
        c * B + d * D,
        e * A + f * C + E,
        e * B + f * D + F,
    )


def _matrix(raw, obj):
    m = raw.FS_MATRIX()
    if not raw.FPDFPageObj_GetMatrix(obj, m):
        return (1, 0, 0, 1, 0, 0)
    return (m.a, m.b, m.c, m.d, m.e, m.f)


def _path(raw, obj, matrix, height):
    """子路径列表，每条是折线点列；曲线取中点与终点。"""
    a, b, c, d, e, f = matrix

    def place(x, y):
        return (a * x + c * y + e, height - (b * x + d * y + f))

    subpaths, curve = [], []
    for index in range(raw.FPDFPath_CountSegments(obj)):
        segment = raw.FPDFPath_GetPathSegment(obj, index)
        x, y = ctypes.c_float(), ctypes.c_float()
        raw.FPDFPathSegment_GetPoint(segment, x, y)
        point = place(x.value, y.value)
        kind = raw.FPDFPathSegment_GetType(segment)
        if kind == raw.FPDF_SEGMENT_MOVETO or not subpaths:
            subpaths.append([point])
            curve = []
        elif kind == raw.FPDF_SEGMENT_BEZIERTO:
            curve.append(point)
            if len(curve) == 3:
                start, (one, two, end) = subpaths[-1][-1], curve
                middle = tuple((start[i] + 3 * one[i] + 3 * two[i] + end[i]) / 8 for i in range(2))
                subpaths[-1] += [middle, end]
                curve = []
        else:
            subpaths[-1].append(point)
        if raw.FPDFPathSegment_GetClose(segment) and subpaths[-1][-1] != subpaths[-1][0]:
            subpaths[-1].append(subpaths[-1][0])
    return [p for p in subpaths if len(p) > 1]


def _translucent_as_areas(strokes: list, fills: list) -> tuple[list, list]:
    """半透明的直线两边写法不同（来源是逐段细矩形，我们是描边加虚线数组）：都当细矩形认。"""
    pens, areas = [], list(fills)
    for stroke in strokes:
        points = stroke["points"]
        level = [len({round(p[i], 2) for p in points}) == 1 for i in (0, 1)]
        if stroke["color"][3] == 255 or not any(level):
            pens.append(stroke)
            continue
        half = stroke["width"] / 2
        for run in _dashes(points, stroke["dash"]) if stroke["dash"] else [points]:
            xs, ys = [p[0] for p in run], [p[1] for p in run]
            dx, dy = (half, 0) if level[0] else (0, half)
            x0, y0, x1, y1 = min(xs) - dx, min(ys) - dy, max(xs) + dx, max(ys) + dy
            ring = [(x0, y0), (x1, y0), (x1, y1), (x0, y1), (x0, y0)]
            areas.append(
                dict(color=stroke["color"], box=(x0, y0, x1, y1), points=ring, z=stroke["z"])
            )
    return pens, sorted(areas, key=lambda a: a["z"])


def _dashes(points: list, pattern: list):
    """折线按虚线数组切成画出来的段。"""
    index, left = 0, pattern[0]
    run = [points[0]]
    for (ax, ay), (bx, by) in zip(points, points[1:]):
        length, done = math.hypot(bx - ax, by - ay), 0.0
        while length - done > left:
            done += left
            point = (ax + (bx - ax) * done / length, ay + (by - ay) * done / length)
            if index % 2 == 0:
                yield [*run, point]
            run = [point]
            index = (index + 1) % len(pattern)
            left = pattern[index]
        left -= length - done
        run.append((bx, by))
    if index % 2 == 0 and len(run) > 1:
        yield run


def _visible_cap(raw, obj, points, width):
    """端头样式；看不出来时返回 None：闭合的路径没有端头，细线的端头伸出不超过容差。"""
    if width / 2 <= TOLERANCE_PT or points[0] == points[-1]:
        return None
    return raw.FPDFPageObj_GetLineCap(obj)


def _font_name(raw, obj) -> str:
    buffer = ctypes.create_string_buffer(256)
    raw.FPDFFont_GetBaseFontName(raw.FPDFTextObj_GetFont(obj), buffer, len(buffer))
    return buffer.value.decode("utf-8", "replace")


def _face(name: str) -> tuple:
    """来源字体名对应哪套随包字体：(家族, 是否粗体)。"""
    family = "Serif" if "Times" in name else "Mono" if "Courier" in name else "Sans"
    return family, "Bold" in name


def _cjk_face(raw, obj, text):
    """中文段用的字体归到哪张批准脸；没有中文或不认识的字体是 None。"""
    if not any("\u2e80" <= c <= "\u9fff" or "\uff00" <= c <= "\uffef" for c in text):
        return None
    return cjk_substitute(_font_name(raw, obj))


def _clip(raw, obj, height):
    """对象裁剪区的外接矩形（页坐标）；没有裁剪区返回 None。多重裁剪取交集。"""
    clip = raw.FPDFPageObj_GetClipPath(obj)
    if not clip:
        return None
    box = None
    for index in range(max(raw.FPDFClipPath_CountPaths(clip), 0)):
        xs, ys = [], []
        for at in range(raw.FPDFClipPath_CountPathSegments(clip, index)):
            x, y = ctypes.c_float(), ctypes.c_float()
            raw.FPDFPathSegment_GetPoint(raw.FPDFClipPath_GetPathSegment(clip, index, at), x, y)
            xs.append(x.value)
            ys.append(height - y.value)
        if not xs:
            continue
        one = (min(xs), min(ys), max(xs), max(ys))
        box = (
            one
            if box is None
            else (
                max(box[0], one[0]),
                max(box[1], one[1]),
                min(box[2], one[2]),
                min(box[3], one[3]),
            )
        )
    return box


def read(path) -> dict:
    """一页的图元与文字。PDFium 不能多线程用，只在渲染子进程里跑（ADR 0066）。"""
    from ..rendercore import renderhost

    return renderhost.shared().objects(Path(path))


def read_native(path) -> dict:
    """``read`` 的实体，只由渲染子进程调用。"""
    import pypdfium2 as pdfium
    import pypdfium2.raw as raw

    document = pdfium.PdfDocument(str(path))
    try:
        page = document[0]
        width, height = page.get_size()
        textpage = page.get_textpage()
        strokes, fills, glyphs = [], [], []
        backdrop: list = []
        substituted: set = set()  # 画面要换掉的来源字体
        unknown: set = set()  # 认不出的 cm 编码
        order = itertools.count()  # 绘制次序

        def visit(obj, outer):
            matrix = _multiply(_matrix(raw, obj), outer)
            kind = raw.FPDFPageObj_GetType(obj)
            if kind == raw.FPDF_PAGEOBJ_FORM:
                for index in range(raw.FPDFFormObj_CountObjects(obj)):
                    visit(raw.FPDFFormObj_GetObject(obj, index), matrix)
                return
            if kind == raw.FPDF_PAGEOBJ_TEXT:
                size = ctypes.c_float()
                raw.FPDFTextObj_GetFontSize(obj, size)
                length = raw.FPDFTextObj_GetText(obj, textpage.raw, None, 0)
                buffer = (ctypes.c_ushort * max(length // 2, 1))()
                raw.FPDFTextObj_GetText(obj, textpage.raw, buffer, length)
                text = bytes(buffer)[: max(length - 2, 0)].decode("utf-16-le", "replace")
                a, b, c, d, e, f = matrix
                a_b = math.hypot(a, b)
                box = [ctypes.c_float() for _ in range(4)]
                raw.FPDFPageObj_GetBounds(obj, *box)
                left, bottom, right, top = (v.value for v in box)
                # 文字对象自己方向上的四角：量基线末端落在哪
                quad = raw.FS_QUADPOINTSF()
                tip = None
                if raw.FPDFPageObj_GetRotatedBounds(obj, quad):
                    corners = [
                        (getattr(quad, f"x{i}"), height - getattr(quad, f"y{i}"))
                        for i in range(1, 5)
                    ]
                    ux, uy = a / math.hypot(a, b), -b / math.hypot(a, b)
                    reach = max((x - e) * ux + (y - height + f) * uy for x, y in corners)
                    tip = (e + reach * ux, height - f + reach * uy)
                font = _font_name(raw, obj)
                swapped = None
                if cm := re.search(r"mw[ab]_cm[a-z]+\d+", font):
                    code = text.rstrip(" ")  # 抽出的文字可能带着补出来的尾随空格
                    if found := greek.CM.get((cm[0], code)):
                        substituted.add(cm[0].partition("_")[2])
                        text, swapped = found[0] + text[len(code) :], found[1]
                    elif code:
                        unknown.add(f"{cm[0]}:{code}")
                if text.rstrip(" ") == "°" and "SimSun" in font:  # \circ：宋体全角
                    substituted.add("SimSun")
                    swapped = 1.0
                if text.strip():
                    glyphs.append(
                        dict(
                            z=next(order),
                            text=text,
                            size=size.value * math.hypot(a, b),
                            angle=round(math.degrees(math.atan2(b, a))),
                            origin=(e, height - f),
                            end=tip,
                            box=(left, height - top, right, height - bottom),
                            color=_color(raw, obj, raw.FPDFPageObj_GetFillColor),
                            cjk=_cjk_face(raw, obj, text),
                            # 换字体的字记来源字宽（磅）；其余字记所用字面，替换字照它排
                            swapped=None if swapped is None else swapped * size.value * a_b,
                            face=None if swapped is not None else _face(font),
                        )
                    )
                return
            if kind == raw.FPDF_PAGEOBJ_IMAGE:
                # 位图与来源的图案填充（pdfium 报成黑色）同记一块面；颜色由 ``_pictures`` 另比
                corners = [(0, 0), (1, 0), (1, 1), (0, 1), (0, 0)]
                a, b, c, d, e, f = matrix
                points = [(a * x + c * y + e, height - b * x - d * y - f) for x, y in corners]
                if clip := _clip(raw, obj, height):
                    points = layers.clip_area(points, clip)
                if len(points) >= 3:
                    xs, ys = [p[0] for p in points], [p[1] for p in points]
                    box = (min(xs), min(ys), max(xs), max(ys))
                    fills.append(
                        dict(color=_PATTERN, box=box, points=points, z=next(order), picture=True)
                    )
                return
            if kind != raw.FPDF_PAGEOBJ_PATH:
                return
            fill_mode, stroked = ctypes.c_int(), ctypes.c_int()
            raw.FPDFPath_GetDrawMode(obj, fill_mode, stroked)
            subpaths = _path(raw, obj, matrix, height)
            if not subpaths:
                return
            scale = math.sqrt(abs(matrix[0] * matrix[3] - matrix[1] * matrix[2]))
            clip, z = _clip(raw, obj, height), next(order)
            if fill_mode.value:
                color = _color(raw, obj, raw.FPDFPageObj_GetFillColor)
                for points in subpaths:
                    if clip:
                        points = layers.clip_area(points, clip)
                    if len(points) < 3:
                        continue
                    xs, ys = [p[0] for p in points], [p[1] for p in points]
                    box = (min(xs), min(ys), max(xs), max(ys))
                    whole = box[2] - box[0] > width - 2 and box[3] - box[1] > height - 2
                    flat = min(box[2] - box[0], box[3] - box[1]) < 0.05  # 没有面积，画不出东西
                    if whole and color and color[3]:  # 页面底色不参与比对，另记下来
                        backdrop[:] = color
                    elif not flat and color and color[3]:
                        fills.append(dict(color=color, box=box, points=points, z=z))
            if stroked.value:
                color = _color(raw, obj, raw.FPDFPageObj_GetStrokeColor)
                pen = ctypes.c_float()
                raw.FPDFPageObj_GetStrokeWidth(obj, pen)
                count = raw.FPDFPageObj_GetDashCount(obj)
                dash = (ctypes.c_float * max(count, 1))()
                if count > 0:
                    raw.FPDFPageObj_GetDashArray(obj, dash, count)
                if color and color[3] and pen.value > 0:
                    if clip:  # 中心线裁进框里；伸出框外的半个线宽另记框（``clip``）
                        subpaths = [r for p in subpaths for r in layers.clip_line(p, clip)]
                    for points in subpaths:
                        strokes.append(
                            dict(
                                cap=_visible_cap(raw, obj, points, pen.value * scale),
                                color=color,
                                width=pen.value * scale,
                                dash=[dash[i] * scale for i in range(max(count, 0))],
                                points=points,
                                clip=clip,
                                z=z + 0.5,  # 同一对象先填后描
                            )
                        )

        for index in range(raw.FPDFPage_CountObjects(page.raw)):
            visit(raw.FPDFPage_GetObject(page.raw, index), (1, 0, 0, 1, 0, 0))
        strokes, fills = _translucent_as_areas(strokes, fills)
        texts = _phrases(glyphs)
        found = dict(page=(width, height), strokes=strokes, fills=fills, texts=texts)
        found.update(path=str(path), backdrop=backdrop)
        return dict(found, substituted=sorted(substituted), unknown_symbols=sorted(unknown))
    finally:
        document.close()


def _parts(item) -> list:
    return [(item["text"], item.get("swapped"), item.get("face"), item["origin"])]


def _phrases(glyphs: list) -> list:
    """同一基线上挨着的文字对象并成一段；两边的排版器拆分方式不同。"""
    found: list = []

    def along(item):
        angle = math.radians(item["angle"])
        x, y = item["origin"]
        return (
            x * math.cos(angle) - y * math.sin(angle),
            x * math.sin(angle) + y * math.cos(angle),
        )

    lines: list = []  # 先按基线聚行，行内再按走向排
    for item in sorted(glyphs, key=lambda g: (g["angle"], along(g)[1])):
        if (
            lines
            and lines[-1][-1]["angle"] == item["angle"]
            and along(item)[1] - along(lines[-1][-1])[1] < 0.3
        ):
            lines[-1].append(item)
        else:
            lines.append([item])

    def scripted(before, after):
        """两字之间夹着上下标（更小、偏离基线）：在那里断开，不看空多宽。"""
        high, row = along(after)
        low = along(before)[0]
        return any(
            g["angle"] == after["angle"]
            and g["size"] < 0.9 * after["size"]
            and low < along(g)[0] < high
            and 0.3 <= abs(along(g)[1] - row) < 0.6 * after["size"]  # 再远的是上下另一行的字
            for g in glyphs
        )

    previous = None
    for item in (g for line in lines for g in sorted(line, key=lambda g: along(g)[0])):
        last = found[-1] if found else None
        before, previous = previous, item
        if last and last["angle"] == item["angle"] and abs(along(last)[1] - along(item)[1]) < 0.3:
            turned = item["angle"] % 180 == 90
            # 基线起点取读序最前的那一段
            gap = (
                (last["box"][1] - item["box"][3])
                if item["angle"] == 90
                else (item["box"][0] - last["box"][2])
                if not turned
                else (item["box"][1] - last["box"][3])
            )
            # 两个完整的数挨着是相邻的刻度，不是一句话里的两个词
            numbers = all(re.fullmatch(r"[-−]?[\d.]+", i["text"].strip()) for i in (last, item))
            reach = 0.5 if numbers else 0.9
            joined = gap < reach * item["size"] and last["color"] == item["color"]
            if joined and not scripted(before, item):
                last["parts"] += _parts(item)
                last["text"] += item["text"]
                last["z"] = max(last["z"], item["z"])
                last["cjk"] = last.get("cjk") or item.get("cjk")
                last["end"] = item.get("end")  # 行内已按走向排，末段的末端就是整段的
                last["box"] = tuple(
                    f(a, b) for f, a, b in zip((min, min, max, max), last["box"], item["box"])
                )
                continue
        found.append(dict(item, parts=_parts(item)))
    # 同一页的正文字体：整段只有替换字时，照它定替换字的字面
    faces = [g["face"] for g in glyphs if g.get("face")]
    usual = max(set(faces), key=faces.count) if faces else ("Sans", False)
    for item in found:
        item["key"] = key(item["text"])
        parts = item.pop("parts")
        family, bold = next((face for _, width, face, _ in parts if width is None), None) or usual
        wider = [
            0.0 if width is None else greek.width(char, family, bold) * item["size"] - width
            for char, width, _, _ in parts
        ]
        item["widen"] = sum(wider)
        item["starts"] = [at for *_, at in parts]
        # 换掉的字到下一字的步距：来源步距加上两款字宽差，就是画面应有的步距
        item["steps"] = []  # (字在段内应有的偏移, 应有步距)；相对段起点记，整段挪位时跟着走
        angle = math.radians(item["angle"])
        along = (math.cos(angle), -math.sin(angle))
        before = 0.0
        for (_, width, _, at), extra, (*_, following) in zip(parts, wider, parts[1:]):
            if width is not None:
                offset = [a - o + before * u for a, o, u in zip(at, item["origin"], along)]
                step = [b - a + extra * u for a, b, u in zip(at, following, along)]
                item["steps"].append((offset, step))
            before += extra
    return found


# ---- 认领 ----------------------------------------------------------------


def _near(a, b) -> bool:
    return all(abs(x - y) <= _COLOR_SLACK for x, y in zip(a, b))


def _same_pen(a, b) -> bool:
    return (
        _near(a["color"], b["color"])
        and abs(a["width"] - b["width"]) <= _WIDTH_SLACK
        and (None in (a.get("cap"), b.get("cap")) or a["cap"] == b["cap"])
        and len(a["dash"]) == len(b["dash"])
        and all(abs(x - y) <= _WIDTH_SLACK for x, y in zip(a["dash"], b["dash"]))
    )


class _Grid:
    """按格子存线段，问一个点离它们够不够近。"""

    def __init__(self, strokes):
        self.cells: dict = {}
        for stroke in strokes:
            for p, q in zip(stroke["points"], stroke["points"][1:]):
                for i in range(self._at(min(p[0], q[0]) - 1), self._at(max(p[0], q[0]) + 1) + 1):
                    for j in range(
                        self._at(min(p[1], q[1]) - 1), self._at(max(p[1], q[1]) + 1) + 1
                    ):
                        self.cells.setdefault((i, j), []).append((p, q))

    @staticmethod
    def _at(value):
        return int(math.floor(value / _CELL))

    def covers(self, x, y) -> bool:
        for (px, py), (qx, qy) in self.cells.get((self._at(x), self._at(y)), ()):
            dx, dy = qx - px, qy - py
            length = dx * dx + dy * dy
            t = max(0.0, min(1.0, ((x - px) * dx + (y - py) * dy) / length)) if length else 0.0
            if math.hypot(x - px - t * dx, y - py - t * dy) <= TOLERANCE_PT:
                return True
        return False


def _buried(stroke, strokes) -> bool:
    """同一页上有同色的更粗实线，或后画的不透明实线，把这一笔整个盖住：画不画它看不出来。"""
    points = stroke["points"]
    samples = points + [((p[0] + q[0]) / 2, (p[1] + q[1]) / 2) for p, q in zip(points, points[1:])]
    for wider in strokes:
        if wider is stroke:
            continue
        spare = (wider["width"] - stroke["width"]) / 2
        alike = spare > _WIDTH_SLACK and _near(wider["color"], stroke["color"])
        if wider["dash"] or not (
            alike or (spare >= 0 and wider["color"][3] == 255 and wider["z"] > stroke["z"])
        ):
            continue
        if all(
            any(
                layers.distance(x, y, p, q) <= spare + 0.05
                for p, q in zip(wider["points"], wider["points"][1:])
            )
            for x, y in samples
        ):
            return True
    return False


def _uncovered(strokes, others) -> list:
    grids: list = []
    missing = []
    for stroke in strokes:
        grid = next(
            (
                g
                for pen, g in grids
                if pen.get("cap") == stroke.get("cap") and _same_pen(pen, stroke)
            ),
            None,
        )
        if grid is None:
            grid = _Grid([o for o in others if _same_pen(stroke, o)])
            grids.append((stroke, grid))
        points = stroke["points"]
        samples = points + [
            ((p[0] + q[0]) / 2, (p[1] + q[1]) / 2) for p, q in zip(points, points[1:])
        ]
        if not all(grid.covers(*point) for point in samples) and not _buried(stroke, strokes):
            missing.append(stroke)
    return missing


def _pair(mine, theirs, same, near=None) -> tuple[list, list]:
    """逐个认领，每个只用一次。``near(want)``：只在这些序号里找（从小到大），缺省全找。"""
    free = dict.fromkeys(range(len(mine)))
    missing = []
    for want in theirs:
        found = (i for i in (near(want) if near else free) if i in free)
        match = next((i for i in found if same(want, mine[i])), None)
        if match is None:
            missing.append(want)
        else:
            del free[match]
    return missing, [mine[i] for i in free]


def _nearby(items):
    """``near(item)``：外框可能与它相合的那些的序号。点线网格有上万个小块，不能两两都比。"""
    cells: dict = {}

    def cell(item):
        return [int(v // _NEARBY) for v in item["box"][:2]]

    for index, item in enumerate(items):
        cells.setdefault(tuple(cell(item)), []).append(index)

    def near(item):
        x, y = cell(item)
        around = (cells.get((x + i, y + j), ()) for i in (-1, 0, 1) for j in (-1, 0, 1))
        return sorted(index for group in around for index in group)

    return near


_NEARBY = 2.0  # pt；须大于 TOLERANCE_PT


def _box_close(a, b) -> bool:
    return all(abs(x - y) <= TOLERANCE_PT for x, y in zip(a, b))


def _where(box) -> list:
    return [round(v, 2) for v in box]


def _extent(points) -> list:
    xs, ys = [p[0] for p in points], [p[1] for p in points]
    return _where((min(xs), min(ys), max(xs), max(ys)))


def _turned_close(want, got, align) -> bool:
    """斜排刻度标签：钉在刻度上的一端与垂直基线方向照常核；另一端随字宽走，按字数放宽、有上限。"""
    angle = math.radians(want["angle"])
    ux, uy = math.cos(angle), -math.sin(angle)

    def off(a, b):
        dx, dy = b[0] - a[0], b[1] - a[1]
        return abs(dx * ux + dy * uy), abs(dy * ux - dx * uy)

    start, end = off(want["origin"], got["origin"]), off(want["end"], got["end"])
    held, free = (end, start) if align == "right" else (start, end)
    # 来源把逐字步进取整到设备像素（R2025a 实测都是 0.375 pt 的整数倍，逐字均匀累积、无跳变），
    # 所以超长标签的上限随长度走。
    length = math.dist(want["origin"], want["end"])
    loose = min(TOLERANCE_PT + 0.1 * len(want["key"]), max(1.5, 0.02 * length), 3.0)
    return max(start[1], held[0]) <= TOLERANCE_PT and free[0] <= loose


def _placed(want, got, turned) -> bool:
    if (
        turned
        and want["key"] in turned["keys"]
        and 0 < abs(want["angle"]) < 90
        and want["origin"][1] > turned["below"]
        and want.get("end")
        and got.get("end")
    ):
        return _turned_close(want, got, turned["align"])
    return _box_close(want["origin"], got["origin"])


def _same_weight(want, got) -> bool:
    """两边都认得出字体时，粗体要对粗体；整段公式或中文没有单一的西文字体，不比。"""
    faces = want.get("face"), got.get("face")
    return None in faces or faces[0][1] == faces[1][1]


def _same_steps(want, got) -> bool:
    """换了字体的字到下一字的步距再核一遍，只核整段起点看不出后面挪没挪。

    画面里每个记号单独成段，后一字必然另起一个文字对象。比步距而不比位置：来源逐段取整，误差会累加。
    """
    starts = got.get("starts", [])
    for offset, step in want.get("steps", ()):
        if not starts:
            return False
        symbol = [a + b for a, b in zip(want["origin"], offset)]
        at = min(range(len(starts)), key=lambda i: math.dist(starts[i], symbol))
        if at + 1 >= len(starts):
            return False
        ours = [b - a for a, b in zip(starts[at], starts[at + 1])]
        if any(abs(x - y) > TOLERANCE_PT for x, y in zip(ours, step)):
            return False
    return True


def _on_page(box, page) -> bool:
    return box[2] > 0 and box[3] > 0 and box[0] < page[0] and box[1] < page[1]


def compare(theirs: dict, ours: dict, turned: dict | None = None, bands=()) -> list[dict]:
    """``theirs`` 是来源导出页。每个认不上的图元记一条；空列表才算一致。

    ``bands``：填色等高线的 ``(绘图区外框, 各段颜色)``，两页切块方式不同，按最终颜色逐点比；格子图
    另带各条格子边的位置。
    ``turned``：横轴斜排刻度标签（``keys`` 字串、``align`` 钉住的一端、``below`` 绘图区底边）。
    """
    found: list[dict] = []
    for box, colors, *edges in bands:
        theirs, ours = (_one_picture(page, box, colors, *edges) for page in (theirs, ours))
    ours = _joined(theirs, _untwisted(_mosaic(theirs, ours), theirs))
    theirs = dict(theirs, fills=[f for f in theirs["fills"] if not _corner(f, ours["strokes"])])
    if not _box_close(theirs["page"], ours["page"]):
        found.append(dict(code="page_size", want=_where(theirs["page"]), got=_where(ours["page"])))
    for code, a, b in (
        ("stroke_missing", theirs["strokes"], ours["strokes"]),
        ("stroke_extra", ours["strokes"], theirs["strokes"]),
    ):
        found += [
            dict(code=code, at=_extent(s["points"]), color=list(s["color"]), width=s["width"])
            for s in _uncovered(a, b)
        ]
    theirs_texts, ours_texts = (
        [
            dict(t, covered=layers.covered(t, page["fills"]))
            for t in page["texts"]
            if _on_page(t["box"], theirs["page"])  # 改小范围后有的文字整个落在页外，看不见
        ]
        for page in (theirs, ours)
    )
    for code, a, b, same, spot in (
        (
            "fill",
            ours["fills"],
            theirs["fills"],
            lambda w, g: _near(w["color"], g["color"]) and _box_close(w["box"], g["box"]),
            lambda i: dict(at=_where(i["box"]), color=list(i["color"])),
        ),
        (
            "text",
            ours_texts,
            theirs_texts,
            lambda w, g: (
                w["key"] == g["key"]
                and w["angle"] == g["angle"]
                and abs(w["size"] - g["size"]) <= 0.05
                and _same_weight(w, g)
                and _near(w["color"], g["color"])
                and _placed(g, w, turned)
                and _same_steps(w, g)
                and w["covered"] == g["covered"]
                and (not (w.get("cjk") and g.get("cjk")) or w["cjk"] == g["cjk"])
            ),
            lambda i: dict(at=_where(i["box"]), text=i["text"], size=round(i["size"], 3)),
        ),
    ):
        missing, extra = _pair(a, b, same, _nearby(a) if code == "fill" else None)
        found += [dict(code=f"{code}_missing", **spot(i)) for i in missing]
        found += [dict(code=f"{code}_extra", **spot(i)) for i in extra]
    return found + _pictures(theirs, ours) + layers.differences(theirs, ours)


_CLOSED = 0.03  # 两条边相距不到这么多（pt）就算碰上


def _lobes(points: list) -> list:
    """上下两条边互相穿过的带，在交叉处切成几块；认不出两条边或没有交叉时返回空表。"""
    ring = [p for p, q in zip(points, [*points[1:], points[0]]) if math.dist(p, q) > 1e-6]
    if len(ring) < 4:
        return []
    left, right = min(p[0] for p in ring), max(p[0] for p in ring)
    start = next(
        (
            k
            for k, p in enumerate(ring)
            if p[0] - left < 1e-6 and ring[(k + 1) % len(ring)][0] - left >= 1e-6
        ),
        None,
    )
    if start is None:
        return []
    ring = ring[start:] + ring[:start]
    ends = [k for k, p in enumerate(ring) if right - p[0] < 1e-6]
    there, back = ring[: ends[0] + 1], [*ring[ends[-1] :][::-1]]
    if back[0][0] - left >= 1e-6:  # 两条边在左端汇成一点
        back.insert(0, ring[0])
    if any(q[0] - p[0] < -1e-6 for side in (there, back) for p, q in zip(side, side[1:])):
        return []

    def levels(side):
        found, k = [], 0
        for x in xs:
            while k < len(side) - 2 and side[k + 1][0] < x:
                k += 1
            (ax, ay), (bx, by) = side[k], side[k + 1]
            found.append(ay + (by - ay) * min(max((x - ax) / (bx - ax), 0), 1) if bx > ax else ay)
        return found

    if min(len(there), len(back)) < 2:
        return []
    xs = sorted({p[0] for p in there + back})
    upper, lower = levels(there), levels(back)
    gaps = [u - v for u, v in zip(upper, lower)]
    lobes, run = [], []
    for k, x in enumerate(xs):
        if k and gaps[k - 1] * gaps[k] < 0 and min(abs(gaps[k - 1]), abs(gaps[k])) > _CLOSED:
            share = gaps[k - 1] / (gaps[k - 1] - gaps[k])
            at = xs[k - 1] + share * (x - xs[k - 1])
            y = upper[k - 1] + share * (upper[k] - upper[k - 1])
            lobes.append([*run, (at, y, y)])
            run = [(at, y, y)]
        run.append((x, upper[k], lower[k]))
        if abs(gaps[k]) <= _CLOSED:  # 两条边在这一点碰上
            lobes.append(run)
            run = [run[-1]]
    if not lobes:
        return []
    return [
        [(x, u) for x, u, _ in lobe] + [(x, v) for x, _, v in reversed(lobe)]
        for lobe in [*lobes, run]
        if max(abs(u - v) for _, u, v in lobe) > _CLOSED
    ]


def _untwisted(ours: dict, theirs: dict) -> dict:
    """正负交叉的面积：来源在交叉处切成几块，我们画成一整块，按同样的切法再比。"""
    fills, near = [], _nearby(theirs["fills"])
    for fill in ours["fills"]:
        alike = [f for i in near(fill) if _near((f := theirs["fills"][i])["color"], fill["color"])]
        lobes = [] if any(_box_close(f["box"], fill["box"]) for f in alike) else None
        for points in _lobes(fill["points"]) if lobes is None else ():
            fills.append(dict(fill, points=points, box=_extent(points)))
            lobes = points
        if not lobes:
            fills.append(fill)
    return dict(ours, fills=fills)


def _corner(fill, strokes) -> bool:
    """来源给框线补角的小方块：同色、边长等于线宽、中心正在一条闭合折线的直角拐点上。

    闭合折线的尖角接头本来就盖满这一块。
    """
    x0, y0, x1, y1 = fill["box"]
    if x1 - x0 > 20 or abs((x1 - x0) - (y1 - y0)) > 0.02:
        return False
    for stroke in strokes:
        points = stroke["points"]
        if (
            stroke["dash"]
            or abs(stroke["width"] - (x1 - x0)) > 0.02
            or not _near(stroke["color"], fill["color"])
            or len(points) < 4
            or math.dist(points[0], points[-1]) > 0.01
        ):
            continue
        ring = points[:-1]
        for k, at in enumerate(ring):
            (ax, ay), (bx, by) = ring[k - 1], ring[(k + 1) % len(ring)]
            turn = (at[0] - ax) * (bx - at[0]) + (at[1] - ay) * (by - at[1])
            if abs(turn) < 0.01 and math.dist(at, _middle(fill["box"])) <= 0.05:
                return True
    return False


def _one_picture(page: dict, box, colors, edges=None) -> dict:
    """绘图区里填色等高线、格子图的那些面并成一块，颜色留给 ``_pictures`` 逐点比；别的面照旧逐个核。"""
    x0, y0, x1, y1 = box
    if any(f["color"] == _PATTERN and _box_close(f["box"], box) for f in page["fills"]):
        return page  # 本来就是一整块图
    taken = [
        f
        for f in page["fills"]
        if any(_near(f["color"], c) for c in colors)
        and f["box"][0] >= x0 - TOLERANCE_PT
        and f["box"][1] >= y0 - TOLERANCE_PT
        and f["box"][2] <= x1 + TOLERANCE_PT
        and f["box"][3] <= y1 + TOLERANCE_PT
    ]
    if not taken:
        return page
    corners = [(x0, y0), (x1, y0), (x1, y1), (x0, y1)]
    first = min(f["z"] for f in taken)
    whole = dict(color=_PATTERN, box=tuple(box), points=corners, z=first, picture=True)
    whole["cells"] = edges
    gone = {id(f) for f in taken}
    return dict(page, fills=[f for f in page["fills"] if id(f) not in gone] + [whole])


def _middle(box) -> tuple:
    return (box[0] + box[2]) / 2, (box[1] + box[3]) / 2


def _tiled(fills: list, whole, d: int, color=None) -> list | None:
    """沿 ``d``（0 横 1 竖）一条接一条、严丝合缝铺满 ``whole`` 的色带；铺不满时为 ``None``。

    只认不透明的；给了 ``color`` 就只认这个颜色的。
    """
    low, high, side, far = whole[d], whole[d + 2], whole[1 - d], whole[3 - d]
    bands = sorted(
        (
            f
            for f in fills
            if (f["color"] == color if color else f["color"][3] == 255)
            and not _box_close(f["box"], whole)
            and abs(f["box"][1 - d] - side) <= TOLERANCE_PT
            and abs(f["box"][3 - d] - far) <= TOLERANCE_PT
            and low - TOLERANCE_PT <= f["box"][d] < f["box"][d + 2] <= high + TOLERANCE_PT
        ),
        key=lambda f: f["box"][d],
    )
    edges = [low, *(f["box"][d + 2] for f in bands)]
    if len(bands) < 2 or any(
        abs(f["box"][d] - edge) > 0.01 + (k == 0) * TOLERANCE_PT
        for k, (edge, f) in enumerate(zip(edges, bands))
    ):
        return None
    if abs(edges[-1] - high) > TOLERANCE_PT or len({f["z"] for f in bands}) != len(bands):
        return None
    return bands


def _mosaic(theirs: dict, ours: dict) -> dict:
    """来源的色条是一整块位图，共用画法是一条条不透明色带：严丝合缝铺满同一块地方的并成一块位图。

    颜色仍由 ``_pictures`` 逐像素比，这里只认“铺满且互不重叠”。色带描着同色细边（免得相邻色带间
    露缝），与色带同框、同色的细边一起并掉，别的线照旧逐条核。
    """
    fills, strokes = list(ours["fills"]), list(ours["strokes"])
    for want in (f for f in theirs["fills"] if f["color"] == _PATTERN):
        if any(f.get("picture") and _box_close(f["box"], want["box"]) for f in fills):
            continue
        bands = next((found for d in (1, 0) if (found := _tiled(fills, want["box"], d))), None)
        if bands is None:
            continue
        first = min(f["z"] for f in bands)
        # 色带底下的坐标框底色整块被盖住，看不见
        under = [f for f in fills if f["z"] < first and _box_close(f["box"], want["box"])]
        taken = {id(f) for f in (*bands, *under)}
        box = (*bands[0]["box"][:2], *bands[-1]["box"][2:])
        corners = [(box[0], box[1]), (box[2], box[1]), (box[2], box[3]), (box[0], box[3])]
        whole = dict(color=_PATTERN, box=box, points=corners, z=first, picture=True)
        fills = [f for f in fills if id(f) not in taken] + [whole]
        seams = {(tuple(f["color"]), *(round(v, 2) for v in f["box"])) for f in bands}
        strokes = [
            s
            for s in strokes
            if s["width"] > 0.25
            or s["dash"]
            or (tuple(s["color"]), *(round(v, 2) for v in _extent(s["points"]))) not in seams
        ]
    return dict(ours, fills=fills, strokes=strokes)


def _joined(theirs: dict, ours: dict) -> dict:
    """来源把并排、等高、同色的半透明柱合成一块填充：我们这边严丝合缝的那几根也并成一块再比。"""
    fills = list(ours["fills"])
    for want in theirs["fills"]:
        x0, y0, x1, y1 = want["box"]
        if not 0 < want["color"][3] < 255 or len(want["points"]) < 6:
            continue
        # 只认矩形：每个点都在外框的边上，四个角都在
        corners = {(x0, y0), (x1, y0), (x1, y1), (x0, y1)}
        if any(
            min(abs(x - x0), abs(x - x1), abs(y - y0), abs(y - y1)) > 0.01
            for x, y in want["points"]
        ) or not all(any(math.dist(c, p) <= 0.01 for p in want["points"]) for c in corners):
            continue
        if any(f["color"] == want["color"] and _box_close(f["box"], want["box"]) for f in fills):
            continue
        for d in (0, 1):
            if bars := _tiled(fills, want["box"], d, want["color"]):
                taken = {id(f) for f in bars}
                whole = dict(bars[0], box=want["box"], points=want["points"])
                whole["z"] = min(f["z"] for f in bars)
                fills = [f for f in fills if id(f) not in taken] + [whole]
                break
    return dict(ours, fills=fills)


def _pictures(theirs: dict, ours: dict) -> list[dict]:
    """位图区域逐像素比颜色；边框与叠放次序已按面核过。

    来源把格子图压成 JPEG：大块同色处误差很小，格子边上会渗色。所以同色处逐点比；格子细到
    几乎没有同色处时，改看绝大多数像素是否落在对方紧邻像素的取值范围里。压着位图的线与字不比。
    """
    boxes = [fill["box"] for fill in ours["fills"] if fill.get("picture")]
    if not boxes:
        return []
    from PIL import Image, ImageChops, ImageDraw, ImageFilter

    def shrink(image):
        return image.filter(ImageFilter.MinFilter(3))

    def grow(image):
        return image.filter(ImageFilter.MaxFilter(3))

    def worst(image):  # 三个通道里差得最多的
        red, green, blue = image.split()
        return ImageChops.lighter(ImageChops.lighter(red, green), blue)

    def spread(image, rounds):
        low = high = image
        for _ in range(rounds):
            low, high = shrink(low), grow(high)
        return low, high

    pages = [_raster(page["path"]) for page in (theirs, ours)]
    clear = Image.new("L", pages[0].size, 255)  # 线与字盖住的地方涂黑
    pen = ImageDraw.Draw(clear)
    for page in (theirs, ours):
        for stroke in page["strokes"]:
            points = [(x * _RASTER, y * _RASTER) for x, y in stroke["points"]]
            pen.line(points, fill=0, width=math.ceil((stroke["width"] + 3) * _RASTER))
        for item in page["texts"]:
            pen.rectangle([v * _RASTER + d for v, d in zip(item["box"], (-3, -3, 3, 3))], fill=0)

    def bare(box):  # 再涂黑这块位图之后才画的面；别的子图先画的位图不算数
        mask = clear.copy()
        pen = ImageDraw.Draw(mask)
        for page in (theirs, ours):
            same = [
                f["z"]
                for f in page["fills"]
                if f["color"] == _PATTERN and _box_close(f["box"], box)
            ]
            for fill in page["fills"] if same else ():
                if fill["color"] != _PATTERN and fill["z"] > min(same):
                    pen.polygon([(x * _RASTER, y * _RASTER) for x, y in fill["points"]], fill=0)
        return mask

    found = []
    for box in boxes:
        window = [math.ceil(v * _RASTER) + 2 for v in box[:2]]
        window += [math.floor(v * _RASTER) - 2 for v in box[2:]]
        if window[2] - window[0] < 1 or window[3] - window[1] < 1:
            found.append(dict(code="picture", at=_where(box)))
            continue
        cells = next(
            (f["cells"] for f in theirs["fills"] if f.get("cells") and _box_close(f["box"], box)),
            None,
        )
        if cells and (spots := _cell_spots(cells, window)):
            bare_here = bare(box).load()
            a, b = (page.load() for page in pages)
            clear_spots = [spot for spot in spots if bare_here[spot]]
            if not clear_spots or any(
                abs(p - q) > _CELL_SLACK for spot in clear_spots for p, q in zip(a[spot], b[spot])
            ):
                found.append(dict(code="picture", at=_where(box)))
            continue
        want, got, seen = (image.crop(window) for image in (*pages, bare(box)))
        low, high = spread(got, 4)
        flat = worst(ImageChops.subtract(high, low)).point(lambda v: 255 if v <= 1 else 0)
        flat = ImageChops.multiply(flat, seen)
        # 来源的图案按块平铺，块间会露出细缝：那是栅格器的痕迹，先滤掉（窗口同“同色处”）
        smooth = want.filter(ImageFilter.MedianFilter(9))
        # 3×3 整块都超差才算错：单列像素的起伏是 JPEG 渗色
        off = shrink(worst(ImageChops.difference(smooth, got))).histogram(flat)
        wrong = sum(off[_PICTURE_SLACK + 1 :])
        if sum(off) < 0.5 * sum(seen.histogram()[1:]):
            for a, b in ((want, got), (got, want)):
                low, high = spread(b, 1)
                beyond = ImageChops.lighter(
                    ImageChops.subtract(a, high), ImageChops.subtract(low, a)
                )
                counts = worst(beyond).histogram(seen)
                wrong += sum(counts[_FINE_SLACK + 1 :]) > 0.01 * sum(counts)
        if wrong or not sum(seen.histogram()[1:]):
            found.append(dict(code="picture", at=_where(box)))
    return found


_CELL_SLACK = 3  # 格子里面的颜色：两边都是矢量画的，只差取整


def _cell_spots(cells, window) -> list:
    """每格中心与靠四角的五个取样点（像素）；格子边偏出位置容差，靠角的点就会落到邻格。

    格子小到角上的点没处放时返回空表，改用整图的比法。
    """
    inset = TOLERANCE_PT * _RASTER + 1
    lanes = []
    for edges in cells:
        ends = [sorted((a * _RASTER, b * _RASTER)) for a, b in zip(edges, edges[1:])]
        if min(b - a for a, b in ends) < 2 * inset + 1:
            return []
        lanes.append([((a + b) / 2, a + inset, b - inset) for a, b in ends])
    return [
        (int(x), int(y))
        for across in lanes[0]
        for up in lanes[1]
        for x, y in ((across[0], up[0]), *((x, y) for x in across[1:] for y in up[1:]))
        if window[0] <= x < window[2] and window[1] <= y < window[3]
    ]


def _raster(path):
    from PIL import Image

    from ..rendercore import renderhost

    page = renderhost.shared().render(Path(path), dpi=72 * _RASTER)
    mode = {3: "RGB", 4: "RGBA"}[page.channels]
    size = (page.width, page.height)
    return Image.frombuffer(mode, size, page.samples, "raw", mode, page.stride, 1).convert("RGB")
