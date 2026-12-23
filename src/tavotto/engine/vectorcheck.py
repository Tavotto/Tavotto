"""Agent 加的矢量元素：量过才交（ADR 0208 §四）。

在**导出载荷的几何**上量（`agentobjects.to_export_objects` + `rendercore.geometry`，与真正导出同一条路），
不拿求解器的输出验求解器。每一项给 `pass` / `fail` / `unknown`；量不了就是 `unknown`，**不冒充通过**。

- `anchor`：每个锚点，导出几何上的实际位置与目标（锚点在 `draw_manifest` / `data_points` 上重新解出 + 偏移）之差
  ≤ `RESIDUAL_MM`（0.1 pt）；
- `data`：不遮数据。数据元素的角色闭集用 `interference.DATA_ROLES`；有真实轮廓（`geometry.paths`）的按轮廓判
  （线段穿过 + 落在闭合填充里面）；只有外框的（`interference.BBOX_BASIS_ROLES`、没 geometry 的）与新对象相交 → `unknown`。
  箭头锚在数据 / 元素上的那一端允许伸进 `TIP_ALLOWANCE_MM`；描述里写了 `over_data: true` 的元素记 `waived`；
- `text`：不压字。与图里的文字（`interference.TEXT_ROLES` 的可见框）、本批的其它文字 / 形状比；彼此锚定的一对不算；
- `page`：不出页面；
- `journal`：期刊字号 / 线宽下限，直接跑 `preflight.run`（`font-too-small` / `font-below-absolute-floor` /
  `line-width-below-min`，两侧同源的判据，不另写）。

结果：`{"ok": 没有 fail, "verified": 没有 fail 也没有 unknown, "facts": [...]}`。
"""

from __future__ import annotations

import math
from typing import Any

from ..rendercore import geometry
from . import interference, labelavoid, preflight, vectorscene

#: 锚点残差上限：0.1 pt（0199 §六 的口径）
RESIDUAL_MM = 0.1 * 25.4 / 72.0
#: 箭头锚在数据上的那一端可以伸进数据区多少（ADR 0208 §十一 暂定数）
TIP_ALLOWANCE_MM = 1.5
#: 不压字：两个框在 x、y 上都重叠到这么多才算（与 `interference.MIN_OVERLAP_MM` 同一个数）
MIN_OVERLAP_MM = interference.MIN_OVERLAP_MM
#: 沿箭头杆取样的步长
SAMPLE_STEP_MM = 0.2
#: 「框住子图」的外框允许的最大圆角（mm）：再圆，四角会切进子图角上的标签
FRAME_MAX_CORNER_MM = 1.0
JOURNAL_CHECKS = ("font-too-small", "font-below-absolute-floor", "line-width-below-min")


class _Facts:
    def __init__(self) -> None:
        self.items: list[dict] = []

    def add(self, check: str, status: str, item: str | None = None, **detail: Any) -> None:
        f: dict[str, Any] = {"check": check, "status": status}
        if item is not None:
            f["item"] = item
        if detail:
            f["detail"] = detail
        self.items.append(f)


def _box(e: dict) -> tuple[float, float, float, float]:
    return (e["x_mm"], e["y_mm"], e["x_mm"] + e["w_mm"], e["y_mm"] + e["h_mm"])


_PT = 72.0 / 25.4  # mm → pt
_MM = 25.4 / 72.0  # pt → mm


def _arrow_geom_mm(e: dict) -> dict:
    """箭头的导出几何（端点、端型轮廓），换成画布毫米。`arrow_geometry` 的框与线宽都按 pt 算（与 `plan` 一致）：
    把毫米框直接喂进去会把端型放大 72 / 25.4 倍（Codex #2201）。"""
    g = geometry.arrow_geometry(e, e["w_mm"] * _PT, e["h_mm"] * _PT)

    def mm(p):
        return (e["x_mm"] + p[0] * _MM, e["y_mm"] + p[1] * _MM)

    return {
        "a": mm(g["a"]),
        "b": mm(g["b"]),
        "heads": [
            (_head_points(h, mm), which)
            for h, which in ((g["start_head"], "from"), (g["end_head"], "to"))
        ],
    }


def _head_points(head, mm) -> list[tuple[float, float]]:
    """端型几何（`geometry.head_geometry` 的形状）→ 轮廓上的点（画布毫米）。"""
    if head is None:
        return []
    if head[0] == "dot":
        _, cx, cy, r = head
        return [
            mm((cx + r * math.cos(2 * math.pi * k / 12), cy + r * math.sin(2 * math.pi * k / 12)))
            for k in range(12)
        ]
    pts = [mm(q) for q in head[1]]
    # 只有实心多边形（triangle / stealth / diamond）闭合；开口 V（open）与短线（bar）导出时是不闭合的折线
    # （`geometry.arrow_paths` 的 `polyline_segments(..., False)`），连回起点会多出一条并不存在的底边（Codex #2201）
    closed = head[0] == "poly"
    out: list[tuple[float, float]] = []
    for a, b in zip(pts, pts[1:] + (pts[:1] if closed else [])):
        out += _samples(a, b, 0.0, 0.0)
    return out or pts


