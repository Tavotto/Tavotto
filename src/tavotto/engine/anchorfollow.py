"""引线跟随（ADR 0208 §六、ADR 0223 §二之二 第 5 条）：对象移动 / 改尺寸之后，锚在它上面的箭头、连接线、标签跟着重新对准。

与前端 `web/src/lib/anchorFollow.ts` 严格同源，黄金样本 `tests/golden/anchor_follow_vectors.json`。

规则只有一条：**目标上的锚点移动了多少，端点就移动多少**（位移 = 改后锚点 − 改前锚点）。不按 `offset_mm` 重新求解，
所以用户手动挪过的引线保留挪过的偏移，不会被弹回最初的位置。

* 只有目标真的动了才处理；只拖引线自己，不动它。
* 有两端的（箭头、连接线、括号）：两端各自跟各自的目标；没动的一端留在原处。
* 只有一个落点的（文字、形状）：这一步里它自己也被移动过（整组拖动、多选对齐）就以那次移动为准，不再挪第二次。
* **画在目标里面的形状**（自己的中心落在目标里，如膜上的蛋白）改尺寸时不跟锚着的那条边（维护者 2026-12-23）：原来居中的方向
  保持居中；不居中的方向，目标只是变大变小就不动，整体移动了才跟。顶在边上 / 外面的形状、箭头和文字照旧跟锚点；示意图框是容器，
  不算「里面」，框里的东西照旧跟框的锚点。
* `fixed`：调用方点名放好的对象，一律不碰。目标被删、锁定的引线也不动。
* 图里的数据点 / 元素：按子图完整显示框的线性映射跟（裁剪不挪内容，所以裁剪时不动）；转向 / 翻转变了的不猜。
  「原来指着哪」按落点反推，落点 = 对象上**贴锚点的那个方位点**（持久锚点的 `attach`），不是外接框中心。
* 连接线写回时的外接框按曲线实际范围算（`vectorgeom.fit_path_box`），手动弯过的线不会被节点框压平。
"""

from __future__ import annotations

from collections.abc import Iterable

from .vectorgeom import fit_path_box, path_to_mm, rotate_about, rotated_box
from .vectorscene import POINTS, panel_full_rect

XY = tuple[float, float]
_EPS = 1e-6
#: 引线自己的几何字段：跟随只写这些
GEOMETRY = ("x", "y", "w", "h", "rotationDeg", "start", "end", "subpaths")


def entries_of(o: object) -> list[dict]:
    a = o.get("anchor") if isinstance(o, dict) else None
    lst = a.get("anchors") if isinstance(a, dict) else None
    return [e for e in lst if isinstance(e, dict)] if isinstance(lst, list) else []


def _boxed(o: object) -> bool:
    return isinstance(o, dict) and all(
        isinstance(o.get(k), (int, float)) and not isinstance(o.get(k), bool)
        for k in ("x", "y", "w", "h")
    )


def _in_group(o: dict, gid: str) -> bool:
    return o.get("groupId") == gid or gid in (o.get("groupPath") or [])


def target_ids(e: dict, objects: Iterable[dict]) -> list[str]:
    """一条锚点指向的对象 id；组 = 组里不是引线 / 标签的成员（全是的话就取全部）。"""
    item = e.get("item")
    if isinstance(item, dict):
        gid = item.get("group")
        if isinstance(gid, str):
            members = [o for o in objects if isinstance(o, dict) and _in_group(o, gid)]
            solid = [o for o in members if not entries_of(o)]
            return [o["id"] for o in (solid or members)]
        tid = item.get("id") if isinstance(item.get("id"), str) else item.get("local_id")
        return [tid] if isinstance(tid, str) else []
    for kind, key in (("panel", "id"), ("element", "panel"), ("data", "panel")):
        spec = e.get(kind)
        if isinstance(spec, dict):
            return [spec[key]] if isinstance(spec.get(key), str) else []
    return []


def _at(box: tuple[float, float, float, float], point: object) -> XY:
    px, py = POINTS.get(point if isinstance(point, str) else "center", POINTS["center"])
    return (box[0] + px * box[2], box[1] + py * box[3])


