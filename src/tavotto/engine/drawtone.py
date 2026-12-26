"""机理图的新画色。对同一个颜色始终给出相同结果，不按题材换色板。

只在 Pro 的整图与续画入口使用。在矢量形状、文字、分组和箭头已经辨认完毕后才处理
新增的色值。模型的 SVG 仍可按原文修改。普通导入、已有数据、样式引用和手动编辑不经过这里。
"""

from __future__ import annotations

from functools import lru_cache

from . import palettecolor

#: 插画默认值，非期刊标准。暗色控制 HSV 饱和度，明亮色另限 8 位 sRGB 最大通道差。
SATURATION_PERCENT = 48
MAX_SPREAD = 80
_LINEAR = tuple(palettecolor._srgb_to_linear(i / 255) for i in range(256))  # noqa: SLF001


def _lightness(r: int, g: int, b: int) -> float:
    # 与检查文字对比度时相同的相对亮度。
    return 0.2126 * _LINEAR[r] + 0.7152 * _LINEAR[g] + 0.0722 * _LINEAR[b]


def _base(spread: int) -> int:
    # S = (max - min) / max = spread / (min + spread)。向上取整以免量化后再次越界。
    return (spread * (100 - SATURATION_PERCENT) + SATURATION_PERCENT - 1) // SATURATION_PERCENT


@lru_cache(maxsize=512)
def swatch(color: str) -> str:
    """在原色相上找满足低饱和度且亮度最接近原值的 8 位颜色。已满足的色值逐字保留。

    固定三通道中的最大差 d，保持原来中间通道的位置比例。将三个通道等量平移时，
    相对亮度单调增加。先找能覆盖目标亮度的最大 d，然后在两档灰度间取更接近的一个。
    不直接压暗最高通道，避免把浅色分区、纸白高光和暗色文字揉成同一种灰。
    """
    raw = palettecolor.hex_to_rgb01(color)
    if raw is None:
        return color
    rgb = tuple(round(255 * v) for v in raw)
    bottom, peak = min(rgb), max(rgb)
    span = peak - bottom
    if span <= MAX_SPREAD and span * 100 <= peak * SATURATION_PERCENT:
        return color
    y = _lightness(*rgb)

    def offsets(d: int) -> tuple[int, ...]:
        return tuple(((v - bottom) * d + span // 2) // span for v in rgb)

    lo, hi = 0, min(span, MAX_SPREAD)
    while lo < hi:
        mid = (lo + hi + 1) // 2
        r, g, b = offsets(mid)
        floor, ceiling = _base(mid), 255 - mid
        if (
            _lightness(floor + r, floor + g, floor + b)
            <= y
            <= _lightness(ceiling + r, ceiling + g, ceiling + b)
        ):
            lo = mid
        else:
            hi = mid - 1
    r, g, b = offsets(lo)
    low, high = _base(lo), 255 - lo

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


def ink(item: dict, prior: dict | None = None) -> dict:
    """只替换新增色值。共用的渐变不就地修改，单独挪动手柄、色标或文字不触碰其原色。"""
    was = prior or {}
    changes = {}
    for key in ("color", "fill"):
        original = item.get(key)
        if not isinstance(original, str) or original == was.get(key):
            continue
        toned = swatch(original)
        if toned != original:
            changes[key] = toned
    for key in ("fillGradient", "strokeGradient"):
        gradient = item.get(key)
        if not gradient or gradient == was.get(key):
            continue
        old_stops = (was.get(key) or {}).get("stops", ())
        retained = {stop["color"] for stop in old_stops}
        stops = gradient["stops"]
        new = []
        for stop in stops:
            color = stop["color"]
            toned = color if color in retained else swatch(color)
            new.append(stop if toned == color else {**stop, "color": toned})
        if new != stops:
            changes[key] = {**gradient, "stops": new}
    return {**item, **changes} if changes else item
