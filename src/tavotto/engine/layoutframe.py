"""等比例二维图在已定图框内的局部修整。所有坐标均为左上原点、向下的毫米值。

检查实测出框、序号留白和可重排的等比组图。不改图幅、刻度、数据范围或整页
分行。先试平移，空间不足时考虑小幅等比收缩。独立色条保持物理粗细和间距。
"""

from __future__ import annotations

import math
from dataclasses import dataclass

from . import quicklayoutfig as fig

#: 修边至多牺牲一成线性尺寸。小轴即使原本就小，也只许平移。
MIN_SCALE = 0.90
MIN_SIDE_MM = 10.0
#: 标签与字形留一点空隙，避免写回 position 的舍入吞掉余量。
CLEARANCE_MM = 0.25
#: 大块留白里的初始序号可以移近墨迹，已经靠近的序号不做微调。
LABEL_GAP_MM = 0.65
LABEL_MOVE_MM = 2.0


def label_size(pt: float) -> tuple[float, float]:
    """画布序号含左右括号。排位和验收使用同一个保守估计。"""
    return pt * fig.PT_MM * 0.6 * 3, pt * fig.PT_MM * 1.2


def bar_margins(a: fig.Analysis) -> tuple[float, ...]:
    """单轴图中的色条端点刻度可能伸出主轴文字边界。只量明确配对的一根。"""
    if len(a.colorbars) != 1 or len(a.mains) != 1:
        return ()
    m = a.mains[0]
    if not m.equal or m.projected or a.colorbars[0].hosts != [m.gid]:
        return ()
    return tuple(v - edge for v, edge in zip(fig.deco_ink(a, m), m.plot, strict=True))


def _independent_axes(manifest: dict) -> fig.Analysis | None:
    """只认能一一核对的二维主轴及至多一条明确配对的色条。"""
    elements = manifest.get("elements") or []
    axes = [e for e in elements if e.get("role") in fig.AXES_ROLES]
    bars = [e for e in elements if e.get("role") == "colorbar"]
    ids = [e.get("gid") for e in axes + bars]
    if not all(isinstance(g, str) and g for g in ids) or len(ids) != len(set(ids)):
        return None
    for e in axes:
        if e["role"] != "axes" or e.get("position_locked") or e.get("resizable") is not True:
            return None
        rect = fig._rect(e.get("bbox"), (1.0, 1.0))
        if not rect or rect[2] <= rect[0] or rect[3] <= rect[1]:
            return None
    try:
        a = fig.analyze(manifest)
    except ValueError:
        return None
    if (
        not a.mains
        or a.locked
        or a.insets
        or a.obstacles
        or a.edge_legends
        or any(m.projected or m.twins for m in a.mains)
    ):
        return None
    if a.colorbars and (
        len(a.mains) != 1 or len(a.colorbars) != 1 or a.colorbars[0].hosts != [a.mains[0].gid]
    ):
        return None

    # 色条有描述颜色的 colorbar 和摆放它的 axes 两个对象。任一个不明、
    # 子轴没有框或轴不能独立改位置，都不能只挪其余的轴。
    if len(axes) != len(a.mains) + len(a.colorbars) or len(bars) != len(a.colorbars):
        return None
    if a.colorbars:
        bar, geom = bars[0], a.colorbars[0]
        if (
            bar["gid"] != geom.gid + ".colorbar"
            or (bar.get("owner_gids") and bar["owner_gids"] != geom.hosts)
            or (bar.get("host_gid") and bar["host_gid"] != geom.hosts[0])
            or fig._editable(bar, "orientation") != ("vertical" if geom.vertical else "horizontal")
        ):
            return None
    elif any(e.get("is_colorbar") for e in axes):
        return None
    return a


def movable_grid(manifest: dict, *, for_label: bool = False) -> fig.Analysis | None:
    """单轴和与其明确配对的色条只参与让序号。"""
    a = _independent_axes(manifest)
    if a is None:
        return None
    if for_label:
        if a.numbering or a.shared or not any(m.equal for m in a.mains):
            return None
    elif len(a.mains) < 2 or a.colorbars:
        return None
    return a


def grid_view(manifest: dict, *, allow_mixed: bool = False) -> dict | None:
    """能逐轴挪动并核对数据范围，才允许重分外侧空白。

    整页比较两组图像的朝向时，每张图都须是定比图。整理单个组图的
    外框时，也可容纳同组的普通曲线，但要连同它们一起复核。
    """
    a = movable_grid(manifest, for_label=True)
    if a and len(a.mains) >= 4 and (allow_mixed or all(m.equal for m in a.mains)):
        return data_view(manifest)
    return None