def _path_heads(e: dict) -> list[tuple[list[tuple[float, float]], str]]:
    """开放路径两端的端型轮廓（画布毫米），与 `geometry.head_geometry` 同一个形状、同一个线宽口径（pt）。"""
    pts = _path_points(e)
    if len(pts) < 2:
        return []
    # 端型朝向按曲线在端点的切线：有手柄就看手柄，直线段看相邻锚点
    nodes = [n for sp in e["subpaths"] for n in sp["nodes"]]

    def handle(n: dict, key: str, tip: tuple, other: tuple) -> tuple:
        if not n.get(key):
            return other
        q = (e["x_mm"] + n[key][0] * e["w_mm"], e["y_mm"] + n[key][1] * e["h_mm"])
        return q if math.hypot(q[0] - tip[0], q[1] - tip[1]) > 1e-6 else other

    before = handle(nodes[-1], "in", pts[-1], pts[-2])
    after = handle(nodes[0], "out", pts[0], pts[1])
    sw = max(float(e.get("stroke_pt", 1.0)), 0.05)
    out = []
    for key, tip, prev, sign in (
        ("head_end", pts[-1], before, 1.0),
        ("head_start", pts[0], after, -1.0),
    ):
        kind = e.get(key)
        if not kind or kind == "none":
            continue
        a, b = (prev, tip) if sign > 0 else (tip, prev)
        dx, dy = (b[0] - a[0]) * _PT, (b[1] - a[1]) * _PT
        ln = math.hypot(dx, dy) or 1.0
        tip_pt = (tip[0] * _PT, tip[1] * _PT)
        which = "end" if sign > 0 else "start"
        head, _trim = geometry.head_geometry(
            kind, tip_pt, sign, (dx / ln, dy / ln), sw, geometry._head_size(e, which)
        )  # noqa: SLF001
        out.append(
            (_head_points(head, lambda q: (q[0] * _MM, q[1] * _MM)), "to" if sign > 0 else "from")
        )
    return out


def _arrow_ends(e: dict) -> tuple[tuple[float, float], tuple[float, float]]:
    g = _arrow_geom_mm(e)
    return g["a"], g["b"]


def _attach_point(e: dict, attach: str) -> tuple[float, float]:
    px, py = vectorscene.POINTS[attach]
    return (e["x_mm"] + px * e["w_mm"], e["y_mm"] + py * e["h_mm"])


def _path_points(e: dict) -> list[tuple[float, float]]:
    """导出载荷里路径的节点（画布毫米；Agent 的路径只有直线段，手柄不参与）。"""
    return [
        (e["x_mm"] + n["p"][0] * e["w_mm"], e["y_mm"] + n["p"][1] * e["h_mm"])
        for sp in e["subpaths"]
        for n in sp["nodes"]
    ]


def _path_polylines(e: dict) -> list[list[tuple[float, float]]]:
    """导出载荷里路径的**真实走向**（画布毫米）：每段按三次贝塞尔取样（有 `in` / `out` 手柄的才弯；没有就是直线），
    闭合子路径带上收尾那一段。核对占位用它——只取锚点会漏掉弧线鼓出去的部分（Codex #2220）。"""
    x0, y0, w, h = e["x_mm"], e["y_mm"], e["w_mm"], e["h_mm"]

    def mm(q):
        return (x0 + q[0] * w, y0 + q[1] * h)

    out = []
    for sp in e["subpaths"]:
        nodes = sp["nodes"]
        if not nodes:
            continue
        pairs = list(zip(nodes, nodes[1:])) + ([(nodes[-1], nodes[0])] if sp.get("closed") else [])
        line = [mm(nodes[0]["p"])]
        for a, b in pairs:
            p0, p3 = mm(a["p"]), mm(b["p"])
            if not a.get("out") and not b.get("in"):
                line.append(p3)
                continue
            p1, p2 = mm(a.get("out") or a["p"]), mm(b.get("in") or b["p"])
            for k in range(1, 17):
                t = k / 16
                u = 1 - t
                line.append(
                    (
                        u**3 * p0[0] + 3 * u * u * t * p1[0] + 3 * u * t * t * p2[0] + t**3 * p3[0],
                        u**3 * p0[1] + 3 * u * u * t * p1[1] + 3 * u * t * t * p2[1] + t**3 * p3[1],
                    )
                )
        out.append(line)
    return out


