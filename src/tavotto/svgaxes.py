"""从 matplotlib 导出的 SVG 里猜绘图区与两轴刻度（ADR 0182 §自动识别坐标轴）。

给「用数据重算这张图」的对话框预填三样东西：绘图区 rect（SVG 用户单位）、
x / y 两轴各一份校准证据（`chartbind.CALIBRATION_KEYS` 同形）。**只是猜测**：
任何一处对不上就整轴不给（宁可让用户手填，也不给一个会把线画歪的值）。

只认 matplotlib 的结构约定，且全部条件都要满足：
- 场景里恰好一个 ``axes_N`` 组，它和所有祖先都没有 ``transform``；
- 它的第一个直接子 ``patch_N`` 是一条轴对齐的闭合矩形路径（绘图区背景）；
- 每轴至少 3 个带数字标签的主刻度（``xtick_N`` / ``ytick_N``），位置取刻度线
  ``<use>`` 的 x / y，标签取唯一一个 ``<text>``（svg.fonttype=none）或标签组里的
  注释（文字转轮廓时 matplotlib 把原文留在注释里）；
- 所有刻度落在同一条线性（或对数）直线上；
- 该轴上没有偏移 / 乘数文字（``1e6``、``×10³``、``+1e3``）。

本模块不做安全检查：输入只经 `svgcheck.parse_svg` 那一道闸（带注释旁录）。
任何异常都吞掉回 None——猜不出不是错误。
"""

from __future__ import annotations

import math
import re
import xml.etree.ElementTree as ET

from tavotto.rendercore.svgcheck import parse_svg, strip_matplotlib_doctype

_AXES_ID = re.compile(r"^axes_\d+$")
_PATCH_ID = re.compile(r"^patch_\d+$")
_TICK_ID = {"x": re.compile(r"^xtick_\d+$"), "y": re.compile(r"^ytick_\d+$")}
_AXIS_GROUP_ID = re.compile(r"^matplotlib\.axis_\d+$")
_NUMBER = re.compile(r"^[-+]?(\d+\.?\d*|\.\d+)([eE][-+]?\d+)?$")
_POW10 = re.compile(r"^10\^\{?([-+]?\d+)\}?$")
_OFFSET_HINT = re.compile(r"(\d\s*[eE]\s*[-+]?\d)|×|\\times|^[+]")
_PATH_NUM = re.compile(r"[-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?")
#: 刻度落在同一直线上的相对容差（标签是四舍五入后的文字）。
_FIT_TOL = 2e-3
_MIN_TICKS = 3


def _local(tag: object) -> str:
    return tag.split("}")[-1] if isinstance(tag, str) else ""


def _href(el: ET.Element) -> str:
    return el.attrib.get("href") or el.attrib.get("{http://www.w3.org/1999/xlink}href", "")


def parse_label(text: str) -> float | None:
    """刻度文字 → 数值；认不出（含分类标签、数学排版残片）返回 None。"""
    s = text.strip().replace("\u2212", "-").replace("\u2009", "").replace(",", "")
    if s.startswith("$") and s.endswith("$") and len(s) >= 2:
        s = s[1:-1].strip()
    m = re.fullmatch(r"\\mathdefault\{(.*)\}", s)
    if m:
        s = m.group(1).strip()
    if _NUMBER.match(s):
        v = float(s)
        return v if math.isfinite(v) else None
    m = _POW10.match(s)
    if m:
        v = 10.0 ** int(m.group(1))
        return v if math.isfinite(v) and v > 0 else None
    return None


def _rect_of(patch: ET.Element) -> list[float] | None:
    paths = [el for el in patch.iter() if _local(el.tag) == "path"]
    if len(paths) != 1 or any(el.attrib.get("transform") for el in patch.iter()):
        return None
    d = paths[0].attrib.get("d", "")
    if re.search(r"[^MLZmlz0-9eE.+\-\s,]", d) or not re.match(r"\s*M", d):
        return None
    nums = [float(v) for v in _PATH_NUM.findall(d)]
    if len(nums) < 8 or len(nums) % 2:
        return None
    pts = list(zip(nums[0::2], nums[1::2]))
    xs = sorted({round(x, 4) for x, _ in pts})
    ys = sorted({round(y, 4) for _, y in pts})
    if len(xs) != 2 or len(ys) != 2:
        return None
    w, h = xs[1] - xs[0], ys[1] - ys[0]
    if not (w > 0 and h > 0):
        return None
    return [xs[0], ys[0], w, h]


def _tick_label(tick: ET.Element, comments: dict[int, list[str]]) -> str | None:
    texts = [el for el in tick.iter() if _local(el.tag) == "text"]
    if texts:
        # 数学排版（10² 之类）会拆成多个 <text> / <tspan>：拼起来读成 102，宁可不认
        if len(texts) != 1 or len(texts[0]):
            return None
        return "".join(texts[0].itertext())
    for el in tick.iter():
        if el.attrib.get("id", "").startswith("text_") and comments.get(id(el)):
            found = comments[id(el)]
            return found[0] if len(found) == 1 else None
    return None