def _union(objs: list[dict]) -> tuple[float, float, float, float]:
    bs = [rotated_box(o) for o in objs]
    x0, y0 = min(b[0] for b in bs), min(b[1] for b in bs)
    return (x0, y0, max(b[0] + b[2] for b in bs) - x0, max(b[1] + b[3] for b in bs) - y0)


def _offset(e: dict) -> XY:
    v = e.get("offset_mm")
    return (
        (float(v[0]), float(v[1])) if isinstance(v, (list, tuple)) and len(v) == 2 else (0.0, 0.0)
    )


def _turn(p: dict) -> tuple:
    return (p.get("rotation") or 0, bool(p.get("flipH")), bool(p.get("flipV")))


def _shift_in_panel(a: dict, b: dict, p: XY) -> XY:
    """子图里的一点 `p`（改前的页面坐标）随子图移动 / 缩放的位移。"""
    if _turn(a) != _turn(b):
        return (0.0, 0.0)
    if any(_turn(a)):
        if abs(a["w"] - b["w"]) > _EPS or abs(a["h"] - b["h"]) > _EPS:
            return (0.0, 0.0)
        return (b["x"] - a["x"], b["y"] - a["y"])
    fa, fb = panel_full_rect(a), panel_full_rect(b)
    if fa[2] <= 0 or fa[3] <= 0:
        return (0.0, 0.0)
    return (
        fb[0] + (p[0] - fa[0]) / fa[2] * fb[2] - p[0],
        fb[1] + (p[1] - fa[1]) / fa[3] * fb[3] - p[1],
    )


def _attach_point(o: dict, e: dict) -> XY:
    """单落点对象（文字、形状）贴在锚点上的那一点（页面 mm，转过的按转过的算）。
    旧锚点没记 `attach`：文字按对齐方向认左 / 右 / 中，别的取中心。"""
    name = e.get("attach")
    if name not in POINTS:
        text = o.get("type") == "text"
        name = {"left": "w", "right": "e"}.get(o.get("align"), "center") if text else "center"
    box = (o["x"], o["y"], o["w"], o["h"])
    c = (o["x"] + o["w"] / 2, o["y"] + o["h"] / 2)
    return rotate_about(_at(box, name), c, float(o.get("rotationDeg") or 0.0))


#: 形状中心与目标中心差多少以内算「原来居中」（mm）
_CENTERED = 0.05


def _slide(a0: float, a1: float, b0: float, b1: float) -> float:
    """目标一个方向上的两条边各挪了多少 → 里面不居中的形状挪多少：两边同向 = 整体移动，跟挪得少的那边；否则只是改尺寸，不动。"""
    lo, hi = b0 - a0, (b0 + b1) - (a0 + a1)
    return 0.0 if lo * hi <= 0 else min(lo, hi, key=abs)


def _place_inside(o: dict, base: dict, a: tuple, b: tuple) -> dict | None:
    """画在目标里面的形状的新位置（`a` / `b` = 目标改前 / 改后的外接框）；不在里面 = None。"""
    c = (base["x"] + base["w"] / 2, base["y"] + base["h"] / 2)
    if not all(a[k] + _EPS < c[k] < a[k] + a[k + 2] - _EPS for k in (0, 1)):
        return None
    out = {}
    for k, (pos, size) in enumerate((("x", "w"), ("y", "h"))):
        if abs(c[k] - (a[k] + a[k + 2] / 2)) <= _CENTERED:
            mid = c[k] + (b[k] + b[k + 2] / 2) - (a[k] + a[k + 2] / 2)
            out[pos] = round(mid - o[size] / 2, 6)
        else:
            out[pos] = round(base[pos] + _slide(a[k], a[k + 2], b[k], b[k + 2]), 6)
    return out


def _arrow_ends(o: dict) -> list[XY]:
    c = (o["x"] + o["w"] / 2, o["y"] + o["h"] / 2)
    deg = float(o.get("rotationDeg") or 0.0)
    out = []
    for k in ("start", "end"):
        p = o.get(k) or {}
        q = (o["x"] + float(p.get("rx", 0)) * o["w"], o["y"] + float(p.get("ry", 0)) * o["h"])
        out.append(rotate_about(q, c, deg))
    return out


