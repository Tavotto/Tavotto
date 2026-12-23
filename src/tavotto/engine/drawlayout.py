"""示意图部件之间的空间关系与图内复用（ADR 0223 修订 2026-12-23）：模型只说关系，位置由这里算。

* `clean` / `solve`：对齐、相接、包含、等大、等距 → 改部件的框。每条规则里**第一个部件是基准**，其余的迁就它，所以结果唯一、好解释。
  互相矛盾的丢掉最次要的那条再解，不整张作废；丢了哪些照实带回去。
* `refit`：画好的条目从一个框搬到另一个框（平移、缩放、镜像）。挪框不必请模型重画，同样的东西也不必画两遍。

不认识任何学科的东西，只有框和图形。纯标准库；坐标是图内毫米、y 向下。
"""

from __future__ import annotations

import copy
import math

RULES = ("touch", "inside", "align", "same_size", "spread")
EDGES = ("left", "right", "top", "bottom", "centerX", "centerY")
SIDES = ("n", "s", "e", "w")
_SIDE_WORDS = {"top": "n", "bottom": "s", "right": "e", "left": "w"}
#: 差这么多毫米以内算满足
TOLERANCE = 0.05
_SWEEPS = 60


def _num(v: object) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)


def clean(raw: object, name_of) -> list[dict]:
    """模型写的规则 → 规范写法；看不懂的、指不到部件的不要。`name_of`：模型写的名字 → 部件名或 None。"""
    out: list[dict] = []
    for r in raw if isinstance(raw, list) else []:
        if not isinstance(r, dict) or r.get("rule") not in RULES:
            continue
        said = r.get("parts") if isinstance(r.get("parts"), list) else []
        names = list(dict.fromkeys(n for n in map(name_of, said) if n))
        rule: dict = {"rule": r["rule"], "parts": names}
        if len(names) < (3 if r["rule"] == "spread" else 2):
            continue
        if r["rule"] == "touch":
            side = _SIDE_WORDS.get(r.get("side"), r.get("side"))
            if side not in SIDES:
                continue
            rule.update(side=side, gap_mm=max(0.0, r["gap_mm"]) if _num(r.get("gap_mm")) else 0.0)
        elif r["rule"] == "inside":
            rule["margin_mm"] = max(0.0, r["margin_mm"]) if _num(r.get("margin_mm")) else 1.0
        elif r["rule"] == "align":
            if r.get("edge") not in EDGES:
                continue
            rule["edge"] = r["edge"]
        elif r["rule"] == "same_size":
            rule["axis"] = r["axis"] if r.get("axis") in ("w", "h") else "both"
        else:
            rule["axis"] = "y" if r.get("axis") == "y" else "x"
        if rule not in out:
            out.append(rule)
    return out


def _edge(b: list[float], edge: str) -> tuple[int, float]:
    k = 0 if edge in ("left", "right", "centerX") else 1
    at = {"left": 0.0, "top": 0.0, "right": 1.0, "bottom": 1.0}.get(edge, 0.5)
    return k, b[k] + at * b[k + 2]


def _targets(rule: dict, boxes: dict[str, list[float]]) -> dict[str, list[float]]:
    """这条规则要求各部件的框是什么（基准不动）。"""
    names = rule["parts"]
    want = {n: list(boxes[n]) for n in names}
    ref = want[names[0]]
    kind = rule["rule"]
    if kind == "align":
        k, at = _edge(ref, rule["edge"])
        for n in names[1:]:
            want[n][k] += at - _edge(want[n], rule["edge"])[1]
    elif kind == "touch":  # 一个挨一个往同一侧排
        k, gap = (0 if rule["side"] in "ew" else 1), rule["gap_mm"]
        for a, b in zip(names, names[1:]):
            p, q = want[a], want[b]
            q[k] = p[k] + p[k + 2] + gap if rule["side"] in "es" else p[k] - gap - q[k + 2]
    elif kind == "inside":
        m = min(rule["margin_mm"], ref[2] / 3, ref[3] / 3)
        for n in names[1:]:
            b = want[n]
            fit = min(1.0, (ref[2] - 2 * m) / b[2], (ref[3] - 2 * m) / b[3])
            for k in (0, 1):
                mid = b[k] + b[k + 2] / 2
                b[k + 2] *= fit
                b[k] = min(max(mid - b[k + 2] / 2, ref[k] + m), ref[k] + ref[k + 2] - m - b[k + 2])
    elif kind == "same_size":
        for n in names[1:]:
            for k in (0, 1):
                if rule["axis"] in ("both", "wh"[k]):
                    want[n][k] += (want[n][k + 2] - ref[k + 2]) / 2
                    want[n][k + 2] = ref[k + 2]
    else:  # spread：两头不动，中间的间隙相等
        k = 0 if rule["axis"] == "x" else 1
        order = sorted(names, key=lambda n: want[n][k] + want[n][k + 2] / 2)
        first, last = want[order[0]], want[order[-1]]
        room = last[k] - first[k] - first[k + 2] - sum(want[n][k + 2] for n in order[1:-1])
        at = first[k] + first[k + 2]
        for n in order[1:-1]:
            at += room / (len(order) - 1)
            want[n][k] = at
            at += want[n][k + 2]
    return want


