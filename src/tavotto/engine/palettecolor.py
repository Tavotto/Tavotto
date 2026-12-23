"""推荐配色的「看不看得出来」与排序（ADR 0210 §五）：`web/src/lib/palette/cvd.ts` + `rank.ts` 的 Python 同源。

**严格同源对**（改一侧必须改另一侧）：色差与色觉模拟两侧对拍同一份 `tests/golden/palette_cvd_vectors.json`
（基准是 colorspacious）；排序与首选方案两侧对拍 `tests/golden/palette_plan_vectors.json`。色值不在这里：
只读 `engine/palettes`。纯标准库：Flask 父进程与 MCP server 都可以 import 它。
"""

from __future__ import annotations

import math
import re

from . import palettes

VISIONS = ("normal", "protanomaly", "deuteranomaly", "tritanomaly")

#: Machado, Oliveira & Fernandes 2009，严重度 1.0
_MACHADO_100 = {
    "protanomaly": (
        (0.152286, 1.052583, -0.204868),
        (0.114503, 0.786281, 0.099216),
        (-0.003882, -0.048116, 1.051998),
    ),
    "deuteranomaly": (
        (0.367322, 0.860646, -0.227968),
        (0.280085, 0.672501, 0.047413),
        (-0.01182, 0.04294, 0.968881),
    ),
    "tritanomaly": (
        (1.255528, -0.076749, -0.178779),
        (-0.078411, 0.930809, 0.147602),
        (0.004733, 0.691367, 0.3039),
    ),
}

DEFAULT_SCHEME = "crameri.batlowS"
#: 「分得开」的门槛（CAM02-UCS）
MIN_DELTA_E = 10
#: 细线、小点对白底的最低对比度
MIN_CONTRAST = 3
MONO_CHROMA_FLOOR = 5
MONO_MEAN_CHROMA = 12
MONO_HUE_ARC = 45
MONO_MIN_SLOTS = 2


def _mul(m, v):
    return tuple(m[r][0] * v[0] + m[r][1] * v[1] + m[r][2] * v[2] for r in range(3))


def _matmul(a, b):
    cols = [_mul(a, (b[0][j], b[1][j], b[2][j])) for j in range(3)]
    return tuple(tuple(cols[j][r] for j in range(3)) for r in range(3))


def _inv(m):
    (a, b, c), (d, e, f), (g, h, i) = m
    aa = e * i - f * h
    bb = -(d * i - f * g)
    cc = d * h - e * g
    det = a * aa + b * bb + c * cc
    return (
        (aa / det, -(b * i - c * h) / det, (b * f - c * e) / det),
        (bb / det, (a * i - c * g) / det, -(a * f - c * d) / det),
        (cc / det, -(a * h - b * g) / det, (a * e - b * d) / det),
    )


_XYZ100_TO_SRGB1 = ((3.2406, -1.5372, -0.4986), (-0.9689, 1.8758, 0.0415), (0.0557, -0.204, 1.057))
_SRGB1_TO_XYZ100 = _inv(_XYZ100_TO_SRGB1)
_M_CAT02 = ((0.7328, 0.4296, -0.1624), (-0.7036, 1.6975, 0.0061), (0.003, 0.0136, 0.9834))
_M_HPE = ((0.38971, 0.68898, -0.07868), (-0.22981, 1.1834, 0.04641), (0, 0, 1))
_M_HPE_CAT02_INV = _matmul(_M_HPE, _inv(_M_CAT02))

# —— 观察条件（colorspacious 的 CIECAM02Space.sRGB 默认）——
_XYZ_W = (95.047, 100, 108.883)
_Y_B = 20
_L_A = (64 / math.pi) * 0.2
_F = 1
_C_SURR = 0.69
_N_C = 1

_RGB_W = _mul(_M_CAT02, _XYZ_W)
_D = min(1, max(0, _F * (1 - (1 / 3.6) * math.exp((-_L_A - 42) / 92))))
_D_RGB = tuple((_D * _XYZ_W[1]) / w + 1 - _D for w in _RGB_W)
_K = 1 / (5 * _L_A + 1)
_F_L = 0.2 * _K**4 * (5 * _L_A) + 0.1 * (1 - _K**4) ** 2 * (5 * _L_A) ** (1 / 3)
_N = _Y_B / _XYZ_W[1]
_Z = 1.48 + math.sqrt(_N)
_N_BB = 0.725 * (1 / _N) ** 0.2
_N_CB = _N_BB