def _line_nodes(o: dict) -> list[dict] | None:
    """一条不闭合的连接线的节点（页面 mm，转过的按转过的算）；别的路径回 None。"""
    subs = path_to_mm(o)
    if len(subs) != 1 or subs[0]["closed"] or len(subs[0]["nodes"]) < 2:
        return None
    c = (o["x"] + o["w"] / 2, o["y"] + o["h"] / 2)
    deg = float(o.get("rotationDeg") or 0.0)
    return [
        {**n, **{k: rotate_about(n[k], c, deg) for k in ("p", "in", "out")}}
        for n in subs[0]["nodes"]
    ]


def _frame(pts: list[XY]) -> tuple[dict, object]:
    x0, y0 = min(p[0] for p in pts), min(p[1] for p in pts)
    w, h = max(p[0] for p in pts) - x0, max(p[1] for p in pts) - y0

    def rel(p: XY) -> list[float]:
        return [
            round((p[0] - x0) / w, 9) if w > 1e-9 else 0.5,
            round((p[1] - y0) / h, 9) if h > 1e-9 else 0.5,
        ]

    return {"x": round(x0, 6), "y": round(y0, 6), "w": round(w, 6), "h": round(h, 6)}, rel


def _near(p: XY, q: XY) -> bool:
    return abs(p[0] - q[0]) < 1e-3 and abs(p[1] - q[1]) < 1e-3


def _node_shifts(nodes: list[dict], da: XY, db: XY, ya: float, yb: float) -> list[XY]:
    """两端位移 → 每个节点的位移，保持连接线原来的走法（折线仍是直角、括号仍是平的）。`ya` / `yb` = 两端锚点改前的 y。"""
    n = len(nodes)
    p = [m["p"] for m in nodes]
    if n == 3:
        if _near(p[1], (p[2][0], p[0][1])):  # 先横后竖
            return [da, (db[0], da[1]), db]
        if _near(p[1], (p[0][0], p[2][1])):  # 先竖后横
            return [da, (da[0], db[1]), db]
    if (
        n == 4
        and _near(p[1], (p[0][0], p[2][1]))
        and _near(p[2], (p[3][0], p[1][1]))
        and abs(p[0][1] - p[3][1]) < 1e-3
    ):  # 括号：横线贴着两个锚点里更靠外的那个
        pick = min if p[1][1] < p[0][1] else max
        dy = pick(ya + da[1], yb + db[1]) - pick(ya, yb)
        return [(da[0], dy), (da[0], dy), (db[0], dy), (db[0], dy)]
    return [
        (da[0] + (db[0] - da[0]) * k / (n - 1), da[1] + (db[1] - da[1]) * k / (n - 1))
        for k in range(n)
    ]