def _inside(polys: list[list[tuple[float, float]]], x: float, y: float) -> bool:
    """奇偶规则：点在不在这组闭合折线围出来的区域里。"""
    inside = False
    for poly in polys:
        for (ax, ay), (bx, by) in zip(poly, poly[1:] + poly[:1]):
            if (ay > y) != (by > y) and x < ax + (bx - ax) * (y - ay) / (by - ay):
                inside = not inside
    return inside


def _fill_samples(polys, bounds) -> list[tuple[float, float]]:
    """闭合且有填充的区域内部的格点（最多约 4000 个，步长随面积放大）：填充的路径压字 / 出页按整块算。"""
    x0, y0, x1, y1 = bounds
    area = max((x1 - x0) * (y1 - y0), 1e-9)
    step = max(0.5, math.sqrt(area / 4000))
    out = []
    y = y0 + step / 2
    while y < y1:
        x = x0 + step / 2
        while x < x1:
            if _inside(polys, x, y):
                out.append((x, y))
            x += step
        y += step
    return out


def _rect_samples(box) -> list[tuple[float, float]]:
    """一个框的边与内部格点（旋转过的框换成点再转，判出页 / 压字）。"""
    x0, y0, x1, y1 = box
    corners = [(x0, y0), (x1, y0), (x1, y1), (x0, y1)]
    out: list[tuple[float, float]] = []
    for a, b in zip(corners, corners[1:] + corners[:1]):
        out += _samples(a, b, 0.0, 0.0)
    return out + _fill_samples([corners], box)


def _rotate_points(pts, e: dict) -> list[tuple[float, float]]:
    """绕对象框中心顺时针转 `rotation_deg`（画布 y 朝下，与导出 `plan._object_transform` 同一个方向）。"""
    deg = float(e.get("rotation_deg") or 0.0)
    if not deg:
        return list(pts)
    cx, cy = e["x_mm"] + e["w_mm"] / 2, e["y_mm"] + e["h_mm"] / 2
    c, sn = math.cos(math.radians(deg)), math.sin(math.radians(deg))
    return [(cx + (x - cx) * c - (y - cy) * sn, cy + (x - cx) * sn + (y - cy) * c) for x, y in pts]


def _actual(e: dict, role: str, attach: str, node: int | None = None) -> tuple[float, float]:
    if role == "node":
        return _path_points(e)[node]  # type: ignore[index]
    if e["type"] == "arrow":
        a, b = _arrow_ends(e)
        return a if role == "from" else b
    return _attach_point(e, attach)


def _samples(a, b, skip_start: float, skip_end: float) -> list[tuple[float, float]]:
    length = math.hypot(b[0] - a[0], b[1] - a[1])
    if length <= 1e-9:
        return [a]
    n = max(1, int(length / SAMPLE_STEP_MM))
    out = []
    for i in range(n + 1):
        d = length * i / n
        if d < skip_start or d > length - skip_end:
            continue
        t = d / length
        out.append((a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t))
    return out


def _point_in_closed(paths: list, x: float, y: float) -> bool:
    """点在任一闭合路径里（奇偶规则）：柱子、填充区这类面，整个落在里面时线段穿越判不出来。"""
    for path in paths or []:
        if not isinstance(path, dict) or not path.get("closed"):
            continue
        pts = [p for p in path.get("points") or [] if isinstance(p, (list, tuple)) and len(p) == 2]
        inside = False
        for (ax, ay), (bx, by) in zip(pts, pts[1:] + pts[:1]):
            if (ay > y) != (by > y) and x < (bx - ax) * (y - ay) / ((by - ay) or 1e-300) + ax:
                inside = not inside
        if inside:
            return True
    return False


class _PanelFrac:
    """画布毫米 → 这个子图的图幅分数（只对没旋转、没翻转的子图；变换过的回 None）。"""

    def __init__(self, panel: dict):
        self.ok = not (
            vectorscene.panel_rotation(panel) or panel.get("flipH") or panel.get("flipV")
        )
        self.full = vectorscene.panel_full_rect(panel)
        self.box = (panel["x"], panel["y"], panel["x"] + panel["w"], panel["y"] + panel["h"])

    def rect(self, r):
        fx, fy, fw, fh = self.full
        return ((r[0] - fx) / fw, (r[1] - fy) / fh, (r[2] - fx) / fw, (r[3] - fy) / fh)

    def point(self, p):
        fx, fy, fw, fh = self.full
        return ((p[0] - fx) / fw, (p[1] - fy) / fh)


def _overlaps(a, b, margin: float) -> bool:
    return (
        min(a[2], b[2]) - max(a[0], b[0]) >= margin and min(a[3], b[3]) - max(a[1], b[1]) >= margin
    )


