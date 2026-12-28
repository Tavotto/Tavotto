"""在实测曲线上给数据标注让位。只改相对数据锚点的物理偏移，数据和轴限不动。"""

from __future__ import annotations

from dataclasses import dataclass
from math import hypot

from . import interference as ink

PT = 25.4 / 72
GAP = 0.25
MAX_SHIFT = 6.0
MAX_POINTS = 12000
MAX_LABELS = 24
MAX_PROJECTIONS = 48000  # 一个候选方向的文字 × 路径节点上限。


def _pair(v):
    return isinstance(v, (list, tuple)) and len(v) == 2 and all(ink._num(x) is not None for x in v)


def _mm(box, w, h):
    return box[0] * w, box[1] * h, box[2] * w, box[3] * h


def _range(a, b, left, right):
    """线段落在文字横向投影内的那段高度。包括水平、竖直、倒向和单点。"""
    x, y = a
    u, v = b
    if x > u:
        x, u = u, x
        y, v = v, y
    if x > right or u < left:
        return None
    if x != u:
        change = (v - y) / (u - x)
        y += max(0.0, left - x) * change
        v -= max(0.0, u - right) * change
    return (y, v) if y <= v else (v, y)


@dataclass(frozen=True)
class _Stroke:
    gid: str
    pad: float
    segments: list
    filled: bool
    clip: tuple

    def ranges(self, left, right):
        x, t, r, b = self.clip
        lo, hi = max(left - self.pad, x), min(right + self.pad, r)
        if lo > hi:
            return
        for a, z in self.segments:
            pair = _range(a, z, lo, hi)
            if pair and pair[1] >= t and pair[0] <= b:
                yield max(t, pair[0]) - self.pad, min(b, pair[1]) + self.pad


def _visible(e):
    return ink.is_visible(e) and ink._field(e, "alpha") != 0


def _neighbours(elements, owner):
    """与本轴同处一块版面的其它坐标轴：`(数据也画在这块版面上的轴, 要整框让开的外框)`。

    与本轴外框重合的是 twinx / twiny，它们的数据和本轴的数据叠在一起看。插图与部分重叠的轴
    整框让开；把本轴整个包住的是母轴，不算障碍。
    """
    axes = {
        e["gid"]: rect
        for e in elements
        if e.get("role") in ("axes", "axes3d") and _visible(e) and (rect := ink.visible_rect(e))
    }
    mine = axes.get(owner)
    shared, blockers = {owner}, []
    for gid, rect in axes.items():
        if mine is None or gid == owner:
            continue
        if all(abs(a - b) <= 1e-3 for a, b in zip(rect, mine, strict=True)):
            shared.add(gid)
        elif ink._intersect(rect, mine) and not ink._contains(rect, mine):
            blockers.append(rect)
    return shared, blockers


def _switches_side(old, new, layers):
    """文字原来整个偏在某条线的一侧时，不能挪到另一侧：「低于限值」不能跑到限值线上方。"""
    for s in layers:
        sides = []
        for x, y, r, b in (old, new):
            spans = list(s.ranges(x, r))
            mid = (y + b) / 2
            if not spans:
                break
            if mid < min(a for a, _ in spans):
                sides.append(-1)
            elif mid > max(z for _, z in spans):
                sides.append(1)
            else:
                break
        if len(sides) == 2 and sides[0] != sides[1]:
            return True
    return False


