"""自动排版中按对象类型协调字号。旧组件仍只按比例缩小离群的坐标文字。"""

from __future__ import annotations

import math
from dataclasses import dataclass
from statistics import median_low

from . import interference, preflight, specfix

# 与大图幅缩小共用的阅读下限。出版配置要求更大的字时还要向上取整。
BODY_PT = 7.0
MIN_PT = 6.0


def _field(el, key):
    return next((p for p in el.get("editable") or () if p.get("prop") == key), {})


def _visible(el):
    return interference.is_visible(el) and _field(el, "alpha").get("value") != 0


def _size(el):
    font = _field(el, "fontsize")
    size = font.get("value")
    if font.get("mixed") or type(size) not in (float, int) or not math.isfinite(size) or size <= 0:
        return None
    return size


@dataclass(frozen=True)
class _Style:
    ticks: dict[str, float]
    labels: dict[str, float]
    legend: float
    multiplier: float  # 「×10⁴」里最小的那条；没有或与刻度同号就是无穷大

    @property
    def body(self):
        return min(self.ticks.values())

    def reduce(self, target, ceiling):
        if self.body < 1.30 * target or self.body - target < 1.5:
            return {}
        if not self.labels and self.legend > target:
            return {}
        if self.multiplier < target:  # 它随刻度一起改，会被放大
            return {}
        result = {k: target for k in self.ticks}
        for gid, current in self.labels.items():
            # 不重置轴标题和刻度之间原有的区分，也不让图例突然压过轴标题。
            size = max(target, round(current * target / self.body, 2))
            if ceiling is not None:
                size = min(size, ceiling)
            if size < min(self.legend, current) or size > current:
                return {}
            if current > self.body and size <= target:
                return {}
            if size < current:
                result[gid] = size
        return result


def _style(manifest, mains):
    if not mains or any(
        m.get("role") != "axes" or m.get("position_locked") or not _visible(m) for m in mains
    ):
        return None
    owners = {m["gid"] for m in mains}
    elements = manifest.get("elements") or []
    # 看得到的刻度文字才参与。共享坐标图内部常有只画刻度线、不画数字的轴。
    marks = set()
    for el in elements:
        if el.get("role") != "ticklabel" or not _visible(el):
            continue
        if not str(_field(el, "text").get("value") or "").strip():
            continue
        start, sep, _ = el["gid"].partition("ticklabels_")
        if sep:
            marks.add(start + "ticks")
    ticks, labels = {}, {}
    legend, multiplier = 0.0, math.inf
    for el in elements:
        role = el.get("role")
        if role not in ("ticks", "axis_label", "legend", "legend_text") or not _visible(el):
            continue
        if role in ("legend", "legend_text"):
            legend = max(legend, _size(el) or 0)
            continue
        gid = el["gid"]
        if interference.owner_axes(gid) not in owners:
            continue
        if role == "ticks":
            if gid not in marks:
                continue
            multiplier = min(multiplier, _field(el, "fontsize").get("multiplier_pt", math.inf))
            group = ticks
        else:
            if not str(_field(el, "text").get("value") or "").strip():
                continue
            group = labels
        size = _size(el)
        if size is None or gid in group:
            return None
        group[gid] = size
    # 原图本来分主次、轴标题很小、手工给不同子图不同字号时没有唯一参考值。
    if not ticks or len(set(ticks.values())) != 1 or len(set(labels.values())) > 1:
        return None
    base = min(ticks.values())
    # 小原稿的正文可能还没被规范修到下限。保留这张票，数值随后按下限计。
    # 小到不足正文一半的刻度可能是刻意藏起的，不宜作参照。
    if base < 0.5 * BODY_PT or (labels and min(labels.values()) < base):
        return None
    return _Style(ticks, labels, legend, multiplier)


def match(figures, profile, protected):
    """只返回需要修改的 gid → 字号。已有字号覆盖也可作为对照，但不改它。"""
    if len(figures) < 2:
        return {}
    styles = {}
    for key, (m, mains) in figures.items():
        if style := _style(m, mains):
            styles[key] = style
    if len(styles) < 2:
        return {}
    lower, upper = specfix.axis_font_bounds(profile)
    if upper is not None and upper < lower:
        return {}
    # 偶数张图取中间两个中的小者，避免把只有一条线的超大原稿当成所有图的目标。
    common = median_low(max(lower, BODY_PT, s.body) for s in styles.values())
    if upper is not None and common > upper:
        return {}
    return {
        k: target
        for k, style in styles.items()
        if k not in protected and (target := style.reduce(common, upper))
    }


