"""从零画整张机理图时，模型自己挑的过艳颜色收一收（ADR 0223）。

只管这一条路（`draw_svg` → `svgdraw.drawn_objects`）。一句话继续改、逐项添加、改色、样式变量与用户存的样式色
一律给什么写什么。整图里这些颜色照原样：指令里写明的色值（`said`，程序自己认）、页面上已有的颜色
（`colours`）、稿子根标签 `data-keep` 声明的（`declared`，用户点名的颜色名与学科约定色靠模型列出）。
漏列的会被收低，用户可以再说一句改回（续改不收色）。

收色保明度与色相。两种原本分得开的颜色收完靠得太近时，把收得最多的那个少收一档，直到分得开。
"""

from __future__ import annotations

import re
from functools import lru_cache
from itertools import combinations

from . import palettecolor

#: 由紧到松的几档（HSV 饱和度上限 %，8 位 sRGB 最大通道差）。末档之后是原色。产品默认值，非期刊标准。
#: 只压刺眼的那一截：收得再紧，橙和蓝会发褐发灰。
LEVELS = ((80, 200), (90, 230))
#: CAM02-UCS 色差：原本差到 `DISTINCT` 的两色，收完至少要保住 `min(原差 × KEEP_RATIO, ENOUGH)`。
DISTINCT = 10.0
KEEP_RATIO = 0.7
ENOUGH = 18.0
#: `data-keep` 最多认几种颜色：超出的按书写顺序舍掉后面的，防止把所有颜色都列进去。
MAX_KEEP = 24
REASONS = frozenset(
    "user reference canvas fluorescence indicator scale regulation standard".split()
)

_LINEAR = tuple(palettecolor._srgb_to_linear(i / 255) for i in range(256))  # noqa: SLF001
_HEX = re.compile(r"#(?:[0-9a-fA-F]{6}|[0-9a-fA-F]{3})(?![0-9a-zA-Z_])")
_RGB = re.compile(r"rgb\(\s*(\d{1,3})\s*,\s*(\d{1,3})\s*,\s*(\d{1,3})\s*\)", re.I)
_ROOT = re.compile(r"<svg\b(?:[^<>\"']|\"[^\"]*\"|'[^']*')*>")
_KEEP = re.compile(r"\sdata-keep\s*=\s*(?:\"([^\"]*)\"|'([^']*)')")


def _lightness(r: int, g: int, b: int) -> float:
    # 与检查文字对比度时相同的相对亮度。
    return 0.2126 * _LINEAR[r] + 0.7152 * _LINEAR[g] + 0.0722 * _LINEAR[b]


def _hex6(value: str) -> str:
    v = value.lower()
    return "#" + "".join(c * 2 for c in v[1:]) if len(v) == 4 else v


def said(instruction: object) -> frozenset[str]:
    """指令里直接写的色值（`#RGB`、`#RRGGBB`、`rgb(r,g,b)`）。颜色名不在这里猜。"""
    if not isinstance(instruction, str):
        return frozenset()
    found = {_hex6(m) for m in _HEX.findall(instruction)}
    for m in _RGB.finditer(instruction):
        if all(int(v) <= 255 for v in m.groups()):
            found.add("#" + "".join(f"{int(v):02x}" for v in m.groups()))
    return frozenset(found)


def _declaration(svg: object) -> list[str]:
    """根标签 `data-keep` 里认得的颜色，按书写顺序、去重。"""
    root = _ROOT.search(svg) if isinstance(svg, str) else None
    attr = _KEEP.search(root[0]) if root else None
    listed = {}
    for entry in (attr[1] or attr[2] or "").split(";") if attr else ():
        colour, _, reason = entry.strip().partition(":")
        if _HEX.fullmatch(colour.strip()) and reason.strip().lower() in REASONS:
            listed[_hex6(colour.strip())] = None
    return list(listed)


def declared(svg: object) -> frozenset[str]:
    return frozenset(_declaration(svg)[:MAX_KEEP])


def notes(svg: object) -> list[str]:
    """给看图复核 / 宿主的提示：声明超限、后面的没采用时说一声。"""
    n = len(_declaration(svg))
    if n <= MAX_KEEP:
        return []
    return [
        f"`data-keep` 列了 {n} 种颜色，只采用了前 {MAX_KEEP} 种。"
        "只列用户点名的和本身有含义的颜色，要紧的写在前面。"
    ]


def colours(objects: list[dict]) -> frozenset[str]:
    """对象里用到的全部字面色（含渐变色标）。"""
    found = set()
    for o in objects:
        for key in ("color", "fill"):
            if isinstance(o.get(key), str):
                found.add(o[key].lower())
        for key in ("fillGradient", "strokeGradient"):
            found |= {s["color"].lower() for s in (o.get(key) or {}).get("stops", ())}
    return frozenset(found)