def _off(rule: dict, boxes: dict[str, list[float]]) -> float:
    want = _targets(rule, boxes)
    return max(abs(a - b) for n, w in want.items() for a, b in zip(w, boxes[n]))


_BACK = {"n": "s", "s": "n", "e": "w", "w": "e"}


def as_placed(rules: list[dict], boxes: dict[str, list[float]]) -> list[dict]:
    """「甲、乙相接，side: n」有人当成「乙在甲上面」，有人当成「甲在乙上面」。框是一个个算好写下来的，比这个字可靠：
    框里明摆着在另一侧的，照框的来——不然上下层会整个颠倒，图就讲错了。各对说法不一的那条不要。"""
    out = []
    for rule in rules:
        if rule["rule"] != "touch":
            out.append(rule)
            continue
        k, sign = (0 if rule["side"] in "ew" else 1), (1 if rule["side"] in "es" else -1)
        said = []
        for a, b in zip(rule["parts"], rule["parts"][1:]):
            p, q = boxes[a], boxes[b]
            # 乙相对甲往说的那一侧偏了多少；偏得不明显（不到较小那个的四分之一）的不算数
            off = sign * (q[k] + q[k + 2] / 2 - p[k] - p[k + 2] / 2)
            said.append(0 if abs(off) < min(p[k + 2], q[k + 2]) / 4 else 1 if off > 0 else -1)
        if -1 not in said:
            out.append(rule)
        elif 1 not in said:
            out.append({**rule, "side": _BACK[rule["side"]]})
    return out


def solve(
    boxes: dict[str, list[float]], rules: list[dict]
) -> tuple[dict[str, list[float]], list[dict]]:
    """→ `(新的框, 没能满足的规则)`。没被规则点到的部件，本来在哪个部件里面，就跟着那个部件走。"""
    live, dropped = list(rules), []
    while True:
        now = {n: list(b) for n, b in boxes.items()}
        for _ in range(_SWEEPS):
            for rule in live:
                now.update(_targets(rule, now))
            if all(_off(rule, now) <= TOLERANCE for rule in live):
                break
        broken = [r for r in live if _off(r, now) > TOLERANCE]
        if not broken:
            break
        # 越靠后的种类越次要；同类里丢后写的
        worst = max(broken, key=lambda r: (RULES.index(r["rule"]), live.index(r)))
        live.remove(worst)
        dropped.append(worst)
    placed = {n for r in live for n in r["parts"]}
    for n, box in boxes.items():
        if n not in placed:
            now[n] = carried(box, boxes, now, skip=n)
    return now, dropped


def _holder(box: list[float], boxes: dict[str, list[float]], skip: str | None) -> str | None:
    eps = 0.01
    homes = [
        n
        for n, b in boxes.items()
        if n != skip
        and b[2] * b[3] > box[2] * box[3]
        and all(
            b[k] - eps <= box[k] and box[k] + box[k + 2] <= b[k] + b[k + 2] + eps for k in (0, 1)
        )
    ]
    return min(homes, key=lambda n: boxes[n][2] * boxes[n][3], default=None)


def carried(
    box: list[float],
    before: dict[str, list[float]],
    after: dict[str, list[float]],
    skip: str | None = None,
) -> list[float]:
    """原来在某个部件里面的东西（小部件、文字的位置）跟着那个部件一起挪、一起缩放。"""
    home = _holder(box, before, skip)
    if home is None or before[home] == after[home]:
        return list(box)
    (sx, dx), (sy, dy) = (_axis(before[home], after[home], k) for k in (0, 1))
    return [box[0] * sx + dx, box[1] * sy + dy, box[2] * sx, box[3] * sy]


def _axis(a: list[float], b: list[float], k: int, flip: bool = False) -> tuple[float, float]:
    s = b[k + 2] / a[k + 2] if a[k + 2] > 1e-9 else 1.0
    if flip:
        return -s, b[k] + b[k + 2] + a[k] * s
    return s, b[k] - a[k] * s


