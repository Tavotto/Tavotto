"""锚定标签的让位（ADR 0223 第 2 期先决 ②）：锚点只管「跟着走」，这里管「不压叠」。

**谁参与**：文字条目锚在对象上（`at: {anchor: {item: …}}`）、**没写** `offset_mm` / `attach` 等显式位置的，默认参与（没写位置 = 交给引擎）；
`place: "fixed"` 显式关掉；`place: [方向…]`（`e` 右 / `n` 上 / `s` 下 / `w` 左）指定优先序并参与（此时引擎定位置，不看 `offset_mm` / `attach`）；
写了显式位置的原样不动。

**容器内标签**（ADR 0223 第 2 期，维护者 2026-12-01）：目标自己是容器（椭圆 / 矩形，把别的零件包在里面，或大到装得下标签），候选先加「内侧」——居中、
上 / 下 / 左 / 右贴内边、四个内角（离轮廓留 0.6 mm，椭圆按椭圆内部算），不撞内部零件 / 其它标签 / 连接线；`place` 里的 `"in"` 指定它在优先序里的位置（缺省：容器目标先试内侧再试外侧）。
目标被更大的容器（细胞包着的细胞核）包着时，外侧候选可以落在那个容器里面，只要整个在它的内部、不压它的轮廓；压着轮廓 / 一半在里一半在外仍算压。

**怎么避让**：对每个标签按方向优先序（缺省：锚点所在的那一边优先，再 `e → n → s → w`）、每个方向依次试 1.5 / 3 / 5 mm 的间距，取第一个与所有障碍物都不相交、
且在框 / 页内的位置；都放不下，再试「引线外移」：8 到 32 mm 处加一根无箭头引线连回目标（引线不许穿过别的东西；**把目标整个包在里面的容器**，如细胞外壳，不算挡路——引线本来就是要从里面引出来）。再放不下 → `NoRoom`，点名「标签 X 压在 Y 上」，
调用方整批不落地——**不静默压叠**。障碍物：画布已有对象、本批其它对象（形状 / 图元取外接框，箭头取线段）、已经放好的标签与引线。
纯几何、纯标准库，不碰文档；落点在 `vectoredit._op_add`。
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field

SIDES = ("e", "n", "s", "w")
INSIDE = "in"  # `place` 里指「目标内部」
INSET = 0.6  # 内侧候选离容器轮廓的距离（mm）
DEFAULT_ORDER = ("e", "n", "s", "w")
GAPS = (1.5, 3.0, 5.0)
#: 正对着目标放不下时，沿目标的边往两头滑多远（边长的比例；±0.5 = 文字中心对着边的端点）：长条的膜、竖着的受体旁边多半还有空
#: 只用在边长到文字的 `SLIDE_MIN` 倍以上的目标上：小东西旁边滑到角外就看不出是谁的标签了，不如引线
SLIDE_MIN = 3.0
SLIDES = (0.25, -0.25, 0.375, -0.375, 0.5, -0.5)
LEADER_GAPS = (8.0, 12.0, 16.0, 20.0, 26.0, 32.0)
#: 文字框上贴着目标的是哪个方位点：标签在目标的右边（`e`）= 文字框的左边中点（`w`）对上去
CORNER_SIDES = {"nw": ("n", "w"), "ne": ("n", "e"), "sw": ("s", "w"), "se": ("s", "e")}
SIDE_ATTACH = {"e": "w", "w": "e", "n": "s", "s": "n"}
_PAD = 0.15  # 相交判定的容差（mm）：贴着不算压

Box = tuple[float, float, float, float]


class NoRoom(Exception):
    """标签放不下：`label` 是条目名，`blocker` 是最先挡住它的对象（名字）或 `"框外"`。"""

    def __init__(self, label: str, blocker: str) -> None:
        super().__init__(f"{label}>{blocker}")
        self.label, self.blocker = label, blocker


@dataclass
class Label:
    name: str
    size: tuple[float, float]
    target: Box  # 锚点所在对象的外接框
    target_name: str
    point: tuple[float, float]  # 锚点（画布毫米），偏移相对它算
    point_name: str | None = (
        None  # 锚点的方位名（nw / n / center …）：写在角上时标签沿边对齐到那个角
    )
    order: tuple[str, ...] = DEFAULT_ORDER
    bounds: Box | None = None
    skip: set = field(default_factory=set)  # 引用了这个标签的箭头等：和它挨着是应该的，不算障碍
    gaps: tuple[float, ...] | None = (
        None  # 贴着目标的间距档；缺省 `GAPS`。被箭头引用的标签留得宽些，箭头才有地方画
    )
    inside_first: bool = (
        True  # 容器目标缺省先试内侧；`place` 明写了列表就按列表（要内侧得自己写 `"in"`）
    )


@dataclass
class Obstacle:
    name: str
    box: Box | None = None
    seg: tuple[tuple[float, float], tuple[float, float]] | None = None
    refs: frozenset = frozenset()  # 这个障碍物锚在哪些条目上（标签 `skip` 里有它们就放过）
    stroke_pt: float = 0.0  # 描边线宽（pt）：容器标签离轮廓的净空要算进它（`check_inset`）
    shape: str | None = (
        None  # 形状对象的形状（`ellipse` / `rect`），闭合填充的自由曲线写 `path`（配 `line`）：这几种能当「容器」，别的一律当实心障碍
    )
    line: list | None = None  # 自由曲线 / 折线的真实走向（闭合的首尾重合）；有它就不看外接框
    filled: bool = False  # `line` 围出来的里面也是实心的

    def __post_init__(self) -> None:
        if self.line and self.box is None and self.shape == "path":
            self.box = _bounds_of(self.line)


def valid_place(place: object) -> bool:
    if place in ("fixed", "auto"):
        return True
    return (
        isinstance(place, list)
        and bool(place)
        and len(set(place)) == len(place)
        and all(p in (*SIDES, INSIDE) for p in place)
    )


def anchored_on_item(it: dict) -> bool:
    at = it.get("at")
    return (
        isinstance(at, dict)
        and isinstance(at.get("anchor"), dict)
        and isinstance(at["anchor"].get("item"), dict)
    )


def participates(it: dict) -> bool:
    """这个条目是不是要让位：文字、锚在对象上，且没写显式位置（或明写 `place` 要引擎定）。`place: "fixed"` 关掉。"""
    if it.get("kind") != "text" or not anchored_on_item(it):
        return False
    place = it.get("place")
    if place == "fixed":
        return False
    if place is not None:
        return True
    return "offset_mm" not in it["at"] and "attach" not in it


def order_for(place: object, point: str) -> tuple[str, ...]:
    """优先序：`place` 列表原样（没列到的方向不试）；`auto` / 没写 = 锚点所在的那一边优先、再缺省顺序。"""
    if isinstance(place, list):
        return tuple(place)
    # 锚点写在边中点（e / n / s / w）：那一边优先；写在角上（nw / ne / sw / se）：和这个角相邻的两条边优先；center 或别的：缺省顺序
    first = [point] if point in SIDES else list(CORNER_SIDES.get(point, ()))
    return tuple(first + [s for s in DEFAULT_ORDER if s not in first])


def _inter(a: Box, b: Box, pad: float = _PAD) -> bool:
    return not (
        a[0] + a[2] <= b[0] + pad
        or b[0] + b[2] <= a[0] + pad
        or a[1] + a[3] <= b[1] + pad
        or b[1] + b[3] <= a[1] + pad
    )


def _seg_hits(p, q, box: Box, pad: float = 0.2) -> bool:
    x0, y0, x1, y1 = box[0] - pad, box[1] - pad, box[0] + box[2] + pad, box[1] + box[3] + pad
    n = max(2, int(math.hypot(q[0] - p[0], q[1] - p[1]) / 0.25))
    for i in range(n + 1):
        t = i / n
        x, y = p[0] + (q[0] - p[0]) * t, p[1] + (q[1] - p[1]) * t
        if x0 <= x <= x1 and y0 <= y <= y1:
            return True
    return False


def _inside(box: Box, bounds: Box | None) -> bool:
    if bounds is None:
        return True
    return (
        box[0] >= bounds[0] - _PAD
        and box[1] >= bounds[1] - _PAD
        and box[0] + box[2] <= bounds[0] + bounds[2] + _PAD
        and box[1] + box[3] <= bounds[1] + bounds[3] + _PAD
    )


_MM_PER_PT = 25.4 / 72.0


def check_inset(stroke_pt: float | None) -> float:
    """核对（`vectorcheck`）要求容器标签离轮廓的最小净空：半个线宽 + 0.1 mm（线宽至少按 0.05 mm 的一半起算）。
    **放置和核对共用这一个函数**（单一出处）：放置选的点核对一定认，不会出现「放好了、核对却不过」。"""
    return max(float(stroke_pt or 0.0) * _MM_PER_PT / 2, 0.05) + 0.1


def in_interior(
    pts: list[tuple[float, float]], outer: Box, shape: str | None, inset: float
) -> bool:
    """点都在容器（没旋转的椭圆 / 矩形，`outer` = 外接框 x, y, w, h）的内部，离轮廓至少 `inset`。别的形状一律 False。
    `vectorcheck` 的容器标签核对与本模块的放置共用它。"""
    X, Y, W, H = outer
    if shape == "rect":
        return all(
            X + inset - 1e-9 <= x <= X + W - inset + 1e-9
            and Y + inset - 1e-9 <= y <= Y + H - inset + 1e-9
            for x, y in pts
        )
    if shape == "ellipse":
        a, b = W / 2 - inset, H / 2 - inset
        if a <= 0 or b <= 0:
            return False
        cx, cy = X + W / 2, Y + H / 2
        return all(((x - cx) / a) ** 2 + ((y - cy) / b) ** 2 <= 1 + 1e-9 for x, y in pts)
    return False


def _bounds_of(line: list) -> Box:
    xs, ys = [p[0] for p in line], [p[1] for p in line]
    return (min(xs), min(ys), max(xs) - min(xs), max(ys) - min(ys))


def _inside_ring(p: tuple[float, float], ring: list) -> bool:
    x, y = p
    hit = False
    for (ax, ay), (bx, by) in zip(ring, ring[1:]):
        if (ay > y) != (by > y) and x < ax + (bx - ax) * (y - ay) / (by - ay):
            hit = not hit
    return hit


def _near_line(box: Box, line: list, pad: float) -> bool:
    """折线有没有进到（四边外扩 `pad` 的）框里：逐段裁剪，不取样。"""
    lo = (box[0] - pad, box[1] - pad)
    hi = (box[0] + box[2] + pad, box[1] + box[3] + pad)
    if lo[0] >= hi[0] or lo[1] >= hi[1]:
        return False
    for a, b in zip(line, line[1:]):
        t0, t1 = 0.0, 1.0
        for k in (0, 1):
            d = b[k] - a[k]
            if abs(d) < 1e-12:
                if not lo[k] < a[k] < hi[k]:
                    t0 = 2.0
                continue
            u, v = sorted(((lo[k] - a[k]) / d, (hi[k] - a[k]) / d))
            t0, t1 = max(t0, u), min(t1, v)
        if t0 < t1:
            return True
    return False


def in_ring(pts: list[tuple[float, float]], ring: list, inset: float) -> bool:
    """点（矩形的四个角）围出来的框整个在闭合折线 `ring` 里面，离它至少 `inset`。`vectorcheck` 的容器标签核对与放置共用。"""
    x, y, w, h = _bounds_of(pts)
    return all(_inside_ring(p, ring) for p in pts) and not _near_line((x, y, w, h), ring, inset)


def _in_container(box: Box, ob: Obstacle, inset: float) -> bool:
    if ob.shape == "path":
        x, y, w, h = box
        return in_ring([(x, y), (x + w, y), (x, y + h), (x + w, y + h)], ob.line or [], inset)
    return ob.box is not None and _in_interior(box, ob.box, ob.shape, inset)


def _touches(box: Box, ob: Obstacle) -> bool:
    """文字框碰没碰到这个（非线段）障碍物。"""
    if ob.line is None:
        return ob.box is not None and _inter(box, ob.box)
    if _near_line(box, ob.line, ob.stroke_pt * _MM_PER_PT / 2 - _PAD):
        return True
    return ob.filled and _inside_ring((box[0] + box[2] / 2, box[1] + box[3] / 2), ob.line)


def _in_interior(box: Box, outer: Box, shape: str | None, inset: float = INSET) -> bool:
    """文字框整个落在容器内部，离轮廓至少 `inset`（四个角都在内部）。"""
    x, y, w, h = box
    return in_interior([(x, y), (x + w, y), (x, y + h), (x + w, y + h)], outer, shape, inset)


def _encloses(ob: Obstacle, target: Box) -> bool:
    """这个障碍物（椭圆 / 矩形形状）把目标整个包在里面：矩形按外接框；椭圆按目标四个角都落在椭圆内部（与 `vectorcheck` 的容器标签判据同一个口径，
    不是「外接框包住外接框」——否则一个比目标还大的内层椭圆会被当成容器，而核对不认）。"""
    if ob.box is None:
        return False
    if ob.shape == "rect":
        return _contains(ob.box, target)
    if ob.shape == "path":
        return _in_container(target, ob, 0.0)
    return ob.shape == "ellipse" and _in_interior(target, ob.box, "ellipse", inset=0.0)


def blocker_of(
    box: Box,
    obstacles: list[Obstacle],
    skip: set,
    bounds: Box | None,
    *,
    own: str = "",
    lab: Label | None = None,
) -> str | None:
    """这个文字框压在谁身上：第一个相交的障碍物的名字；出了框 / 页 = `"框外"`；都没有 = `None`。
    给了 `lab`：文字框整个落在**目标自己**或**包着目标的容器**（椭圆 / 矩形）内部时，不算压那个形状——标签本来就写在容器里；压着轮廓 / 一半在外仍算压。"""
    if not _inside(box, bounds):
        return "框外"
    for ob in obstacles:
        if ob.name == own or (ob.refs & skip):
            continue
        if _touches(box, ob):
            if (
                lab is not None
                and ob.shape in ("ellipse", "rect", "path")
                and (ob.name == lab.target_name or _encloses(ob, lab.target))
                and _in_container(box, ob, max(INSET, check_inset(ob.stroke_pt)))
            ):
                continue
            return ob.name
        if ob.seg is not None and _seg_hits(ob.seg[0], ob.seg[1], box, pad=-_PAD):
            return ob.name
    return None


def _container_of(lab: Label, obstacles: list[Obstacle]) -> Obstacle | None:
    """目标自己若是容器（椭圆 / 矩形，宽高各比文字框大 4 mm 以上且包着别的零件，或各大 10 mm 以上）就回它的障碍物，否则 `None`。"""
    tob = next(
        (
            o
            for o in obstacles
            if o.name == lab.target_name
            and o.box is not None
            and o.shape in ("ellipse", "rect", "path")
        ),
        None,
    )
    if tob is None or tob.box is None:
        return None
    w, h = lab.size
    if tob.box[2] >= w + 10 and tob.box[3] >= h + 10:
        return tob
    if tob.box[2] < w + 4 or tob.box[3] < h + 4:
        return None  # 太扁 / 太窄装不下标签（膜带连同它的疏水核心）：包着别的零件也不算容器
    for o in obstacles:
        if o is tob or o.name in (lab.name, lab.target_name) or (o.refs & lab.skip):
            continue
        if o.box is not None and _contains(tob.box, o.box):
            return tob
    return None


def _inside_candidates(lab: Label, tob: Obstacle) -> list[Box]:
    """容器内部的候选位置：居中、上 / 下 / 左 / 右贴内边、四个内角（椭圆里贴不进去就沿到中心的方向一点点往里推）。"""
    assert tob.box is not None
    X, Y, W, H = tob.box
    w, h = lab.size
    cx, cy = X + W / 2, Y + H / 2
    m = max(INSET, check_inset(tob.stroke_pt))  # 净空：至少 0.6 mm，粗描边按核对要求的再大一点
    anchors = {
        "c": (cx - w / 2, cy - h / 2),
        "n": (cx - w / 2, Y + m),
        "s": (cx - w / 2, Y + H - m - h),
        "w": (X + m, cy - h / 2),
        "e": (X + W - m - w, cy - h / 2),
        "nw": (X + m, Y + m),
        "ne": (X + W - m - w, Y + m),
        "sw": (X + m, Y + H - m - h),
        "se": (X + W - m - w, Y + H - m - h),
    }
    out: list[Box] = []
    for x, y in anchors.values():
        for _ in range(60):  # 沿到中心的方向每次推 0.5 mm，直到整个落进容器内部
            box = (x, y, w, h)
            if _in_container(box, tob, m):
                out.append(box)
                break
            dx, dy = (cx - w / 2) - x, (cy - h / 2) - y
            n = math.hypot(dx, dy)
            if n < 1e-9:
                break
            x, y = x + 0.5 * dx / n, y + 0.5 * dy / n
    return out


def _candidate(
    lab: Label, side: str, gap: float, aligned: bool = False
) -> tuple[Box, tuple[float, float]]:
    """标签放在目标 `side` 边、离 `gap` mm：回（文字框，文字框贴着目标的那条边的中点）。
    `aligned`（只对写在角上的锚点 nw / ne / sw / se 有意义）：沿这条边**对齐到那个角**，不居中——居中放不下时（边中间有线穿过）的第二选择。"""
    tx, ty, tw, th = lab.target
    w, h = lab.size
    pn = (lab.point_name or "") if aligned else ""
    top, bottom = pn.startswith("n"), pn.startswith("s")
    left, right = pn.endswith("w"), pn.endswith("e") and len(pn) == 2

    def y_for_ew() -> float:
        if top and len(pn) == 2:
            return ty
        if bottom and len(pn) == 2:
            return ty + th - h
        return ty + th / 2 - h / 2

    def x_for_ns() -> float:
        if left and len(pn) == 2:
            return tx
        if right:
            return tx + tw - w
        return tx + tw / 2 - w / 2

    if side == "e":
        box = (tx + tw + gap, y_for_ew(), w, h)
        return box, (box[0], box[1] + h / 2)
    if side == "w":
        box = (tx - gap - w, y_for_ew(), w, h)
        return box, (box[0] + w, box[1] + h / 2)
    if side == "n":
        box = (x_for_ns(), ty - gap - h, w, h)
        return box, (box[0] + w / 2, box[1] + h)
    box = (x_for_ns(), ty + th + gap, w, h)
    return box, (box[0] + w / 2, box[1])


def _edge_point(box: Box, side: str) -> tuple[float, float]:
    x, y, w, h = box
    return {
        "e": (x + w, y + h / 2),
        "w": (x, y + h / 2),
        "n": (x + w / 2, y),
        "s": (x + w / 2, y + h),
    }[side]


def place(
    labels: list[Label], obstacles: list[Obstacle], added: list[Obstacle] | None = None
) -> list[dict]:
    """按顺序给每个标签找位置；放好的标签（和它的引线）立刻成为后面标签的障碍物。
    `added`（给了就往里放）：这次新加进障碍物表的东西（放好的标签与引线），调用方一个一个放标签时用它接力。
    回 `[{name, side, gap, box, point, attach, offset_mm, leader}]`；放不下抛 `NoRoom`。"""
    obs = list(obstacles)
    out = []
    for lab in labels:
        first_blocker: str | None = None
        found = None
        tob = _container_of(lab, obs)
        order = lab.order
        if tob is not None and lab.inside_first and INSIDE not in order:
            order = (INSIDE, *order)  # 容器目标缺省先试内侧（教科书惯例：「细胞核」写在核里）
        near = lab.gaps or GAPS
        for sides, gaps, leader, slides in (
            (order, near, False, ()),
            (order, near, False, SLIDES),
            (order, LEADER_GAPS, True, ()),
        ):
            for side in sides:
                if slides and side != INSIDE:
                    along = 0 if side in ("n", "s") else 1
                    if lab.target[2 + along] < SLIDE_MIN * lab.size[along]:
                        continue
                if side == INSIDE:
                    if leader or slides or tob is None:
                        continue
                    for box in _inside_candidates(lab, tob):
                        b = blocker_of(box, obs, lab.skip, lab.bounds, own=lab.name, lab=lab)
                        if first_blocker is None:
                            first_blocker = b
                        if b is None:
                            found = (INSIDE, 0.0, box, (box[0], box[1]), None)
                            break
                    if found:
                        break
                    continue
                variants = (
                    (False, True)
                    if (not leader and not slides and lab.point_name in CORNER_SIDES)
                    else (False,)
                )
                for gap, aligned, slide in (
                    (g, v, k) for g in gaps for v in variants for k in slides or (0.0,)
                ):
                    box, p = _candidate(lab, side, gap, aligned)
                    if slide:
                        dx, dy = (
                            (slide * lab.target[2], 0.0)
                            if side in ("n", "s")
                            else (0.0, slide * lab.target[3])
                        )
                        box = (box[0] + dx, box[1] + dy, box[2], box[3])
                        p = (p[0] + dx, p[1] + dy)
                    b = blocker_of(box, obs, lab.skip, lab.bounds, own=lab.name, lab=lab)
                    if first_blocker is None and not leader:
                        first_blocker = b
                    if b is not None:
                        continue
                    seg = None
                    if leader:
                        # 引线：从目标这一边的中点到文字框贴着目标的那条边的中点；不许穿过别的东西（目标自己除外）
                        start = _edge_point(lab.target, side)
                        end = _edge_point(box, {"e": "w", "w": "e", "n": "s", "s": "n"}[side])
                        seg = (start, end)
                        others = [
                            o
                            for o in obs
                            if o.name != lab.target_name
                            and not (
                                _encloses(o, lab.target)
                                or (
                                    o.shape is None
                                    and o.box is not None
                                    and _contains(o.box, lab.target)
                                )
                            )  # 引线可以从包着目标的容器里穿出来（形状按判据；没有形状信息的按外接框）
                        ]
                        hit = next(
                            (
                                o.name
                                for o in others
                                if not (o.refs & lab.skip)
                                and o.name != lab.name
                                and (
                                    (
                                        o.box is not None
                                        and o.line is None
                                        and _seg_hits(seg[0], seg[1], o.box, pad=-_PAD)
                                    )
                                    or any(
                                        _segs_cross(seg, s)
                                        for s in zip(o.line or [], (o.line or [])[1:])
                                    )
                                    or (o.seg is not None and _segs_cross(seg, o.seg))
                                )
                            ),
                            None,
                        )
                        if hit is not None:
                            continue
                    found = (side, gap, box, p, seg)
                    break
                if found:
                    break
            if found:
                break
        if found is None:
            raise NoRoom(lab.name, first_blocker or "框外")
        side, gap, box, p, seg = found
        new = [Obstacle(lab.name, box=box)]
        if seg is not None:
            new.append(Obstacle(f"{lab.name}_leader", seg=seg, refs=frozenset({lab.name})))
        obs.extend(new)
        if added is not None:
            added.extend(new)
        out.append(
            {
                "name": lab.name,
                "side": side,
                "gap": gap,
                "box": box,
                "point": p,
                # 内侧候选：文字框左上角对到 `point`（attach nw）；外侧候选：贴着目标的那条边的中点
                "attach": "nw" if side == INSIDE else SIDE_ATTACH[side],
                "offset_mm": [round(p[0] - lab.point[0], 6), round(p[1] - lab.point[1], 6)],
                "leader": seg is not None,
            }
        )
    return out


def _contains(outer: Box, inner: Box) -> bool:
    return (
        outer[0] <= inner[0] + _PAD
        and outer[1] <= inner[1] + _PAD
        and outer[0] + outer[2] >= inner[0] + inner[2] - _PAD
        and outer[1] + outer[3] >= inner[1] + inner[3] - _PAD
    )


def _segs_cross(a, b) -> bool:
    def o(p, q, r):
        return (q[0] - p[0]) * (r[1] - p[1]) - (q[1] - p[1]) * (r[0] - p[0])

    return (
        o(a[0], a[1], b[0]) * o(a[0], a[1], b[1]) < 0
        and o(b[0], b[1], a[0]) * o(b[0], b[1], a[1]) < 0
    )