def _layers(elements, owner, axis, w, h, budget):
    """缺失几何时不猜测空位。带状区间按同一条边界的投影整体预留。"""
    paths = []
    owners, _ = _neighbours(elements, owner)
    for e in elements:
        gid = e.get("gid", "")
        role = e.get("role")
        if role not in ink.DATA_ROLES or ink.owner_axes(gid) not in owners or not _visible(e):
            continue
        g = e.get("geometry") or {}
        if (
            role
            not in (
                "line",
                "linecoll",
                "fill",
                "errorbar",
                "stem_series",
                "scatter",
            )
            or not isinstance(g, dict)
            or not isinstance(g.get("paths"), (list, tuple))
            or not g["paths"]
        ):
            return []
        raw = ink._rect(e.get("clip_bbox")) or ink._rect(g.get("clip"))
        clip = ink._intersect(axis, _mm(raw, w, h)) if raw else axis
        if clip is None:
            continue
        if role == "line" and ink._field(e, "marker") not in (None, "", "None", "none", " "):
            # markevery 等情形不能逐顶点猜测。只使用实画过的标记中心和直径。
            markers = g.get("marker_xy") or []
            diameter = ink._num(g.get("marker_pt"))
            if not isinstance(markers, (list, tuple)):
                return []
            budget -= len(markers)
            if (
                not markers
                or not diameter
                or diameter < 0
                or budget < 0
                or not all(_pair(p) for p in markers)
            ):
                return []
            dots = [((x * w, y * h),) * 2 for x, y in markers]
            paths.append(_Stroke(gid, diameter * PT / 2, dots, False, clip))
        radius = max(0.0, ink._num(g.get("stroke_pt")) or 0) * PT / 2
        for path in g["paths"]:
            if not isinstance(path, dict) or not isinstance(path.get("points"), (list, tuple)):
                return []
            points = path["points"]
            budget -= len(points) + 1
            if budget < 0 or not all(_pair(p) for p in points):
                return []
            if len(points) < 2:
                continue
            xy = [(x * w, y * h) for x, y in points]
            if path.get("closed"):
                xy.append(xy[0])
            paths.append(
                _Stroke(gid, radius, list(zip(xy, xy[1:], strict=False)), role == "fill", clip)
            )
    return paths


def _crossings(text, layers):
    x, y, r, b = text
    return {
        s.gid
        for s in layers
        if not s.filled and any(end >= y and start <= b for start, end in s.ranges(x, r))
    }


def _blocked(text, obstacles, layers):
    """在指定宽度内，把所有不允许的纵向偏移合并成互不相交的区间。"""
    x, y, r, b = text
    spans = []
    for start, t, u, v in obstacles:
        if start <= r + GAP and u >= x - GAP:
            spans.append((t - b - GAP, v - y + GAP))
    for s in layers:
        ranges = list(s.ranges(x - GAP, r + GAP))
        if ranges and s.filled:
            ranges = [(min(a for a, z in ranges), max(z for a, z in ranges))]
        spans.extend((a - b - GAP, z - y + GAP) for a, z in ranges)
    blocked = []
    for a, z in sorted(spans):
        if blocked and blocked[-1][1] >= a:
            start, end = blocked[-1]
            blocked[-1] = (start, max(end, z))
        else:
            blocked.append((a, z))
    return blocked


def _space(members):
    """竖向避让优先。将每段曲线、相邻文字在这列内的投影并起来，取最近的空位。

    `members` = `[(文字框, 轴框, 障碍, 图层)]`。多于一个时求**同一个**偏移，每个成员都要放得下。
    """
    rooms, limits, widths = [], [], []
    for (x, y, r, b), (ax, ay, ar, ab), _, layers in members:
        w, h = r - x, b - y
        rooms.append((ax + GAP - x, ar - GAP - r, ay + GAP - y, ab - GAP - b))
        # 一条曲线包着置信带时要一并让出带宽。其余图中移太远就分不清指哪条线了。
        ribbon = any(s.filled for s in layers) and len({s.gid for s in layers if not s.filled}) == 1
        # 单一路径没有误认其它系列的风险。较矮的图中再让出约一个线宽，
        # 仍须整框留在本轴之内，且偏移不超过文字高度和绝对毫米上限。
        fraction = 0.30 if len(layers) == 1 else 0.25
        limits.append(
            min(8.0 if ribbon else MAX_SHIFT, 2.65 * h + 0.45, fraction * min(ar - ax, ab - ay))
        )
        widths.append(w)
    left, right = max(v[0] for v in rooms), min(v[1] for v in rooms)
    lo, hi = max(v[2] for v in rooms), min(v[3] for v in rooms)
    limit = min(limits)
    best = None
    step = min(min(widths) * 0.65, limit * 0.8)
    for dx in (0.0, -step / 3, step / 3, -2 * step / 3, 2 * step / 3, -step, step):
        if not left <= dx <= right:
            continue
        spans = []
        for (x, y, r, b), _, obstacles, layers in members:
            spans += _blocked((x + dx, y, r + dx, b), obstacles, layers)
        blocked = []
        for a, z in sorted(spans):
            if blocked and blocked[-1][1] >= a:
                blocked[-1] = (blocked[-1][0], max(blocked[-1][1], z))
            else:
                blocked.append((a, z))
        center = min(hi, max(lo, 0.0))
        up, down = next(((a, z) for a, z in blocked if a < center < z), (center, center))
        for dy in (up, down):
            if not lo <= dy <= hi or hypot(dx, dy) > limit:
                continue
            if any(
                _switches_side((x, y, r, b), (x + dx, y + dy, r + dx, b + dy), layers)
                for (x, y, r, b), _, _, layers in members
            ):
                continue
            score = (hypot(1.3 * dx, dy), abs(dx), dy, dx)
            if best is None or score < best:
                best = score
    if best is None:
        return None
    dx, dy = best[3], best[2]
    return [round(dx / PT, 3), round(-dy / PT, 3)], (dx, dy)