def refit(items: list[dict], src: list[float], dst: list[float], mirror: str = "") -> list[dict]:
    """条目从框 `src` 搬进框 `dst`；`mirror` 含 `x` = 左右翻，含 `y` = 上下翻。圆仍是圆，线宽不变。"""
    fx, fy = "x" in mirror, "y" in mirror
    if list(src) == list(dst) and not mirror:
        return items
    heap = ("stack", "pack")  # 一颗颗挨着的不能压扁：等比缩放，放在正中
    if any(isinstance(it.get("repeat"), dict) and set(heap) & set(it["repeat"]) for it in items):
        k = min(dst[2] / max(src[2], 1e-6), dst[3] / max(src[3], 1e-6))
        w, h = src[2] * k, src[3] * k
        dst = [dst[0] + (dst[2] - w) / 2, dst[1] + (dst[3] - h) / 2, w, h]
    (sx, dx), (sy, dy) = _axis(src, dst, 0, fx), _axis(src, dst, 1, fy)
    ax, ay = abs(sx), abs(sy)
    u = min(ax, ay)
    closed = {it.get("name"): _closed(it) for it in items}

    def spot(p: list) -> list:
        return [p[0] * sx + dx, p[1] * sy + dy, *p[2:]]

    out = []
    for it in items:
        it = copy.deepcopy(it)
        rep = it.get("repeat") if isinstance(it.get("repeat"), dict) else None
        along = rep is not None and "along" in rep
        if isinstance(it.get("at"), list) and len(it["at"]) >= 2 and all(map(_num, it["at"][:2])):
            it["at"] = spot(it["at"])
        if it.get("kind") == "curve" and isinstance(it.get("points"), list):
            if along:  # 沿线排的小零件：点只管自己的形状
                kx, ky = (-u if fx else u), (-u if fy else u)
                it["points"] = [[p[0] * kx, p[1] * ky, *p[2:]] for p in it["points"]]
            else:
                it["points"] = [spot(p) for p in it["points"]]
        turn = it["rotationDeg"] if _num(it.get("rotationDeg")) else 0.0
        size = it.get("size_mm")
        if _num(size):
            it["size_mm"] = size * u
        elif isinstance(size, list) and len(size) == 2 and all(map(_num, size)):
            round_ = it.get("kind") == "shape" and abs(size[0] - size[1]) < 1e-6
            round_ = round_ and it.get("shape", "ellipse") in ("ellipse", "star", "polygon")
            quarter = turn % 180
            kx, ky = (ax, ay) if quarter == 0 else (ay, ax) if quarter == 90 else (u, u)
            if along or round_:
                kx = ky = u
            it["size_mm"] = [size[0] * kx, size[1] * ky]
        if fx or fy:
            turn = turn if fx and fy else -turn
            if fy and it.get("kind") == "shape":
                turn += 180
            turn = (turn + 180) % 360 - 180
            it.pop("rotationDeg", None)
            if turn:
                it["rotationDeg"] = turn
        if _num(it.get("cornerRadius")):
            it["cornerRadius"] *= u
        if rep is not None:
            for key in ("jitter_mm", "side_mm"):
                if _num(rep.get(key)):
                    rep[key] *= u
            if fx != fy and _num(rep.get("side_mm")) and not closed.get(rep.get("along")):
                rep["side_mm"] = -rep["side_mm"]
            gap = rep.get("gap_mm")
            if _num(gap):
                rep["gap_mm"] = gap * u if along or ax == ay else [gap * ax, gap * ay]
            elif isinstance(gap, list) and len(gap) == 2 and all(map(_num, gap)):
                rep["gap_mm"] = [gap[0] * ax, gap[1] * ay]
        out.append(it)
    return out


def _closed(it: dict) -> bool:
    return it.get("kind") == "shape" or it.get("closed") is True


def renamed(items: list[dict], name: str) -> list[dict]:
    """条目换一套名字（第一条 = `name`，其余 `name·2`…），彼此的引用跟着换。"""
    new = {it["name"]: name if k == 0 else f"{name}·{k + 1}" for k, it in enumerate(items)}
    out = []
    for it in items:
        it = {**copy.deepcopy(it), "name": new[it["name"]]}
        if "block" in it:
            it["block"] = name
        rep = it.get("repeat")
        if isinstance(rep, dict) and rep.get("along") in new:
            rep["along"] = new[rep["along"]]
        out.append(it)
    return out


def cells(box: list[float], cols: int, rows: int, gap: list[float]) -> list[list[float]]:
    """把框分成 `cols × rows` 格（格与格之间留 `gap`，太大就收小），先行后列。"""
    gx = min(gap[0], box[2] / cols / 2) if cols > 1 else 0.0
    gy = min(gap[1], box[3] / rows / 2) if rows > 1 else 0.0
    w, h = (box[2] - gx * (cols - 1)) / cols, (box[3] - gy * (rows - 1)) / rows
    return [
        [box[0] + c * (w + gx), box[1] + r * (h + gy), w, h]
        for r in range(rows)
        for c in range(cols)
    ]
