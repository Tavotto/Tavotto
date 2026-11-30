"""锚定标签的让位（ADR 0223 第 2 期先决 ②）：锚点只管「跟着走」，这里管「不压叠」。

**谁参与**：文字条目锚在对象上（`at: {anchor: {item: …}}`）、**没写** `offset_mm` / `attach` 等显式位置的，默认参与（没写位置 = 交给引擎）；
`place: "fixed"` 显式关掉；`place: [方向…]`（`e` 右 / `n` 上 / `s` 下 / `w` 左）指定优先序并参与（此时引擎定位置，不看 `offset_mm` / `attach`）；
写了显式位置的原样不动。

**怎么避让**：对每个标签按方向优先序（缺省：锚点所在的那一边优先，再 `e → n → s → w`）、每个方向依次试 1.5 / 3 / 5 mm 的间距，取第一个与所有障碍物都不相交、
且在框 / 页内的位置；都放不下，再试「引线外移」：8 到 32 mm 处加一根无箭头引线连回目标（引线不许穿过别的东西；**把目标整个包在里面的容器**，如细胞外壳，不算挡路——引线本来就是要从里面引出来）。再放不下 → `NoRoom`，点名「标签 X 压在 Y 上」，
调用方整批不落地——**不静默压叠**。障碍物：画布已有对象、本批其它对象（形状 / 图元取外接框，箭头取线段）、已经放好的标签与引线。
纯几何、纯标准库，不碰文档；落点在 `vectoredit._op_add`。
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field

SIDES = ("e", "n", "s", "w")
DEFAULT_ORDER = ("e", "n", "s", "w")
GAPS = (1.5, 3.0, 5.0)
LEADER_GAPS = (8.0, 12.0, 16.0, 20.0, 26.0, 32.0)
#: 文字框上贴着目标的是哪个方位点：标签在目标的右边（`e`）= 文字框的左边中点（`w`）对上去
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
    order: tuple[str, ...] = DEFAULT_ORDER
    bounds: Box | None = None
    skip: set = field(default_factory=set)  # 引用了这个标签的箭头等：和它挨着是应该的，不算障碍


@dataclass
class Obstacle:
    name: str
    box: Box | None = None
    seg: tuple[tuple[float, float], tuple[float, float]] | None = None
    refs: frozenset = frozenset()  # 这个障碍物锚在哪些条目上（标签 `skip` 里有它们就放过）


def valid_place(place: object) -> bool:
    if place in ("fixed", "auto"):
        return True
    return (
        isinstance(place, list)
        and bool(place)
        and len(set(place)) == len(place)
        and all(p in SIDES for p in place)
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
    first = point if point in SIDES else None
    rest = [s for s in DEFAULT_ORDER if s != first]
    return tuple(([first] if first else []) + rest)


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


def blocker_of(
    box: Box, obstacles: list[Obstacle], skip: set, bounds: Box | None, *, own: str = ""
) -> str | None:
    """这个文字框压在谁身上：第一个相交的障碍物的名字；出了框 / 页 = `"框外"`；都没有 = `None`。"""
    if not _inside(box, bounds):
        return "框外"
    for ob in obstacles:
        if ob.name == own or (ob.refs & skip):
            continue
        if ob.box is not None and _inter(box, ob.box):
            return ob.name
        if ob.seg is not None and _seg_hits(ob.seg[0], ob.seg[1], box, pad=-_PAD):
            return ob.name
    return None


def _candidate(lab: Label, side: str, gap: float) -> tuple[Box, tuple[float, float]]:
    """标签放在目标 `side` 边、离 `gap` mm：回（文字框，贴着目标的那个点）。"""
    tx, ty, tw, th = lab.target
    w, h = lab.size
    if side == "e":
        p = (tx + tw + gap, ty + th / 2)
        return (p[0], p[1] - h / 2, w, h), p
    if side == "w":
        p = (tx - gap, ty + th / 2)
        return (p[0] - w, p[1] - h / 2, w, h), p
    if side == "n":
        p = (tx + tw / 2, ty - gap)
        return (p[0] - w / 2, p[1] - h, w, h), p
    p = (tx + tw / 2, ty + th + gap)
    return (p[0] - w / 2, p[1], w, h), p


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
        for sides, gaps, leader in ((lab.order, GAPS, False), (lab.order, LEADER_GAPS, True)):
            for side in sides:
                for gap in gaps:
                    box, p = _candidate(lab, side, gap)
                    b = blocker_of(box, obs, lab.skip, lab.bounds, own=lab.name)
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
                            and not (o.box is not None and _contains(o.box, lab.target))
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
                                        and _seg_hits(seg[0], seg[1], o.box, pad=-_PAD)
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
                "attach": SIDE_ATTACH[side],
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