def _adapt(rgb_prime):
    out = []
    for v in rgb_prime:
        s = (v > 0) - (v < 0)
        t = ((_F_L * s * v) / 100) ** 0.42
        out.append(s * 400 * (t / (t + 27.13)) + 0.1)
    return tuple(out)


_AW = _adapt(_mul(_M_HPE_CAT02_INV, tuple(w * d for w, d in zip(_RGB_W, _D_RGB, strict=True))))
_A_W = (2 * _AW[0] + _AW[1] + _AW[2] / 20 - 0.305) * _N_BB

_HEX = re.compile(r"^#([0-9a-f]{2})([0-9a-f]{2})([0-9a-f]{2})$", re.IGNORECASE)


def _srgb_to_linear(c):
    return c / 12.92 if c < 0.04045 else ((c + 0.055) / 1.055) ** 2.4


def hex_to_rgb01(value: str):
    """`#RRGGBB` → [0, 1] 的 sRGB；认不出就是 None。"""
    m = _HEX.match(str(value).strip())
    if not m:
        return None
    return tuple(int(m.group(i), 16) / 255 for i in (1, 2, 3))


def to_ucs(rgb, vision: str = "normal"):
    """sRGB（0–1）→ CAM02-UCS 的 (J', a', b')，可选先做色觉模拟（线性空间上乘，再夹回）。"""
    lin = tuple(_srgb_to_linear(c) for c in rgb)
    if vision != "normal":
        lin = tuple(min(1, max(0, v)) for v in _mul(_MACHADO_100[vision], lin))
    xyz = tuple(v * 100 for v in _mul(_SRGB1_TO_XYZ100, lin))
    rgb_c = tuple(v * d for v, d in zip(_mul(_M_CAT02, xyz), _D_RGB, strict=True))
    ra = _adapt(_mul(_M_HPE_CAT02_INV, rgb_c))
    a = ra[0] - (12 / 11) * ra[1] + ra[2] / 11
    b = (ra[0] + ra[1] - 2 * ra[2]) / 9
    h_rad = math.atan2(b, a)
    big_a = (2 * ra[0] + ra[1] + ra[2] / 20 - 0.305) * _N_BB
    if big_a <= 0:
        return (0.0, 0.0, 0.0)
    j = 100 * (big_a / _A_W) ** (_C_SURR * _Z)
    e = (12500 / 13) * _N_C * _N_CB * (math.cos(h_rad + 2) + 3.8)
    t = (e * math.hypot(a, b)) / (ra[0] + ra[1] + (21 / 20) * ra[2])
    big_c = t**0.9 * (j / 100) ** 0.5 * (1.64 - 0.29**_N) ** 0.73
    big_m = big_c * _F_L**0.25
    jp = (1.7 * j) / (1 + 0.007 * j)
    mp = math.log(1 + 0.0228 * big_m) / 0.0228
    return (jp, mp * math.cos(h_rad), mp * math.sin(h_rad))


def delta_e(hex_a: str, hex_b: str, vision: str = "normal") -> float:
    """两个颜色在某种视觉下的 CAM02-UCS 色差；认不出的色值当作无穷远。"""
    a, b = hex_to_rgb01(hex_a), hex_to_rgb01(hex_b)
    if a is None or b is None:
        return math.inf
    p, q = to_ucs(a, vision), to_ucs(b, vision)
    return math.hypot(p[0] - q[0], p[1] - q[1], p[2] - q[2])


def closest_pair(colors):
    """四种视觉下最近的那一对 `{i, j, vision, deltaE}`；少于两个颜色时是 None。"""
    best = None
    pts = []
    for v in VISIONS:
        row = []
        for c in colors:
            rgb = hex_to_rgb01(c)
            row.append(to_ucs(rgb, v) if rgb is not None else None)
        pts.append(row)
    for vi, vision in enumerate(VISIONS):
        row = pts[vi]
        for i in range(len(row)):
            for j in range(i + 1, len(row)):
                p, q = row[i], row[j]
                if p is None or q is None:
                    continue
                d = math.hypot(p[0] - q[0], p[1] - q[1], p[2] - q[2])
                if best is None or d < best["deltaE"]:
                    best = {"i": i, "j": j, "vision": vision, "deltaE": d}
    return best