def applied(manifest, targets):
    """热态回读完整、值一致才接受。不能只看是否产生了覆盖。"""
    remaining = set(targets)
    for el in manifest.get("elements") or ():
        gid = el.get("gid")
        if gid in remaining:
            size = _size(el)
            if size is None or abs(size - targets[gid]) > 0.01:
                return False
            if el.get("role") == "legend":
                sizes = preflight.legend_entry_sizes(manifest).get(gid, [])
                if not sizes or any(abs(v - targets[gid]) > 0.01 for v in sizes):
                    return False
            remaining.remove(gid)
    return not remaining


# 同一脚本中字号不同的同类文字保留作者意图。不同类单独投票，不能让一篇有
# 二十个刻度的小图比另一篇只有一幅图的稿件多二十票。
def _categories(manifest, mains):
    if not mains or any(
        not _visible(m) or m.get("position_locked") or m.get("role") != "axes" for m in mains
    ):
        return {}
    main = {m["gid"] for m in mains}
    elements = manifest.get("elements") or []
    bars = {
        e["gid"]
        for e in elements
        if e.get("is_colorbar") and e.get("role") == "axes" and _visible(e)
    }
    allowed = main | bars
    legend_sizes = preflight.legend_entry_sizes(manifest)
    hidden = interference.hidden_legends(elements)
    ticks = {
        str(e["gid"]).partition("ticklabels_")[0] + "ticks"
        for e in elements
        if e.get("role") == "ticklabel"
        and _visible(e)
        and str(_field(e, "text").get("value") or "").strip()
    }
    groups = {}
    by_axis = {}
    skip = set()
    for e in elements:
        role = e.get("role")
        gid = str(e.get("gid") or "")
        owner = interference.owner_axes(gid)
        if not gid or not _visible(e) or (owner and owner not in allowed):
            continue
        if role == "ticks":
            if gid not in ticks:
                continue
            kind = "bar_tick" if owner in bars else "tick"
        elif role == "legend":
            # 读图例条目本身。容器的 fontsize 是一个写入口，未必等于图上每一行。
            if not legend_sizes.get(gid):
                continue
            if len(set(legend_sizes[gid])) != 1:
                skip.add("legend")
                continue
            kind = "legend"
        else:
            if not str(_field(e, "text").get("value") or "").strip():
                continue
            if role == "legend_text" and gid.endswith(".title"):
                if gid.removesuffix(".title") in hidden:
                    continue
                kind = "legend_title"
            elif role == "axis_label" and owner:
                kind = "bar_label" if owner in bars else "label"
            elif role == "title" and owner:
                kind = "title" if gid.endswith(".title") else gid.rpartition(".")[2]
            elif role == "text" and e.get("figure_label") in ("suptitle", "supxlabel", "supylabel"):
                kind = "suptitle" if e["figure_label"] == "suptitle" else "superlabel"
            elif (
                role == "text"
                and owner
                and e.get("offset_pt") is not None
                and not e.get("is_callout")
            ):
                kind = "annotation"
            else:
                continue
        size = _size(e)
        current = groups.setdefault(kind, {})
        if size is None or gid in current or size < 0.5 * BODY_PT:
            skip.add(kind)
            continue
        if kind == "legend" and abs(size - legend_sizes[gid][0]) > 0.01:
            skip.add(kind)
        # 同一坐标轴上刻意区分的横纵标题等不参与协调。不同主轴可以
        # 各有统一但彼此不同的字号，预先组好的单份脚本尤其常见。
        if by_axis.setdefault((owner, kind), size) != size:
            skip.add(kind)
        current[gid] = size
    return {k: g for k, g in groups.items() if k not in skip}


def _common(sizes, floor, ceiling):
    if ceiling is not None and ceiling < floor:
        return None
    # 统一到最小的可读字号。只因字号不同就放大较小稿件，可能压住原本清楚的线。
    target = min(sizes)
    if ceiling is not None:
        target = min(target, ceiling)
    return max(floor, target)


#: (小的一级, 大的一级)。原稿里大的那级严格更大时，协调后仍要严格更大。
_LEVELS = (
    ("tick", "label"),
    ("bar_tick", "bar_label"),
    ("legend", "legend_title"),
    ("label", "title"),
    ("label", "title_left"),
    ("label", "title_right"),
    ("legend_title", "title"),
    ("title", "suptitle"),
)


def _by_axis(groups):
    by_axis = {}
    for kind, entries in groups.items():
        for gid, size in entries.items():
            by_axis.setdefault(interference.owner_axes(gid), {})[kind] = size
    title = next(iter(groups.get("suptitle", {}).values()), None)
    if title is not None:
        for current in by_axis.values():
            current["suptitle"] = title
    return by_axis


def _ceiling(kind, profile):
    return specfix.font_bounds("legend" if kind == "legend" else "ticks", profile or {})[1]