def _tick_position(tick: ET.Element, axis: str) -> float | None:
    for line in tick:
        if _local(line.tag) != "g" or not line.attrib.get("id", "").startswith("line2d_"):
            continue
        uses = [el for el in line.iter() if _local(el.tag) == "use" and _href(el)]
        if len(uses) != 1:
            return None
        try:
            v = float(uses[0].attrib["x" if axis == "x" else "y"])
        except (KeyError, ValueError):
            return None
        return v if math.isfinite(v) else None
    return None


def _has_offset_text(axis_group: ET.Element, comments: dict[int, list[str]]) -> bool:
    for child in axis_group:
        if not child.attrib.get("id", "").startswith("text_"):
            continue
        content = "".join(child.itertext()) + "".join(comments.get(id(child), []))
        if _OFFSET_HINT.search(content.strip()):
            return True
    return False


def _fit(points: list[tuple[float, float]]) -> str | None:
    """全部 (位置, 值) 落在同一直线上：'linear'；在对数域上才成立：'log'；都不成立：None。"""

    def collinear(pairs: list[tuple[float, float]]) -> bool:
        (u0, v0), (u1, v1) = pairs[0], pairs[-1]
        if u1 == u0 or v1 == v0:
            return False
        span = abs(v1 - v0)
        return all(
            abs(v0 + (v1 - v0) * (u - u0) / (u1 - u0) - v) <= _FIT_TOL * span for u, v in pairs
        )

    if collinear(points):
        return "linear"
    if all(v > 0 for _, v in points) and collinear([(u, math.log10(v)) for u, v in points]):
        return "log"
    return None


def _axis_evidence(
    axes: ET.Element, axis: str, rect: list[float], comments: dict[int, list[str]]
) -> dict | None:
    ticks = [el for el in axes.iter() if _TICK_ID[axis].match(el.attrib.get("id", ""))]
    groups = [g for g in axes.iter() if _AXIS_GROUP_ID.match(g.attrib.get("id", ""))]
    owner = [g for g in groups if any(t in list(g) for t in ticks)]
    if any(_has_offset_text(g, comments) for g in owner):
        return None
    x0, y0, w, h = rect
    points: list[tuple[float, float]] = []
    for tick in ticks:
        pos = _tick_position(tick, axis)
        label = _tick_label(tick, comments)
        if pos is None or label is None or not label.strip():
            continue
        value = parse_label(label)
        if value is None:
            return None  # 有一个标签认不出（分类轴、带单位的字）：整轴不猜
        u = (pos - x0) / w if axis == "x" else (y0 + h - pos) / h
        if not -0.05 <= u <= 1.05:
            continue
        points.append((u, value))
    points.sort()
    if len(points) < _MIN_TICKS or len({u for u, _ in points}) != len(points):
        return None
    scale = _fit(points)
    if scale is None:
        return None
    (u1, v1), (u2, v2) = points[0], points[-1]
    return {"p1_user": u1, "p1_value": v1, "p2_user": u2, "p2_value": v2, "scale": scale}


def guess_axes(data: bytes) -> dict | None:
    """``{"rect": [x, y, w, h], "x"?: 证据, "y"?: 证据}``；绘图区或两轴都猜不出时回 None。"""
    try:
        comments_raw: list[tuple[ET.Element | None, str]] = []
        root = parse_svg(strip_matplotlib_doctype(data), comments=comments_raw)
        comments: dict[int, list[str]] = {}
        for parent, text in comments_raw:
            if parent is not None:
                comments.setdefault(id(parent), []).append(text)
        parents = {child: parent for parent in root.iter() for child in parent}
        axes_groups = [el for el in root.iter() if _AXES_ID.match(el.attrib.get("id", ""))]
        if len(axes_groups) != 1:
            return None
        axes = axes_groups[0]
        node: ET.Element | None = axes
        while node is not None:
            if node.attrib.get("transform"):
                return None
            node = parents.get(node)
        patch = next(
            (c for c in axes if _local(c.tag) == "g" and _PATCH_ID.match(c.attrib.get("id", ""))),
            None,
        )
        rect = _rect_of(patch) if patch is not None else None
        if rect is None:
            return None
        out: dict = {"rect": rect}
        for axis in ("x", "y"):
            evidence = _axis_evidence(axes, axis, rect, comments)
            if evidence is not None:
                out[axis] = evidence
        return out if ("x" in out or "y" in out) else None
    except Exception:  # noqa: BLE001 — 猜不出就不猜；安全闸的拒收由盘点那一步报
        return None