def _touch(a, b) -> bool:
    """闭区间相交：竖直 / 水平的箭头外接框宽或高为 0，严格相交会把它整根漏掉。"""
    return min(a[2], b[2]) >= max(a[0], b[0]) and min(a[3], b[3]) >= max(a[1], b[1])


def check(
    solved: dict,
    objects: list[dict],
    panels: dict,
    items: list,
    *,
    page: dict | None = None,
    profile: dict | None = None,
    existing_texts: list[dict] | None = None,
    anchored_to: list[tuple[str, str]] | None = None,
    anchor_boxes: dict[str, tuple[float, float, float, float]] | None = None,
) -> dict:
    """`anchored_to`：`[(对象 id, 它的 `item` 锚点指向的对象 id)]`——桌面 / 插件的编辑路径没有求解记录（`solved["anchors"]` 为空），
    标签锚在谁身上靠对象上持久的锚点（`anchor.anchors[].item.id`）补进来；和求解记录里的 `item` 锚点同一个用处（锚定目标互相不算压字；容器标签）。
    `anchor_boxes`：`{对象 id: (x0, y0, x1, y1)}`——`anchored_to` 里指向**这次没改动**的对象（不在 `objects` 里）的外接框；
    后续编辑只挪容器 / 改填充时，没动的标签（`existing_texts`，名字 `canvas:<id>`）和它的锚定目标靠这个继续被认作容器标签。
    `existing_texts`：画布上**已有**的文字对象（文档对象，`x/y/w/h` 毫米），新元素不许压它们（Codex #2204）。

    `solved` 是 `vectorscene.solve` 的结果，`objects` 是同一批对象**校验过**的样子（`agentobjects` 换过 id，
    顺序不变）。`items` 是原描述（取 `over_data` 与锚点种类）。"""
    from . import agentobjects

    facts = _Facts()
    exports = agentobjects.to_export_objects(objects)
    names = [o["id"] for o in solved["objects"]]
    by_name = dict(zip(names, exports))
    spec = {it.get("name"): it for it in items if isinstance(it, dict)}
    for local, item in (solved.get("member_of") or {}).items():
        spec[local] = spec.get(item, {})

    # ---- anchor：在导出几何上重新解锚点
    ctx = vectorscene._Ctx(panels)
    ctx.items = {n: (e["x_mm"], e["y_mm"], e["w_mm"], e["h_mm"]) for n, e in by_name.items()}
    ctx.items.update({n: r["box"] for n, r in (solved.get("repeats") or {}).items()})
    for rec in solved["anchors"]:
        e = by_name[rec["item"]]
        try:
            tx, ty = vectorscene.resolve_anchor(rec["anchor"], ctx, rec["item"])
        except vectorscene.SceneError as exc:
            facts.add("anchor", "unknown", rec["item"], role=rec["role"], reason=exc.code)
            continue
        tx, ty = tx + rec["offset_mm"][0], ty + rec["offset_mm"][1]
        ax, ay = _actual(e, rec["role"], rec["attach"], rec.get("node"))
        res = math.hypot(ax - tx, ay - ty)
        facts.add(
            "anchor",
            "pass" if res <= RESIDUAL_MM else "fail",
            rec["item"],
            role=rec["role"],
            residual_mm=round(res, 6),
        )

    # ---- 每个对象在画布上占的地方（导出几何）：文字 / 有填充的形状 = 框；箭头 / 路径 / 只有描边的形状 = 沿线的取样点 +
    #      端型轮廓，每个点按半个线宽外扩。`full` 给页面与压字核对；`data` 在锚到数据 / 元素的那一端让出尖端余量
    #      （端型落在余量里的也让出），给不遮数据核对。
    def footprint(name: str, e: dict) -> dict:
        half = max(float(e.get("stroke_pt", 0.0)) * _MM / 2, 0.05)
        if e["type"] == "shape" and not e.get("fill"):
            pts = _rotate_points(_outline_samples(e), e)  # 只有描边：占的是那一圈线，不是整个框
            return {"kind": "points", "full": pts, "data": pts, "half": half}
        it = spec.get(name, {})

        def soft(key: str) -> float:
            anchor = (it.get(key) or {}).get("anchor")
            return (
                TIP_ALLOWANCE_MM
                if isinstance(anchor, dict) and next(iter(anchor), None) in ("data", "element")
                else 0.0
            )

        if e["type"] == "path":
            pts = _path_points(e)
            polys = _path_polylines(e)
            full: list[tuple[float, float]] = []
            for line in polys:
                for p0, p1 in zip(line, line[1:]):
                    full += _samples(p0, p1, 0.0, 0.0)
            ends = {"from": pts[0], "to": pts[-1]} if pts else {}
            # 锚定端让出尖端余量：按到端点的距离让（弧线上的取样点也照样让），不再只看第一 / 最后一段
            data = [
                q
                for q in full
                if not any(
                    soft(k) and math.hypot(q[0] - ends[k][0], q[1] - ends[k][1]) <= soft(k)
                    for k in ends
                )
            ]
            if e.get("fill") and all(sp.get("closed") for sp in e["subpaths"]) and full:
                inner = _fill_samples(polys, _bounds(full))
                full += inner
                data += inner
            heads = _path_heads(e)
        elif e["type"] == "arrow":
            g = _arrow_geom_mm(e)
            full = _samples(g["a"], g["b"], 0.0, 0.0)
            data = _samples(g["a"], g["b"], soft("from"), soft("to"))
            ends = {"from": g["a"], "to": g["b"]}
            heads = g["heads"]
        else:
            if not e.get("rotation_deg"):
                return {"kind": "rect", "full": _box(e), "data": _box(e), "half": 0.0}
            if e["type"] == "shape" and e.get("shape") == "ellipse":
                # 有填充的椭圆按椭圆本身（轮廓 + 内部格点）转：转外接框会把圆的四角算进来，误判出页（Codex #2220）
                ring = _outline_samples(e)
                pts = ring + _fill_samples([ring], _box(e))
            else:
                pts = _rect_samples(_box(e))
            pts = _rotate_points(pts, e)
            return {"kind": "points", "full": pts, "data": pts, "half": 0.05}
        for hp, which in heads:
            full += hp
            tip, allow = ends.get(which), soft(which)
            data += [
                q
                for q in hp
                if not (allow and tip and math.hypot(q[0] - tip[0], q[1] - tip[1]) <= allow)
            ]
        return {
            "kind": "points",
            "full": _rotate_points(full or list(ends.values()), e),
            "data": _rotate_points(data, e),
            "half": half,
        }

    feet = {n: footprint(n, e) for n, e in by_name.items()}

    # ---- data：不遮数据
    for pid, p in panels.items():
        pf = _PanelFrac(p["panel"])
        elements = (p.get("draw_manifest") or {}).get("elements", [])
        for name, ft in feet.items():
            kind, foot, half = ft["kind"], ft["data"], ft["half"]
            if spec.get(name, {}).get("over_data") is True:
                facts.add("data", "waived", name, panel=pid)
                continue
            whole = ft["full"] if kind == "rect" else _bounds(ft["full"], ft["half"])
            if not _touch(whole, pf.box):
                continue  # 不在这个子图上
            if kind == "points" and not foot:
                # 很短的箭头 / 连线：除了锚定端允许的尖端余量，没有别的部分可能碰到数据
                facts.add("data", "pass", name, panel=pid, reason="within_tip_allowance")
                continue
            if not pf.ok:
                facts.add("data", "unknown", name, panel=pid, reason="panel_transformed")
                continue
            hit, unknown = [], []
            for el in elements:
                if el.get("role") not in interference.DATA_ROLES or not interference.is_visible(el):
                    continue
                vis = interference.visible_rect(el)
                paths = (el.get("geometry") or {}).get("paths")
                if el.get("role") in interference.BBOX_BASIS_ROLES or not paths:
                    if vis is not None and _foot_touches_rect(kind, foot, pf, vis, half):
                        unknown.append(el["gid"])
                    continue
                if _foot_hits(kind, foot, pf, paths, half):
                    hit.append(el["gid"])
            if hit:
                facts.add("data", "fail", name, panel=pid, gids=hit)
            elif unknown:
                facts.add("data", "unknown", name, panel=pid, gids=unknown, reason="no_geometry")
            else:
                facts.add("data", "pass", name, panel=pid)

    # ---- text：不压字
    linked = {
        (a["item"], a["anchor"]["item"].get("name"))
        for a in solved["anchors"]
        if "item" in a["anchor"]
    }
    anchored = set(
        linked
    )  # 只有正向：条目 → 它的 `item` 锚点指向的对象（标签锚在谁上）；`linked` 另含反向，只用来放过互相挨着的
    # 编辑路径补进来的锚点只喂「容器标签」判断，**不**进 `linked`：箭头锚在标签上照旧会判穿过标签、标签压在自己的目标上（轮廓 / 部分重叠）照旧判压
    anchored |= {(a, b) for a, b in (anchored_to or [])}
    linked |= {(b, a) for a, b in linked}
    texts: list[tuple[str, tuple]] = []
    for pid, p in panels.items():
        pf = _PanelFrac(p["panel"])
        if not pf.ok:
            continue
        for el in (p.get("draw_manifest") or {}).get("elements", []):
            if el.get("role") in interference.TEXT_ROLES:
                r = interference.visible_rect(el)
                if r is not None:
                    x0, y0, x1, y1 = r
                    fx, fy, fw, fh = pf.full
                    texts.append(
                        (
                            f"{pid}:{el['gid']}",
                            (fx + x0 * fw, fy + y0 * fh, fx + x1 * fw, fy + y1 * fh),
                        )
                    )
    for name, e in by_name.items():
        if e["type"] == "text":
            texts.append((name, _box(e)))
    for o in existing_texts or []:
        texts.append((f"canvas:{o.get('id')}", _doc_box(o)))
    # 故意框住子图的外框（只有描边的形状 / `box`，外接框把整张子图包在里面）：子图自己的文字（轴标签、刻度）贴着图框，
    # 外框的线不可避免地靠近它们——这是「框住」的本意，不是压字；对这几张子图的文字豁免（记 `waived`），别逼外框挪歪
    panel_rects = {
        pid: (pf.full[0], pf.full[1], pf.full[0] + pf.full[2], pf.full[1] + pf.full[3])
        for pid, p in panels.items()
        if (pf := _PanelFrac(p["panel"])).ok
    }

    def framed_panels(name: str) -> set[str]:
        e = by_name[name]
        # 只给**轴对齐、没旋转的矩形**（圆角 ≤ FRAME_MAX_CORNER_MM）：它的描边路径就是外接框的四条边，「完全在子图外接框之外
        # 或与之重合」靠外接框包住子图就够了。椭圆 / 多边形 / 路径 / 旋转过的，轮廓会穿过子图内部压到标签，照旧核。
        if (
            e["type"] != "shape"
            or e.get("fill")
            or e.get("shape") != "rect"
            or e.get("rotation_deg")
            or float(e.get("corner_radius_mm") or 0.0) > FRAME_MAX_CORNER_MM
        ):
            return set()
        x0, y0, x1, y1 = _box(e)
        return {
            pid
            for pid, (a, b, c, d) in panel_rects.items()
            if x0 <= a + 1e-9 and y0 <= b + 1e-9 and x1 >= c - 1e-9 and y1 >= d - 1e-9
        }

    def in_shape_interior(e: dict, pts: list[tuple[float, float]]) -> bool:
        """点都在这个（没旋转的）椭圆 / 矩形、或闭合曲线的内部，离轮廓 ≥ 半个线宽 + 0.1 mm。别的形状一律 False。
        判据在 `labelavoid.in_interior` / `in_ring` / `check_inset`：让位放置与这里共用同一份（单一出处）。"""
        if e["type"] == "path":
            polys = _path_polylines(e)
            return len(polys) == 1 and labelavoid.in_ring(
                pts, polys[0], labelavoid.check_inset(e.get("stroke_pt", 0.0))
            )
        x0, y0, x1, y1 = _box(e)
        return labelavoid.in_interior(
            pts,
            (x0, y0, x1 - x0, y1 - y0),
            e.get("shape"),
            labelavoid.check_inset(e.get("stroke_pt", 0.0)),
        )

    def target_box(tid: str) -> tuple[float, float, float, float] | None:
        if tid in by_name:
            return _box(by_name[tid])
        return (anchor_boxes or {}).get(tid)

    def container_label(shape_name: str, text_name: str, r: tuple) -> bool:
        """锚在对象上的标签整个落在一个**包着它的锚定目标**的填充形状（椭圆 / 矩形）里面——这个形状本身不算压字：
        「细胞核」写在核里、写在包着核的细胞质里，是画机理图的本意。只放行这一种：文字得是锚在某个对象上的（没锚的文字放在形状里照旧判压），
        形状得把锚定目标整个包住，文字不能压形状的轮廓（离轮廓 ≥ 半个线宽）；形状里别的零件自己的占位照旧核，不受影响。
        文字可以是这次改动的（`by_name` 里的文字对象），也可以是没动的（`existing_texts`，名字 `canvas:<id>`）；锚定目标可以是没动的（`anchor_boxes`）。"""
        e = by_name.get(shape_name)
        t = by_name.get(text_name)
        is_text = (t is not None and t["type"] == "text") or (
            t is None and text_name.startswith("canvas:")
        )
        if (
            e is None
            or not is_text
            or not e.get("fill")
            or e.get("rotation_deg")
            or not (
                (e["type"] == "shape" and e.get("shape") in ("ellipse", "rect"))
                or (e["type"] == "path" and all(sp.get("closed") for sp in e["subpaths"]))
            )
        ):
            return False
        corners = [(r[0], r[1]), (r[2], r[1]), (r[0], r[3]), (r[2], r[3])]
        if not in_shape_interior(e, corners):
            return False
        for a, target in anchored:
            if a != text_name:
                continue
            if (
                target == shape_name
            ):  # 标签写在自己的锚定目标里面（整个在内部、离轮廓有余量，上面已核）
                return True
            tb = target_box(target)
            if tb is None:
                continue
            tx0, ty0, tx1, ty1 = tb
            if in_shape_interior(e, [(tx0, ty0), (tx1, ty0), (tx0, ty1), (tx1, ty1)]):
                return True
        return False

    for name, ft in feet.items():
        kind, foot, half = ft["kind"], ft["full"], ft["half"]
        clash = []
        waived = []
        framed = framed_panels(name) if name in by_name else set()
        for other, r in texts:
            if other == name or (name, other) in linked:
                continue
            if (kind == "rect" or by_name[name]["type"] == "path") and container_label(
                name, other, r
            ):
                continue
            if framed and other.split(":", 1)[0] in framed:
                if (
                    _overlaps(foot, r, MIN_OVERLAP_MM)
                    if kind == "rect"
                    else any(_dist_to_rect(x, y, r) < half for x, y in foot)
                ):
                    waived.append(other)
                continue
            if kind == "rect":
                if _overlaps(foot, r, MIN_OVERLAP_MM):
                    clash.append(other)
            elif any(
                _dist_to_rect(x, y, r) < half for x, y in foot
            ):  # 描边是圆头：按点到框的距离判
                clash.append(other)
        if clash:
            facts.add("text", "fail", name, **{"with": clash})
        elif waived:
            facts.add("text", "waived", name, framed_panel_text=waived)
        else:
            facts.add("text", "pass", name)

    # ---- page：不出页面
    if page:
        for name, ft in feet.items():
            b = ft["full"] if ft["kind"] == "rect" else _bounds(ft["full"], ft["half"])
            inside = (
                b[0] >= -1e-9
                and b[1] >= -1e-9
                and b[2] <= page["w"] + 1e-9
                and b[3] <= page["h"] + 1e-9
            )
            if inside:
                facts.add("page", "pass", name)
            else:
                # 说清是哪一边超出多少（`at` 取的是中心还是左上角这类误会，Agent 只看检查名与对象 id 看不出来）
                over = {
                    side: round(v, 2)
                    for side, v in (
                        ("left", -b[0]),
                        ("top", -b[1]),
                        ("right", b[2] - page["w"]),
                        ("bottom", b[3] - page["h"]),
                    )
                    if v > 1e-9
                }
                facts.add(
                    "page",
                    "fail",
                    name,
                    page_mm=[page["w"], page["h"]],
                    bounds_mm=[round(v, 2) for v in b],
                    overflow_mm=over,
                )

    # ---- journal：期刊字号 / 线宽（预检同一套判据）
    if profile is not None:
        from .agentobjects import table  # noqa: F401 — 保证字段表可读（与校验同一份）

        spec_pf = {
            "page": {
                "w_mm": (page or {}).get("w", 1e4),
                "h_mm": (page or {}).get("h", 1e4),
                "margin_mm": 0,
            },
            "panels": [],
            "texts": [
                {
                    "id": n,
                    "text": e["text"],
                    "size_pt": e["size_pt"],
                    "bold": e["bold"],
                    "font_family": e.get("font_family") or vectorscene.CANVAS_TEXT_DEFAULT_FAMILY,
                    "rect_mm": [e["x_mm"], e["y_mm"], e["w_mm"], e["h_mm"]],
                    "hidden": False,
                }
                for n, e in by_name.items()
                if e["type"] == "text"
            ],
            "objects": [
                {
                    "id": n,
                    "type": e["type"],
                    "rect_mm": [e["x_mm"], e["y_mm"], e["w_mm"], e["h_mm"]],
                    "hidden": False,
                    **(
                        {"stroke_pt": e["stroke_pt"]}
                        if e["type"] in ("arrow", "shape", "path") and e.get("stroke") is not False
                        else {}
                    ),
                }
                for n, e in by_name.items()
            ],
        }
        issues = {i["id"]: i for i in preflight.run(spec_pf, profile) if i["id"] in JOURNAL_CHECKS}
        for name in by_name:
            bad = [cid for cid, i in issues.items() if name in i.get("object_ids", [])]
            facts.add(
                "journal", "fail" if bad else "pass", name, **({"checks": bad} if bad else {})
            )

    # ---- fit：框住的目标都在框里
    for fit in solved.get("fits") or []:
        e = by_name[fit["item"]]
        b = _box(e)
        outside = [
            i
            for i, t in enumerate(fit["boxes"])
            if not (
                t[0] >= b[0] - 1e-9
                and t[1] >= b[1] - 1e-9
                and t[2] <= b[2] + 1e-9
                and t[3] <= b[3] + 1e-9
            )
        ]
        facts.add(
            "fit",
            "fail" if outside else "pass",
            fit["item"],
            **({"outside": outside} if outside else {}),
        )

    # ---- style：与原图一致（字体族同一类；ADR 0208 §四 第 8 条）
    figure_family = vectorscene._figure_family(panels)  # noqa: SLF001
    has_text = any(
        el.get("role") in interference.TEXT_ROLES
        for p in panels.values()
        for el in (p.get("draw_manifest") or {}).get("elements", [])
    )
    for name, e in by_name.items():
        if e["type"] != "text":
            continue
        if not has_text:
            facts.add("style", "unknown", name, reason="no_figure_text")
            continue
        fam = vectorscene.family_class(
            e.get("font_family") or vectorscene.CANVAS_TEXT_DEFAULT_FAMILY
        )
        facts.add(
            "style",
            "pass" if fam == figure_family else "fail",
            name,
            **({} if fam == figure_family else {"family": fam, "figure": figure_family}),
        )

    statuses = {f["status"] for f in facts.items}
    return {
        "ok": "fail" not in statuses,
        "verified": not ({"fail", "unknown"} & statuses),
        "facts": facts.items,
    }


