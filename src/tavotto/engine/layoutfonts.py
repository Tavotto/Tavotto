"""自动排版时，让不同脚本的坐标文字使用接近的字号。

只处理各自内部已经一致、相互差别很大的组。每张图一票。依照同一个比例
缩小该图的刻度与轴标题，保留脚本中的层级。标题、数据标注和图例另有用途。
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from statistics import median_low

from . import interference, specfix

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
            remaining.remove(gid)
    return not remaining