def _families(found):
    """各子图里文字相同、在自己轴内位置也相同的标注归为一组。"""
    families = []
    for item in found:
        _, text, owner, (x, y, r, b), (ax, ay, ar, ab) = item[:5]
        here = ((x + r) / 2 - ax) / (ar - ax), ((y + b) / 2 - ay) / (ab - ay)
        for name, owners, there, members in families:
            if (
                name == text
                and owner not in owners
                and max(abs(a - b) for a, b in zip(there, here, strict=True)) <= 0.03
            ):
                owners.add(owner)
                members.append(item)
                break
        else:
            families.append((text, {owner}, here, [item]))
    return [f[3] for f in families]


def inspect(manifest, patches=(), *, plan=False):
    """返回文字和线条的相交对以及可试偏移。含箭头的注释、标题和手调位置不参与试移。"""
    hits, changes = set(), {}
    elements = manifest.get("elements") or []
    labels = [e for e in elements if e.get("role") == "text" and _pair(e.get("offset_pt"))]
    if not labels or len(labels) > MAX_LABELS or not _pair(manifest.get("size_mm")):
        return hits, changes
    w, h = manifest["size_mm"]
    if min(w, h) <= 0:
        return hits, changes
    protected = {
        q.get("gid") for q in patches if q.get("prop") in ("offset_pt", "pos_frac", "pos_data")
    }
    by_gid = {e.get("gid"): e for e in elements}
    hidden = ink.hidden_legends(elements)
    boxes = {
        e["gid"]: _mm(rect, w, h)
        for e in elements
        if e.get("role") in ink.TEXT_ROLES
        and _visible(e)
        and e["gid"].rpartition(".")[0] not in hidden
        and (rect := ink.visible_rect(e))
    }
    axes, found = {}, []
    per_label = MAX_PROJECTIONS // len(labels)
    for label in labels:
        gid = label["gid"]
        owner = ink.owner_axes(gid)
        el = by_gid.get(owner, {})
        if (
            gid not in boxes
            or el.get("role") != "axes"
            or el.get("position_locked")
            or el.get("is_colorbar")
            or el.get("inset_of")
            or label.get("is_callout")
            or ink._field(label, "rotation") not in (None, 0)
            or ink._field(label, "bbox_visible")
            or not (box := ink.visible_rect(el))
        ):
            continue
        rect = boxes[gid]
        ax = _mm(box, w, h)
        if not ink._contains(ax, rect):
            continue
        if owner not in axes:
            axes[owner] = _layers(elements, owner, ax, w, h, min(MAX_POINTS, per_label))
        layers = axes[owner]
        crossed = _crossings(rect, layers)
        hits.update((gid, line) for line in crossed)
        movable = gid not in protected and not any(label["offset_pt"])
        found.append((gid, ink._field(label, "text"), owner, rect, ax, layers, crossed, movable))
    for family in _families(found) if plan else ():
        # 有一个不能动（手调过）就整组不动，各格的标注高低要一致。
        if not any(item[6] for item in family) or not all(item[7] for item in family):
            continue
        members = []
        for gid, _, owner, _, ax, layers, _, _ in family:
            obstacles = [v for name, v in boxes.items() if name != gid]
            obstacles += [_mm(v, w, h) for v in _neighbours(by_gid.values(), owner)[1]]
            members.append((boxes[gid], ax, obstacles, layers))
        if not (trial := _space(members)):
            continue
        offset, (dx, dy) = trial
        for item in family:
            x, y, r, b = boxes[item[0]]
            changes[item[0]], boxes[item[0]] = list(offset), (x + dx, y + dy, r + dx, b + dy)
    return hits, changes


