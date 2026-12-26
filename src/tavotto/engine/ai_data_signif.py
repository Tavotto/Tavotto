"""显著性标注（ADR 0178 修订 2026-12-25）：用户自己填的「哪两组、P 值多少」，画成比较图上的括号加星号 / P 值。

**这里不做检验，也不推荐做哪一种**：P 值只来自用户填的内容，没填就什么都不画。两端用类别名与分组名指认，不用序号——
换了列、换了画法，对不上的那一处不画，不会标到别的组上。
"""

from __future__ import annotations

import re
from dataclasses import replace
from statistics import fmean

from . import ai_data_figure as adf

#: 图上写什么：星号 / P 值
STYLES = ("star", "p")
#: 星号的分界（从严到宽）；不小于最后一档写 `ns`
STARS = ((0.001, "***"), (0.01, "**"), (0.05, "*"))
NOT_SIGNIFICANT = "ns"
_MAX_NAME = 400
_P = re.compile(r"(<?)\s*(\d+(?:\.\d*)?|\.\d+)(?:[eE]([+-]?\d{1,3}))?")


def parse_p(text) -> str | None:
    """用户填的 P 值 → 规范写法（保留用户写的位数，`.03` 补成 `0.03`，`<0.001` 原样）；不是 (0, 1] 里的数 = None。
    「小于」只认不超过 0.05 的界：更大的界说不出显著与否。"""
    if not isinstance(text, str) or len(text) > 32:
        return None
    m = _P.fullmatch(text.strip().replace("＜", "<"))
    if m is None:
        return None
    less, digits, exp = m.groups()
    value = float(digits + (f"e{exp}" if exp else ""))
    if not 0 < value <= 1 or (less and value > 0.05):
        return None
    digits = ("0" if digits.startswith(".") else "") + digits.rstrip(".")
    return less + digits + (f"e{int(exp)}" if exp else "")


def stars(p: str) -> str:
    """规范写法的 P 值 → 星号。`P = 0.05` 不小于 0.05，写 `ns`；`P < 0.05` 写一颗星。"""
    less, value = p.startswith("<"), float(p.lstrip("<"))
    for bound, mark in STARS:
        if value < bound or (less and value == bound):
            return mark
    return NOT_SIGNIFICANT


def label(p: str, style: str) -> str:
    """图上的文字；P 是斜体（mathtext），很小的数写成 10 的幂。"""
    if style == "star":
        return stars(p)
    sign, digits = ("<", p[1:]) if p.startswith("<") else ("=", p)
    if "e" in digits:
        base, exp = digits.split("e")
        digits = rf"{base} $\times$ 10$^{{{int(exp)}}}$"
    return rf"$P$ {sign} {digits}"


def _end(raw) -> tuple[str, str]:
    if (
        not isinstance(raw, list)
        or len(raw) != 2
        or not all(isinstance(v, str) and len(v) <= _MAX_NAME for v in raw)
    ):
        raise ValueError("end")
    return raw[0], raw[1]


def parse(raw) -> dict | None:
    """请求里的 `answers.signif`：`{"as": "star" | "p", "pairs": [{"a": [类别, 分组], "b": [...], "p": "0.004"}]}` → 规范形状。
    没有一处 = None。形状不对、两端相同、同一对写了两次、P 值不成立 → `ValueError`。"""
    if raw is None:
        return None
    if not isinstance(raw, dict) or raw.get("as") not in STYLES:
        raise ValueError("as")
    pairs = raw.get("pairs")
    if not isinstance(pairs, list):
        raise ValueError("pairs")
    out, seen = [], set()
    for item in pairs:
        if not isinstance(item, dict):
            raise ValueError("pair")
        a, b, p = _end(item.get("a")), _end(item.get("b")), parse_p(item.get("p"))
        if a == b or p is None or frozenset((a, b)) in seen:
            raise ValueError("pair")
        seen.add(frozenset((a, b)))
        out.append((a, b, p))
    return {"as": raw["as"], "pairs": out} if out else None


def drawable(recipe) -> bool:
    """这份配方画的是不是「几组并排比较」：竖着画、不分面、一个纵轴、有横轴类别或分组。排序图由 `ai_data_recipe.signif_positions` 另外排除。"""
    return (
        recipe.family in ("comparison", "distribution")
        and not {layer.mark for layer in recipe.layers} & {"hist", "ecdf", "density"}
        and recipe.orient == "v"
        and recipe.facet is None
        and len(recipe.y) == 1
        and (recipe.x is not None or recipe.group is not None)
    )


def positions(values, recipe) -> list[tuple[str, str]]:
    """图上能标的位置（类别, 分组），从左到右；不到两个 = 空。`values` 是套过处理规则的数据。
    格子与次序和运行时的 `comparison_data` 相同（测试逐个比对）；这里不引用模板，免得与配方互相依赖。"""
    header = list(values.columns)
    xi = header.index(recipe.x) if recipe.x else None
    gi = header.index(recipe.group) if recipe.group else None
    yi = header.index(recipe.y[0])
    cells: dict[tuple[str, str], list[float]] = {}
    for r in values.rows:
        c = r[xi].strip() if xi is not None else ""
        g = r[gi].strip() if gi is not None else ""
        if (xi is not None and not c) or (gi is not None and not g):
            continue
        kind, v = adf.parse_cell(r[yi])
        if kind == "numeric":
            cells.setdefault((c, g), []).append(v)
    cats = list(dict.fromkeys(c for c, _g in cells))
    groups = list(dict.fromkeys(g for _c, g in cells))
    if recipe.order != "as_given":
        mean = {
            c: fmean([v for (cc, _g), vs in cells.items() if cc == c for v in vs]) for c in cats
        }
        cats.sort(key=mean.__getitem__, reverse=recipe.order == "value_desc")
    out = [(c, g) for c in cats for g in groups if (c, g) in cells]
    return out if len(out) > 1 else []


def marked(recipe, asked: dict | None, at):
    """把用户填的标注放进配方；两端不都在这张图上（`at`）的那几处不放。没有可放的 = 原样返回（脚本逐字不变）。"""
    if asked is None:
        return recipe
    pairs = tuple((*a, *b, p) for a, b, p in asked["pairs"] if a in at and b in at)
    return replace(recipe, signif=pairs, signif_as=asked["as"]) if pairs else recipe


def problems(recipe, at) -> bool:
    """配方里的标注不合格（`validate_recipe`）。`at` 是图上能标的位置；None = 没有数据可核，只看写法。"""
    if not recipe.signif:
        return recipe.signif_as is not None
    if recipe.signif_as not in STYLES or not drawable(recipe):
        return True
    if any(parse_p(m[4]) != m[4] or m[:2] == m[2:4] for m in recipe.signif):
        return True
    return at is not None and any(m[:2] not in at or m[2:4] not in at for m in recipe.signif)