@lru_cache(maxsize=2048)
def swatch(color: str, saturation: int = LEVELS[0][0], max_spread: int = LEVELS[0][1]) -> str:
    """在原色相上找不超过给定饱和度与通道差、亮度最接近原值的 8 位颜色。已满足的色值逐字保留。

    固定三通道中的最大差 d，保持原来中间通道的位置比例。将三个通道等量平移时，
    相对亮度单调增加。先找能覆盖目标亮度的最大 d，然后在两档灰度间取更接近的一个。
    """
    raw = palettecolor.hex_to_rgb01(color)
    if raw is None:
        return color
    rgb = tuple(round(255 * v) for v in raw)
    bottom, peak = min(rgb), max(rgb)
    span = peak - bottom
    if span <= max_spread and span * 100 <= peak * saturation:
        return color
    y = _lightness(*rgb)

    def offsets(d: int) -> tuple[int, ...]:
        return tuple(((v - bottom) * d + span // 2) // span for v in rgb)

    def floor_of(d: int) -> int:
        # S = d / (min + d)。向上取整以免量化后再次越界。
        return (d * (100 - saturation) + saturation - 1) // saturation

    lo, hi = 0, min(span, max_spread)
    while lo < hi:
        mid = (lo + hi + 1) // 2
        r, g, b = offsets(mid)
        floor, ceiling = floor_of(mid), 255 - mid
        if (
            _lightness(floor + r, floor + g, floor + b)
            <= y
            <= _lightness(ceiling + r, ceiling + g, ceiling + b)
        ):
            lo = mid
        else:
            hi = mid - 1
    r, g, b = offsets(lo)
    low, high = floor_of(lo), 255 - lo

    def distance(v: int) -> float:
        return _lightness(r + v, g + v, b + v) - y

    while high - low > 1:
        v = (high + low) // 2
        if distance(v) < 0:
            low = v
        else:
            high = v
    level = min((low, high), key=lambda v: abs(distance(v)))
    return f"#{r + level:02x}{g + level:02x}{b + level:02x}"


@lru_cache(maxsize=4096)
def _ucs(color: str) -> tuple[float, ...]:
    return tuple(palettecolor.to_ucs(palettecolor.hex_to_rgb01(color)))


def _apart(a: str, b: str) -> float:
    return sum((x - y) ** 2 for x, y in zip(_ucs(a), _ucs(b))) ** 0.5


def palette(used: frozenset[str], kept: frozenset[str] = frozenset()) -> dict[str, str]:
    """一张图的全部颜色 → 落地用的颜色。`kept` 里的原样。同一组输入结果相同。"""
    top = len(LEVELS)
    ordered = sorted(c for c in used if palettecolor.hex_to_rgb01(c) is not None)
    level = {c: top if c in kept else 0 for c in ordered}

    def toned(c: str) -> str:
        return c if level[c] >= top else swatch(c, *LEVELS[level[c]])

    pairs = [(a, b, d) for a, b in combinations(ordered, 2) if (d := _apart(a, b)) >= DISTINCT]
    while True:
        now = {c: toned(c) for c in ordered}
        loosen = set()
        for a, b, was in pairs:
            if _apart(now[a], now[b]) < min(was * KEEP_RATIO, ENOUGH):
                movable = [c for c in (a, b) if now[c] != c]
                if movable:
                    loosen.add(max(movable, key=lambda c: _apart(c, now[c])))
        if not loosen:
            return now
        for c in loosen:
            level[c] += 1


def tone(objects: list[dict], kept: frozenset[str] = frozenset()) -> list[dict]:
    """整张新图的对象换上收过的颜色。没变的对象原样返回。"""
    to = palette(colours(objects), kept)

    def new(value: str) -> str:
        low = value.lower()
        got = to.get(low, low)
        return value if got == low else got

    out = []
    for item in objects:
        changes = {}
        for key in ("color", "fill"):
            if isinstance(item.get(key), str) and new(item[key]) != item[key]:
                changes[key] = new(item[key])
        for key in ("fillGradient", "strokeGradient"):
            gradient = item.get(key)
            if not gradient:
                continue
            stops = [
                s if new(s["color"]) == s["color"] else {**s, "color": new(s["color"])}
                for s in gradient["stops"]
            ]
            if stops != gradient["stops"]:
                changes[key] = {**gradient, "stops": stops}
        out.append({**item, **changes} if changes else item)
    return out