def _axis_view(values: dict) -> tuple | None:
    aspect = values.get("aspect")
    if aspect not in ("auto", "equal"):
        # 清单里的数值比例也可能是下拉框的字符串，如 "1.0"。
        try:
            ratio = float(aspect)
        except (TypeError, ValueError, OverflowError):
            return None
        if isinstance(aspect, bool) or not math.isfinite(ratio) or ratio <= 0:
            return None
    view = [aspect]
    for axis in "xy":
        span = values.get(axis + "lim")
        scale = values.get(axis + "scale")
        inverted = values.get("invert_" + axis)
        if (
            not isinstance(span, list)
            or len(span) != 2
            or not fig._finite(*span)
            or span[0] == span[1]
            or not isinstance(scale, str)
            or not scale
            or inverted is not (span[0] > span[1])
        ):
            return None
        # 复制端点，防止工作进程原地更新清单时把前后两个值一起覆盖。
        view.extend((*span, scale, inverted))
    return tuple(view)


def data_view(manifest: dict) -> dict | None:
    """重画有可能反向修改数据范围（如 adjustable='datalim'），不能只比轴框。"""
    result = {}
    for e in manifest.get("elements") or []:
        role = e.get("role")
        if role not in ("axes", "colorbar") or (role == "axes" and e.get("is_colorbar")):
            continue
        fields = e.get("editable") or []
        values = {v.get("prop"): v.get("value") for v in fields}
        if len(values) != len(fields):
            return None
        if role == "axes":
            view = _axis_view(values)
            if view is None:
                return None
            result[e["gid"]] = view
        else:
            lo, hi, cmap = values.get("vmin"), values.get("vmax"), values.get("cmap")
            if not fig._finite(lo, hi) or lo >= hi or not isinstance(cmap, str) or not cmap:
                return None
            result[e["gid"]] = (values.get("orientation"), lo, hi, cmap)
    return result


DEFAULT_PAD_PT = 4.0
TIGHT_PAD_PT = 1.5
PAD_SAVING_MM = (DEFAULT_PAD_PT - TIGHT_PAD_PT) * 25.4 / 72.0


def _label_pads(manifest: dict) -> dict:
    return {
        e["gid"]: e.get("auto_labelpad_pt")
        for e in manifest.get("elements") or []
        if e.get("role") == "axis_label" and isinstance(e.get("gid"), str)
    }


@dataclass(frozen=True)
class LabelPadding:
    """在当前排版中试用较紧的轴标题间距。重画后既要确认生效，也要核对轴限。"""

    labels: tuple[str, ...]
    view: dict

    def apply(self, patches: list) -> list:
        out = [*patches]
        for g in self.labels:
            out.append({"gid": g, "prop": "labelpad", "value": round(TIGHT_PAD_PT, 2)})
        return out

    def matches(self, manifest: dict) -> bool:
        pads = _label_pads(manifest)
        return (
            all(pads.get(g) == TIGHT_PAD_PT for g in self.labels)
            and data_view(manifest) == self.view
        )


def label_padding(
    manifest: dict, patches: list, *, horizontal: bool, vertical: bool
) -> LabelPadding | None:
    """横向缺空间时只动纵轴标题。脚本手摆、定制间距、已有位置覆盖均保留。"""
    a = _independent_axes(manifest)
    if a is None or a.shared or a.colorbars:
        return None
    view = data_view(manifest)
    if not view:
        return None
    pads = _label_pads(manifest)
    manual = {p.get("gid") for p in patches if p.get("prop") in ("pos_frac", "labelpad")}
    labels = []
    for axis, needed in (("y", horizontal), ("x", vertical)):
        if not needed:
            continue
        group = [f"{m.gid}.{axis}label" for m in a.mains]
        present = [g for g in group if g in pads]
        if all(g not in manual and pads[g] == DEFAULT_PAD_PT for g in present):
            labels.extend(present)
    return LabelPadding(tuple(labels), view) if labels else None


def _boxes(a: fig.Analysis) -> dict[str, fig.Rect]:
    return {m.gid: m.plot for m in a.mains} | {bar.gid: bar.rect for bar in a.colorbars}


@dataclass(frozen=True)
class Motion:
    size: tuple[float, float]
    boxes: dict[str, fig.Rect]
    view: dict

    def matched(self, manifest: dict, tolerance: float) -> bool:
        """第一根轴、最后一根轴和外框都正确，也可能有中间的轴或色条没跟上。"""
        a = movable_grid(manifest, for_label=True)
        if a is None or a.size != self.size or data_view(manifest) != self.view:
            return False
        actual = _boxes(a)
        return actual.keys() == self.boxes.keys() and all(
            abs(x - y) <= tolerance
            for gid, box in self.boxes.items()
            for x, y in zip(box, actual[gid], strict=True)
        )


def room(margins: fig.Rect, label: tuple[float, float], pad: float, tolerance: float) -> bool:
    """既要放得下整幅图，也要在上侧或左侧至少留出一条序号带。"""
    left, top, _, _ = margins
    return min(margins) >= pad - tolerance and max(left - label[0], top - label[1]) >= pad