def _outline_samples(e: dict) -> list[tuple[float, float]]:
    x0, y0, x1, y1 = _box(e)
    if e.get("shape") == "ellipse":
        cx, cy, rx, ry = (x0 + x1) / 2, (y0 + y1) / 2, (x1 - x0) / 2, (y1 - y0) / 2
        n = max(16, int(2 * math.pi * max(rx, ry) / SAMPLE_STEP_MM))
        return [
            (cx + rx * math.cos(2 * math.pi * i / n), cy + ry * math.sin(2 * math.pi * i / n))
            for i in range(n)
        ]
    corners = [(x0, y0), (x1, y0), (x1, y1), (x0, y1)]
    out: list[tuple[float, float]] = []
    for a, b in zip(corners, corners[1:] + corners[:1]):
        out += _samples(a, b, 0.0, 0.0)
    return out


def _doc_box(o: dict) -> tuple[float, float, float, float]:
    """文档对象（`x/y/w/h` 毫米、`rotationDeg` 绕中心顺时针）→ 画布上的外接框。"""
    x, y, w, h = (float(o.get(k, 0.0)) for k in ("x", "y", "w", "h"))
    deg = float(o.get("rotationDeg") or 0.0)
    if not deg:
        return (x, y, x + w, y + h)
    t = math.radians(deg)
    hw = (abs(w * math.cos(t)) + abs(h * math.sin(t))) / 2
    hh = (abs(w * math.sin(t)) + abs(h * math.cos(t))) / 2
    cx, cy = x + w / 2, y + h / 2
    return (cx - hw, cy - hh, cx + hw, cy + hh)