def applied(before, after, offsets):
    """验收到实际偏移，并检查更新没有影响整幅图的轴、数据或其余文字。"""
    if not after or before.get("size_mm") != after.get("size_mm"):
        return False
    w, h = before["size_mm"]
    current = {e["gid"]: e for e in after.get("elements") or []}
    original = {e["gid"]: e for e in before.get("elements") or []}
    if current.keys() != original.keys() or not offsets.keys() <= current.keys():
        return False
    owners = {ink.owner_axes(g) for g in offsets}
    for gid, a in original.items():
        b = current[gid]
        if (
            a.get("role") != b.get("role")
            or a.get("data_fingerprint") != b.get("data_fingerprint")
            or ink._field(a, "text") != ink._field(b, "text")
        ):
            return False
        # 渲染器丢失了路径也会让再次检测变成零相交。仅对移动过标注的轴，
        # 核对数据图元的路径、裁切和可见性，不能把漏检当作成功。
        if a.get("role") in ink.DATA_ROLES and ink.owner_axes(gid) in owners:
            if (
                a.get("geometry") != b.get("geometry")
                or a.get("clip_bbox") != b.get("clip_bbox")
                or _visible(a) != _visible(b)
            ):
                return False
        if a.get("role") not in (*ink.TEXT_ROLES, "axes", "figure"):
            continue
        if gid not in offsets:
            if a.get("bbox") != b.get("bbox"):
                return False
            continue
        if b.get("offset_pt") != offsets[gid] or not (
            _pair(b.get("offset_pt")) and ink.visible_rect(a) and ink.visible_rect(b)
        ):
            return False
        p = _mm(ink.visible_rect(a), w, h)
        q = _mm(ink.visible_rect(b), w, h)
        dx, dy = offsets[gid]
        expected = (p[0] + dx * PT, p[1] - dy * PT, p[2] + dx * PT, p[3] - dy * PT)
        owner = ink.visible_rect(current.get(ink.owner_axes(gid), {}))
        if (
            not owner
            or not ink._contains(_mm(owner, w, h), q)
            or any(abs(u - v) > 0.035 for u, v in zip(expected, q, strict=True))
        ):
            return False
    return True


@dataclass(frozen=True)
class LegendSpace:
    ready: list[str]
    anchor: list[float] | None = None
    blocked: frozenset[str] = frozenset()


