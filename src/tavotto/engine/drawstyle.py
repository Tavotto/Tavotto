"""从实际图稿里找反复出现的高光画法，给模型审图时参考。

不判「像不像人画的」，也不做去色、替换渐变或删图层。相同的视觉线索可能就是数据或用户
指定的材质。与文字越界等几何错误分开，不能靠去掉一排亮斑来抵消新增的科学或排版错误。
"""

from __future__ import annotations

from collections import Counter, deque

from .palettecolor import contrast_ratio, hex_to_rgb01

#: 单件、零星高光不提示。相同组、相同相对位置重复才算一批白色亮斑。
_REPEAT = 4
_WINDOW = 8


def _visible(o: dict) -> bool:
    return (
        not o.get("hidden")
        and not o.get("locked")
        and o.get("opacity", 1) * o.get("fillOpacity", 1) >= 0.65
    )


def _disc(o: dict) -> bool:
    if o.get("type") != "shape" or o.get("shape") != "ellipse":
        return False
    w, h = o.get("w", 0), o.get("h", 0)
    return min(w, h) > 0 and min(w, h) >= max(w, h) * 0.65


def _white(color: object) -> bool:
    rgb = hex_to_rgb01(color)
    return rgb is not None and min(rgb) >= 0.87


def _pearl(g: dict) -> bool:
    """偏心、近白、明暗跨度大的径向填色。保留居中的场、半透明渐变和普通色阶。"""
    if g.get("kind") != "radial":
        return False
    cx, cy = g.get("center", (0.5, 0.5))
    stops = g.get("stops") or []
    if (
        not (0 <= cx <= 1 and 0 <= cy <= 1)
        or max(abs(cx - 0.5), abs(cy - 0.5)) < 0.1
        or len(stops) < 2
        or not all(s.get("opacity", 1) >= 0.8 for s in stops)
    ):
        return False
    light, dark = stops[0], stops[-1]
    return (
        light["offset"] <= 0.2
        and _white(light["color"])
        and contrast_ratio(light["color"], dark["color"]) >= 3
    )


def _striped(g: dict) -> bool:
    """中性连续渐变里反复出现明暗反转。分段图例、彩色标尺与单向明暗不在内。"""
    stops = g.get("stops") or []
    if g.get("kind") != "linear" or len(stops) < 5:
        return False
    last, rising, turns, prior = None, None, 0, -1
    for stop in stops:
        rgb = hex_to_rgb01(stop["color"])
        if (
            rgb is None
            or max(rgb) - min(rgb) > 0.2
            or stop.get("opacity", 1) < 0.8
            or stop["offset"] <= prior
        ):
            return False
        prior = stop["offset"]
        light = sum(rgb) / 3
        if last is not None and abs(light - last) > 0.18:
            up = light > last
            if rising is not None and up != rising:
                turns += 1
            rising = up
        last = light
    return turns >= 3


def _gradient_blocks(objects: list[dict]) -> tuple[int, int]:
    """(铺满大半张图的渐变底, 大面积渐变方块)。细长的色标条（长宽比 ≥ 4）不算。"""
    boxes = [o for o in objects if o.get("w", 0) > 0 and o.get("h", 0) > 0]
    if not boxes:
        return 0, 0
    width = max(o["x"] + o["w"] for o in boxes) - min(o["x"] for o in boxes)
    height = max(o["y"] + o["h"] for o in boxes) - min(o["y"] for o in boxes)
    backdrops = blocks = 0
    for o in boxes:
        if not o.get("fillGradient") or o.get("shape") not in ("rect", "roundRect"):
            continue
        if max(o["w"], o["h"]) >= 4 * min(o["w"], o["h"]):
            continue
        share = o["w"] * o["h"] / (width * height)
        backdrops += share >= 0.6
        blocks += 0.1 <= share < 0.6
    return backdrops, blocks


def _shadows(objects: list[dict]) -> int:
    """同形同大、错开一点的深色半透明垫片。"""
    seen: dict[tuple, list[dict]] = {}
    for o in objects:
        if o.get("type") in ("shape", "path") and o.get("fill"):
            key = (o["type"], o.get("shape"), round(o["w"], 1), round(o["h"], 1))
            seen.setdefault(key, []).append(o)
    found = 0
    for same in seen.values():
        for a, b in zip(same, same[1:]):
            alpha = a.get("opacity", 1) * a.get("fillOpacity", 1)
            rgb = hex_to_rgb01(a["fill"])
            dx, dy = abs(a["x"] - b["x"]), abs(a["y"] - b["y"])
            if alpha <= 0.45 and rgb and max(rgb) <= 0.45 and 0.2 <= max(dx, dy) <= 4:
                found += 1
    return found


def _halo(g: dict) -> bool:
    """居中的径向填色，从看得见渐到全透明。"""
    stops = g.get("stops") or []
    if g.get("kind") != "radial" or len(stops) < 2:
        return False
    cx, cy = g.get("center", (0.5, 0.5))
    return (
        max(abs(cx - 0.5), abs(cy - 0.5)) < 0.1
        and stops[0].get("opacity", 1) >= 0.3
        and stops[-1].get("opacity", 1) <= 0.1
    )