def _keep_apart(by_panel, votes, targets, profile):
    """整组一起定档：小的一级抬到下限后，大的一级整组再高一磅，期刊上限内放不下才相等。"""
    axes = [a for groups in by_panel.values() for a in _by_axis(groups).values()]
    for minor, major in _LEVELS:
        if minor not in targets or not any(
            minor in a and major in a and a[major] > a[minor] for a in axes
        ):
            continue
        # 原来的目标本来就拉得开时不动它。
        need = targets[minor] + 1
        if (ceiling := _ceiling(major, profile)) is not None:
            need = max(targets[minor], min(need, ceiling))
        if major in targets:
            if targets[major] <= targets[minor]:
                targets[major] = need
        elif major in votes and min(votes[major]) <= targets[minor]:
            targets[major] = need


def _lift(groups, chosen, targets, profile):
    """下面一级抬高后顶到或越过上面一级时抬上面一级，不能为此把整张图的字号都撤回。

    原稿严格大于的仍要严格大于；原稿同号的跟到同号即可。
    """
    by_axis = _by_axis(groups)
    for minor, major in _LEVELS:
        for current in by_axis.values():
            # 选中的是整张图的各级文字，某一条轴上不一定都有。
            if minor not in chosen or minor not in current or major not in current:
                continue
            if current[major] < current[minor]:
                continue
            strict = current[major] > current[minor]
            x, y = chosen[minor], chosen.get(major, current[major])
            if y > x or (not strict and y == x):
                continue
            goal = x
            if strict:
                # 同页其它图的那一档够高就用它，否则只高一磅。
                goal = targets.get(major, 0)
                goal = goal if goal > x else x + 1
            if (ceiling := _ceiling(major, profile)) is not None:
                goal = min(goal, ceiling)
            if goal >= x:
                chosen[major] = goal


def _hierarchy(groups, chosen, profile=None):
    """逐轴保护原来的字号层次。撤回某一项后，邻近项也须再次核对。"""
    by_axis = _by_axis(groups)
    while chosen:
        count = len(chosen)
        for current in by_axis.values():
            for minor, major in _LEVELS:
                if minor not in current or major not in current:
                    continue
                a, b = current[minor], current[major]
                x, y = chosen.get(minor, a), chosen.get(major, b)
                top = _ceiling(major, profile)
                merged = b > a and y == x and (top is None or x < top)
                if (b >= a and y < x) or (b < a and y > x) or merged:
                    chosen.pop(major, None)
                    chosen.pop(minor, None)
        if len(chosen) == count:
            break


def match_roles(figures, profile, protected):
    """在各份脚本内及脚本之间协调同类可见对象，按整张稿件回读和撤销。"""
    if sum(len(axes) for _, axes in figures.values()) < 2:
        return {}
    by_panel = {k: _categories(m, axes) for k, (m, axes) in figures.items()}
    votes = {}
    for groups in by_panel.values():
        for kind, entries in groups.items():
            votes.setdefault(kind, []).extend(set(entries.values()))
    targets = {}
    for kind, sizes in votes.items():
        if len(sizes) < 2:
            continue
        lo, hi = specfix.font_bounds("legend" if kind == "legend" else "ticks", profile)
        floor = max(lo, BODY_PT)
        target = _common(sizes, floor, hi)
        if target is not None:
            targets[kind] = target
    # 只有一张稿带图例时，别让演示稿的字号给一整排图撑出一条空白。
    # 仅在已经有跨稿共识、且图例显著大于对应正文时向下协调。
    for kind, peer in (("legend", "label"), ("legend_title", "title")):
        sizes = votes.get(kind, ())
        if len(sizes) != 1 or peer not in targets or sizes[0] <= targets[peer] + 1:
            continue
        lo, hi = specfix.font_bounds("legend" if kind == "legend" else "ticks", profile)
        target = _common([targets[peer]], max(lo, BODY_PT), hi)
        if target is not None and target < sizes[0]:
            targets[kind] = target
    _keep_apart(by_panel, votes, targets, profile)
    result = {}
    for key, groups in by_panel.items():
        if key in protected:
            continue
        proposal = {}
        current = {k: min(g.values()) for k, g in groups.items()}
        chosen = {}
        for kind, goal in targets.items():
            if kind not in current:
                continue
            # 放大时只允许一档。更大的跳变交给期刊下限和实测的规范修正。
            if goal <= current[kind] + 1:
                chosen[kind] = goal
        _lift(groups, chosen, targets, profile)
        _hierarchy(groups, chosen, profile)
        for kind, goal in chosen.items():
            for gid, size in groups[kind].items():
                if abs(goal - size) > 0.01:
                    proposal[gid] = goal
        if proposal:
            result[key] = proposal
    return result