def legend_space(manifest, gid, presets) -> LegendSpace | None:
    """用当前实测图例外框和数据路径试排。返回可行的预设和至多一个轴内锚点。

    只预测已有图例平移后的占位，是否采用仍要看真正的重画结果。
    """
    by_gid = {e["gid"]: e for e in manifest.get("elements") or []}
    owner = ink.owner_axes(gid)
    ax = by_gid.get(owner, {})
    leg = by_gid.get(gid, {})
    props = {v["prop"]: v.get("value") for v in leg.get("editable") or ()}
    here = props.get("loc")
    if (
        not owner
        or ax.get("role") != "axes"
        or ax.get("position_locked")
        or ax.get("inset_of")
        or ax.get("is_colorbar")
        or not _pair(manifest.get("size_mm"))
        or here not in presets
        or "loc_anchor" not in props
        or props["loc_anchor"] is not None
        or props.get("loc_frac")
        or not (rect := ink.visible_rect(ax))
        or not (box := ink.visible_rect(leg))
        or not ink._contains(rect, box)
    ):
        return None
    w, h = manifest["size_mm"]
    axis = x, y, right, bottom = _mm(rect, w, h)
    a, b, c, d = _mm(box, w, h)
    dx, dy = c - a, d - b
    ux, uy = right - x - dx, bottom - y - dy
    # 按当前对齐的那一边量 borderaxespad。矮轴中另一边的间隙可能反而更小。
    vertical, horizontal = here.split()
    if horizontal == "center":
        pad = b - y if vertical == "upper" else bottom - d
    else:
        pad = a - x if horizontal == "left" else right - c
    if min(dx, dy) <= 0 or pad < 0 or pad > 5 or min(ux, uy) < max(1.0, pad):
        return None

    def align(loc):
        vertical, horizontal = loc.split()
        return (
            x + {"left": pad, "center": ux / 2, "right": ux - pad}[horizontal],
            y + {"upper": pad, "center": uy / 2, "lower": uy - pad}[vertical],
        )

    first, top = align(here)
    if abs(first - a) > 0.04 or abs(top - b) > 0.04:
        return None
    layers = _layers(by_gid.values(), owner, axis, w, h, MAX_POINTS)
    if not layers:
        return None
    obstacles = [
        _mm(r, w, h)
        for name, e in by_gid.items()
        if name != gid
        and not name.startswith(gid + ".")
        and e.get("role") in ink.TEXT_ROLES
        and _visible(e)
        and (r := ink.visible_rect(e))
    ]
    obstacles += [_mm(r, w, h) for r in _neighbours(by_gid.values(), owner)[1]]
    cache = {}

    def occupied(left):
        if left not in cache:
            cache[left] = _blocked((left, 0, left + dx, dy), obstacles, layers)
        return cache[left]

    ready = []
    for loc in presets:
        left, upper = align(loc)
        if loc != here and not any(u < upper < v for u, v in occupied(left)):
            ready.append(loc)
    if ready:
        return LegendSpace(ready)
    # 八个预设都压线时，在七个横向位置解出竖向空档，优先贴近角落。
    # 用 lower left 的轴坐标锚点，下次换画布时图例仍跟随自己的轴。
    best = None
    inset = max(pad, 0.5)
    lo, hi = y + inset, y + uy - inset
    for j in range(7 if min(ux, uy) >= 2 * inset else 0):
        left = x + inset + (ux - 2 * inset) * j / 6
        available = lo
        for u, v in [*occupied(left), (hi, hi)]:
            if u >= available and available <= hi:
                stop = min(hi, u)
                upper = available if available - lo <= hi - stop else stop
                cost = (
                    min(left - x, right - dx - left) + min(upper - y, bottom - dy - upper),
                    upper,
                    -left,
                )
                if best is None or cost < best:
                    best = cost
            available = max(available, v)
            if available > hi:
                break
    if best is not None:
        _, top, neg_left = best
        anchor = [
            round((-neg_left - x - pad) / (right - x), 4),
            round((bottom - top - dy - pad) / (bottom - y), 4),
        ]
        return LegendSpace([], anchor)

    # 找不到空档可能仅是因为线宽或文字外扩。只有实画曲线穿过预设位置
    # 的不透明背景内部时才延后这个预设。预测不删除候选。
    cover = leg.get("legend_cover")
    if (
        not isinstance(cover, dict)
        or cover.get("status") != "ok"
        or cover.get("opaque") is not True
    ):
        return LegendSpace([])
    lines = []
    for layer in layers:
        e = by_gid[layer.gid]
        if e["role"] == "line" and (rect := ink.visible_rect(e)):
            lines.append((rect, e["geometry"]["paths"]))

    def covered(loc):
        left, top = align(loc)
        inner = ((left + GAP) / w, (top + GAP) / h, (left + dx - GAP) / w, (top + dy - GAP) / h)
        return any(
            ink._intersect(rect, inner) and ink._segments_hit_rect(paths, inner)
            for rect, paths in lines
        )

    if min(dx, dy) <= 2 * GAP or not lines:
        return LegendSpace([])
    return LegendSpace(
        [], blocked=frozenset(loc for loc in presets if loc != here and covered(loc))
    )


def anchored(before, after, gid, anchor):
    """自由锚点必须真的落在自己的轴内，含线宽、点大小与填充区间。"""
    if not after or before.get("size_mm") != after.get("size_mm"):
        return False
    old = {e["gid"]: e for e in before.get("elements") or []}
    new = {e["gid"]: e for e in after.get("elements") or []}
    if old.keys() != new.keys() or any(
        (a.get("role"), a.get("data_fingerprint"), ink._field(a, "text"))
        != (new[k].get("role"), new[k].get("data_fingerprint"), ink._field(new[k], "text"))
        for k, a in old.items()
    ):
        return False
    owner = ink.owner_axes(gid)
    leg = new.get(gid, {})
    actual = ink._field(leg, "loc_anchor")
    if (
        not _pair(actual)
        or ink._field(leg, "loc") != "lower left"
        or list(actual) != anchor
        or not (axis := ink.visible_rect(new.get(owner, {})))
        or not (box := ink._rect(leg.get("bbox")))
        or not ink._contains(axis, box)
    ):
        return False
    w, h = after["size_mm"]
    layers = _layers(new.values(), owner, _mm(axis, w, h), w, h, MAX_POINTS)
    if not layers:
        return False
    left, top, right, bottom = _mm(box, w, h)
    for blocker in _neighbours(new.values(), owner)[1]:
        if ink._intersect((left, top, right, bottom), _mm(blocker, w, h)):
            return False
    for layer in layers:
        spans = list(layer.ranges(left, right))
        if layer.filled and spans:
            spans = [(min(a for a, b in spans), max(b for a, b in spans))]
        if any(a <= bottom and b >= top for a, b in spans):
            return False
    return True