def _one_width(objects: list[dict]) -> int:
    """不少于 8 个描边对象、至少三种形状，而线宽只有一种时返回个数。同一部件复制多份不算。"""
    lines = [
        o
        for o in objects
        if o.get("type") != "text" and o.get("stroke") is not False and o.get("strokePt", 0) > 0
    ]
    kinds = {(o["type"], o.get("shape"), round(o["w"], 1), round(o["h"], 1)) for o in lines}
    same = len({round(o["strokePt"], 2) for o in lines}) == 1
    return len(lines) if len(lines) >= 8 and len(kinds) >= 3 and same else 0


def _glint(base: dict, spot: dict) -> tuple | None:
    """小白椭圆在同组有色圆的内部，且偏在一侧。以圆直径为单位，跨大小复用可比。"""
    if spot.get("rotationDeg") or base.get("rotationDeg"):
        return None
    w, h = spot["w"] / base["w"], spot["h"] / base["h"]
    if not (0.04 < w <= 0.45 and 0.04 < h <= 0.4):
        return None
    x = (spot["x"] - base["x"]) / base["w"] + (w - 1) / 2
    y = (spot["y"] - base["y"]) / base["h"] + (h - 1) / 2
    if x * x + y * y < 0.01 or (abs(x) + w / 2) ** 2 + (abs(y) + h / 2) ** 2 > 0.25:
        return None
    return round(10 * x), round(10 * y), round(10 * w), round(10 * h)


def feedback(objects: list[dict], *, whole: bool = True) -> list[str]:
    """只返回实际量到的数量和可选检查项，扫描顺序与绘制顺序一致。`whole` = 传进来的是整张图。"""
    pearls, stripes = 0, 0
    positions = Counter()
    seen = set()
    circles = deque(maxlen=_WINDOW)
    for i, item in enumerate(objects):
        if not _visible(item):
            continue
        gradient = item.get("fillGradient") or {}
        if gradient:
            if _disc(item) and _pearl(gradient):
                pearls += 1
            elif _striped(gradient):
                stripes += 1
            continue
        if item.get("shape") != "ellipse" or not item.get("fill"):
            continue
        group = item.get("groupId") or tuple(item.get("groupPath") or ())
        if not group:
            continue
        if _white(item["fill"]):
            for n, parent, base in reversed(circles):
                if i - n > _WINDOW:
                    break
                if parent == group and (key := _glint(base, item)):
                    # 同一圆上的重复亮斑只计一个底图，不能把一次局部高光当成多次套用。
                    if (n, key) not in seen:
                        positions[key] += 1
                        seen.add((n, key))
                    break
        elif _disc(item):
            circles.append((i, group, item))
    cues = []
    if pearls >= _REPEAT:
        cues.append(f"{pearls} 个圆形使用偏心、近白到深色的径向渐变")
    if (hits := max(positions.values(), default=0)) >= _REPEAT:
        cues.append(f"{hits} 处圆形上方的白色小椭圆相对位置和大小相同")
    if stripes >= 2:
        cues.append(f"{stripes} 个物体有多次明暗交替的中性渐变条带")
    visible = [o for o in objects if not o.get("hidden") and not o.get("locked")]
    backdrops, blocks = _gradient_blocks(visible)
    if whole and backdrops:
        cues.append("整张图垫着一层渐变底")
    if whole and blocks >= 2:
        cues.append(f"{blocks} 个大面积方块用渐变填色")
    if (shadows := _shadows(visible)) >= 2:
        cues.append(f"{shadows} 处错开的半透明投影")
    if (halos := sum(_halo(o.get("fillGradient") or {}) for o in visible)) >= 2:
        cues.append(f"{halos} 处向外渐到透明的光晕")
    if whole and (lines := _one_width(visible)):
        cues.append(f"全图 {lines} 个描边对象只有一种线宽")
    if not cues:
        return []
    return [
        "画法复核。" + "，".join(cues) + "。如未承载数据、材料性质或用户指定的效果，"
        "考虑去掉这些装饰，用平涂、明度分面和分档线宽表现层次。浓度梯度、色标等带信息的渐变、分组、物理界面和科学标记保留。"
    ]


def changed_feedback(before: list[dict], after: list[dict]) -> list[str]:
    """续改时只检查本轮新画、重新填色的部分。移动和重排不要求重画材质。"""
    old = {o["id"]: o for o in before}
    changed = []
    for obj in after:
        prior = old.get(obj["id"])
        if prior is None:
            changed.append(obj)
        elif not prior.get("locked") and any(
            prior.get(key) != obj.get(key)
            for key in ("fill", "fillGradient", "fillOpacity", "opacity")
        ):
            changed.append(obj)
    return [
        "仅检查本轮新增或重新填色的对象，保留原有画法。" + cue
        for cue in feedback(changed, whole=False)
    ]