def follow(
    before: list[dict],
    after: list[dict],
    *,
    own: Iterable[str] = (),
    fixed: Iterable[str] = (),
    restore: Iterable[str] = (),
) -> dict[str, dict]:
    """`{引线 id: 要写的几何字段（None = 去掉这个键）}`；没有要动的回空。

    `own`：这一步里自己几何也被改过的对象；`restore`：同一次手势里先前跟随过的——目标回到原位时把它们也放回原位。"""
    if not any(entries_of(o) for o in after):
        return {}
    was = {o["id"]: o for o in before if isinstance(o, dict) and o.get("id")}
    now = {o["id"]: o for o in after if isinstance(o, dict) and o.get("id")}
    own, fixed, restore = set(own), set(fixed), set(restore)
    out: dict[str, dict] = {}
    done: set[str] = set()
    busy: set[str] = set()

    def current(oid: str) -> dict:
        got = {**now[oid], **out.get(oid, {})}
        return {k: v for k, v in got.items() if v is not None}

    def shift(e: dict, place: XY) -> tuple[XY, XY] | None:
        """`(位移, 改前的锚点)`；目标不在了 = None。`place` = 引线这一端改前的位置。"""
        ids = [t for t in target_ids(e, after) if _boxed(was.get(t)) and _boxed(now.get(t))]
        if not ids:
            return None
        for t in ids:
            visit(t)
        a, b = [was[t] for t in ids], [current(t) for t in ids]
        if "item" in e or "panel" in e:
            point = (e.get("item") or e.get("panel") or {}).get("point")
            p, q = _at(_union(a), point), _at(_union(b), point)
            return ((q[0] - p[0], q[1] - p[1]), p)
        off = _offset(e)
        p = (place[0] - off[0], place[1] - off[1])
        return (_shift_in_panel(a[0], b[0], p), p)

    def visit(oid: str) -> None:
        if oid in done or oid in busy:
            return
        busy.add(oid)
        o, base = now[oid], was.get(oid)
        if (
            entries_of(o)
            and _boxed(base)
            and _boxed(o)
            and oid not in fixed
            and not o.get("locked")
        ):
            got = _solve(o, base)
            if got:
                out[oid] = got
        busy.discard(oid)
        done.add(oid)

    def back(oid: str, base: dict) -> dict | None:
        return {k: base.get(k) for k in GEOMETRY} if oid in restore else None

    def _solve(o: dict, base: dict) -> dict | None:
        oid, entries = o["id"], entries_of(o)
        nodes = _line_nodes(base) if base.get("type") == "path" else None
        if base.get("type") == "arrow":
            ends = _arrow_ends(base)
            by = {e.get("role"): e for e in entries}
            pair = [by.get("from"), by.get("to")]
        elif nodes is not None and len(two := [e for e in entries if e.get("role") == "node"]) == 2:
            ends = [nodes[0]["p"], nodes[-1]["p"]]
            pair = two  # 首尾两端，按记下的先后
        else:
            e = entries[0]
            s = shift(e, _attach_point(base, e))
            if s is None or oid in own:
                return None
            ids = [t for t in target_ids(e, after) if _boxed(was.get(t)) and _boxed(now.get(t))]
            if (
                "item" in e
                and base.get("type") in ("shape", "path")
                and not any(was[t].get("frameBox") for t in ids)
            ):
                a, b = _union([was[t] for t in ids]), _union([current(t) for t in ids])
                got = _place_inside(o, base, a, b)
                if got is not None:
                    if all(abs(p - q) < _EPS for p, q in zip(a, b, strict=True)):
                        return back(oid, base)
                    same = all(abs(v - base[k]) < _EPS for k, v in got.items())
                    return back(oid, base) if same else got
            (dx, dy), _p = s
            if abs(dx) < _EPS and abs(dy) < _EPS:
                return back(oid, base)
            return {"x": round(base["x"] + dx, 6), "y": round(base["y"] + dy, 6)}

        shifts = [shift(e, ends[k]) if e else None for k, e in enumerate(pair)]
        if not any(s and max(abs(s[0][0]), abs(s[0][1])) >= _EPS for s in shifts):
            return back(oid, base)
        # 引线自己也被改过、而这一端没有活着的目标：以它自己被放到的位置为准
        mine = {**base, **{k: o[k] for k in ("x", "y", "w", "h")}}
        if oid in own:
            moved = (
                _arrow_ends(mine)
                if nodes is None
                else [(_line_nodes(mine) or nodes)[k]["p"] for k in (0, -1)]
            )
        else:
            moved = ends
        d: list[XY] = []
        for k, s in enumerate(shifts):
            free = (moved[k][0] - ends[k][0], moved[k][1] - ends[k][1])
            d.append(s[0] if s else free)
        if nodes is None:
            pts = [(ends[k][0] + d[k][0], ends[k][1] + d[k][1]) for k in (0, 1)]
            box, rel = _frame(pts)
            a, b = rel(pts[0]), rel(pts[1])
            return {
                **box,
                "start": {"rx": a[0], "ry": a[1]},
                "end": {"rx": b[0], "ry": b[1]},
                "rotationDeg": None,
            }
        ys = [s[1][1] if s else ends[k][1] for k, s in enumerate(shifts)]
        each = _node_shifts(nodes, d[0], d[1], ys[0], ys[1])
        made = []
        for m, v in zip(nodes, each, strict=True):
            rec: dict = {"p": (m["p"][0] + v[0], m["p"][1] + v[1])}
            for k in ("in", "out"):
                if not _near(m[k], m["p"]):
                    rec[k] = (m[k][0] + v[0], m[k][1] + v[1])
            if m["smooth"]:
                rec["smooth"] = True
            made.append(rec)
        # 节点已经在页面坐标里（旋转算进去了），所以按不旋转收框
        box = fit_path_box([{"closed": False, "nodes": made}], 0.0, (0.0, 0.0))
        return {**box, "rotationDeg": None}

    for oid in list(now):
        visit(oid)
    return out