def _dist_to_rect(x: float, y: float, r) -> float:
    """点到矩形（x0, y0, x1, y1）的距离；在框里为 0。"""
    dx = max(r[0] - x, 0.0, x - r[2])
    dy = max(r[1] - y, 0.0, y - r[3])
    return math.hypot(dx, dy)


def _bounds(points, half: float = 0.0) -> tuple[float, float, float, float]:
    """取样点的外接框，按半个线宽外扩（画出来的描边比中线宽）。"""
    xs, ys = [p[0] for p in points], [p[1] for p in points]
    return (min(xs) - half, min(ys) - half, max(xs) + half, max(ys) + half)


def _foot_touches_rect(kind: str, foot, pf: _PanelFrac, vis, half: float = 0.05) -> bool:
    """只有外框的数据元素：占位本身（框，或沿线的取样点）碰到它的可见框才算「量不了」——
    用整体外接范围会把「框住一整张子图」的描边框判成碰到里面所有的柱子。"""
    if kind == "rect":
        return _touch(pf.rect(foot), vis)
    return any(_touch(pf.rect((x - half, y - half, x + half, y + half)), vis) for x, y in foot)


def _foot_hits(kind: str, foot, pf: _PanelFrac, paths: list, half: float = 0.05) -> bool:
    if kind == "rect":
        r = pf.rect(foot)
        cx, cy = (r[0] + r[2]) / 2, (r[1] + r[3]) / 2
        return interference._segments_hit_rect(paths, r) or _point_in_closed(paths, cx, cy)  # noqa: SLF001
    for x, y in foot:  # 每个取样点按半个线宽外扩
        r = pf.rect((x - half, y - half, x + half, y + half))
        if interference._segments_hit_rect(paths, r) or _point_in_closed(
            paths, (r[0] + r[2]) / 2, (r[1] + r[3]) / 2
        ):  # noqa: SLF001
            return True
    return False