def propose(
    manifest: dict, margins: fig.Rect, label: tuple[float, float], pad: float
) -> Motion | None:
    """算两种避让，优先保面积，其次让中心少动。只交出一份候选供宿主实测。"""
    a = movable_grid(manifest, for_label=True)
    if a is None or min(a.size) <= 0 or not fig._finite(*margins, *label, pad):
        return None
    boxes = _boxes(a)
    view = data_view(manifest)
    if view is None or any(
        not all(math.isfinite(v) for v in rect) or rect[2] <= rect[0] or rect[3] <= rect[1]
        for rect in boxes.values()
    ):
        return None
    x, y, x1, y1 = fig._union([m.plot for m in a.mains])
    w, h = x1 - x, y1 - y
    left, top, right, bottom = margins

    def trial(extra_x, extra_y):
        # 轴以外的文字仍按原来的物理尺寸计算。缩小 dw 后，左沿可向右多移 dw。
        low_x, low_y = pad + extra_x - left, pad + extra_y - top
        high_x, high_y = right - pad, bottom - pad
        k = min(1.0, 1 + (high_x - low_x) / w, 1 + (high_y - low_y) / h)
        dw, dh = w * (1 - k), h * (1 - k)
        dx = min(high_x + dw, max(low_x, dw / 2))
        dy = min(high_y + dh, max(low_y, dh / 2))
        return k, -(abs(dx - dw / 2) + abs(dy - dh / 2)), dx, dy

    k, _, dx, dy = max(trial(label[0] + CLEARANCE_MM, 0), trial(0, label[1] + CLEARANCE_MM))
    if k < MIN_SCALE:
        return None
    shifted = {}
    for m in a.mains:
        rect = m.plot
        if k < 1 and min(rect[2] - rect[0], rect[3] - rect[1]) * k < MIN_SIDE_MM:
            return None
        shifted[m.gid] = [
            origin + (v - origin) * k + offset
            for v, origin, offset in zip(rect, (x, y, x, y), (dx, dy, dx, dy), strict=True)
        ]
    if a.colorbars:
        followers, _ = fig.follow(a, shifted)
        shifted.update(followers)
    return Motion(a.size, shifted, view)


def compact_motion(
    manifest: dict,
    patches: list,
    margins: fig.Rect,
    label: tuple[float, float],
    pad: float,
    tolerance: float,
) -> tuple[Motion | None, LabelPadding | None]:
    """原间距放不下时，只借用确实处于墨迹外沿的轴标题留白。

    先看单个方向。只选一份方案交给工作进程，实测没能收回空间就放弃。
    """
    plan = label_padding(manifest, patches, horizontal=True, vertical=True)
    if plan is None:
        return None, None
    a = fig.analyze(manifest)
    w, h = a.size
    gains: dict[str, set[int]] = {"y": set(), "x": set()}
    for e in manifest.get("elements") or []:
        gid = e.get("gid")
        if gid not in plan.labels:
            continue
        box = fig._rect(e.get("bbox"), a.size)
        if not box or box[2] <= box[0] or box[3] <= box[1]:
            continue
        axis = "y" if gid.endswith(".ylabel") else "x"
        edges = (box[0], box[1], w - box[2], h - box[3])
        for i in (0, 2) if axis == "y" else (1, 3):
            if abs(edges[i] - margins[i]) <= tolerance:
                gains[axis].add(i)

    for axes in ("y", "x", "yx"):
        if not all(gains[axis] for axis in axes):
            continue
        estimate = list(margins)
        for axis in axes:
            for edge in gains[axis]:
                estimate[edge] += PAD_SAVING_MM
        motion = propose(manifest, estimate, label, pad)
        if motion:
            chosen = tuple(g for g in plan.labels if any(g.endswith(f".{k}label") for k in axes))
            return motion, LabelPadding(chosen, plan.view)
    return None, None


def near_ink(
    box: list[float], ink: fig.Rect, start: tuple[float, float], label: tuple[float, float]
) -> tuple[float, float] | None:
    """优先落在上方，纵向放不下就靠左。仍留在本图范围内、墨迹底边之上。"""
    x, y = start
    w, h = label
    left, top, right, bottom = ink
    if top - y >= h + LABEL_GAP_MM:
        u, v = max(x, left), top - h - LABEL_GAP_MM
    else:
        u, v = left - w - LABEL_GAP_MM, max(y, top)
    u, v = round(u, 3), round(v, 3)
    if (
        x <= u <= min(right, box[0] + box[2]) - w
        and y <= v <= min(bottom, box[1] + box[3]) - h
        and max(u - x, v - y) >= LABEL_MOVE_MM
    ):
        return u, v
    return None