def contrast_ratio(hex_a: str, hex_b: str = "#FFFFFF") -> float:
    """WCAG 2 相对亮度对比度。"""

    def lum(h):
        rgb = hex_to_rgb01(h)
        if rgb is None:
            return 0.0
        r, g, b = (_srgb_to_linear(c) for c in rgb)
        return 0.2126 * r + 0.7152 * g + 0.0722 * b

    hi, lo = sorted((lum(hex_a), lum(hex_b)), reverse=True)
    return (hi + 0.05) / (lo + 0.05)


# ------------------------------------------------------------------ 排序（rank.ts）


def neutral_of(palette: dict, catalog_neutral: str | None = None) -> str:
    if palette.get("neutral"):
        return palette["neutral"]
    return catalog_neutral or palettes.catalog()["neutral"] or "#A6A6A6"


def color_for_slot(slot, palette: dict, catalog_neutral: str | None = None):
    """某个槽在某套方案下的颜色；数字槽超出方案的色数就是 None（不循环复用）。"""
    if slot == "neutral":
        return neutral_of(palette, catalog_neutral)
    colors = palette["colors"]
    return colors[slot] if 0 <= slot < len(colors) else None


def _hue_arc(hues):
    if len(hues) < 2:
        return 0
    h = sorted(hues)
    max_gap = 360 - h[-1] + h[0]
    for i in range(1, len(h)):
        max_gap = max(max_gap, h[i] - h[i - 1])
    return 360 - max_gap


def is_near_monochrome(colors) -> bool:
    """近乎单色：平均彩度很低，或有色相的颜色全挤在一小段色相里。"""
    if len(colors) < MONO_MIN_SLOTS:
        return False
    pts = []
    for c in colors:
        rgb = hex_to_rgb01(c)
        if rgb is None:
            return False
        _j, a, b = to_ucs(rgb)
        pts.append((math.hypot(a, b), ((math.atan2(b, a) * 180) / math.pi + 360) % 360))
    if sum(p[0] for p in pts) / len(pts) < MONO_MEAN_CHROMA:
        return True
    hues = [p[1] for p in pts if p[0] >= MONO_CHROMA_FLOOR]
    return len(hues) >= 2 and _hue_arc(hues) < MONO_HUE_ARC


def evaluate(palette: dict, slots) -> dict:
    colors = [color_for_slot(s, palette) for s in slots]
    too_few = any(c is None for c in colors)
    closest = None if too_few else closest_pair([c or "" for c in colors])
    fits = not too_few and (closest is None or closest["deltaE"] >= MIN_DELTA_E)
    low_contrast = sum(1 for c in colors if c is not None and contrast_ratio(c) < MIN_CONTRAST)
    numeric = [c for s, c in zip(slots, colors, strict=True) if s != "neutral" and c is not None]
    mono = not too_few and is_near_monochrome(numeric)
    return {
        "palette": palette,
        "colors": colors,
        "tooFew": too_few,
        "closest": closest,
        "fits": fits,
        "mono": mono,
        "lowContrast": low_contrast,
    }


def _score(r: dict) -> float:
    if r["tooFew"]:
        return -1
    return math.inf if r["closest"] is None else r["closest"]["deltaE"]


def rank_palettes(slots, catalog_palettes=None) -> list[dict]:
    """全目录排一遍（稳定排序：分数相同保持目录顺序）。"""
    if catalog_palettes is None:
        catalog_palettes = palettes.catalog()["palettes"]
    rows = [evaluate(p, slots) for p in catalog_palettes]
    return sorted(rows, key=lambda r: (not r["fits"], r["mono"], -_score(r)))


def initial_scheme(slots, catalog_palettes=None) -> str:
    """默认方案过得了硬约束就用它，过不了就用排第一的。"""
    if catalog_palettes is None:
        catalog_palettes = palettes.catalog()["palettes"]
    for p in catalog_palettes:
        if p["id"] == DEFAULT_SCHEME and evaluate(p, slots)["fits"]:
            return p["id"]
    ranked = rank_palettes(slots, catalog_palettes)
    return ranked[0]["palette"]["id"] if ranked else DEFAULT_SCHEME
