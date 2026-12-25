#!/usr/bin/env python3
"""从 assets/icon/icon.svg 生成 .icns（macOS）与 .ico（Windows）。

产物是二进制且要进版本库——CI 的打包机上没有 SVG 渲染器，让它们现生成会把
构建环境搞复杂。改了 icon.svg 之后在 macOS 上跑一次本脚本并提交产物即可：

    python scripts/build_icons.py              # 正式版 + 测试版
    python scripts/build_icons.py --beta-only  # 只出测试版（ADR 0234）

依赖：rsvg-convert（brew install librsvg）、iconutil（macOS 自带）、
magick（brew install imagemagick，只用来打 .ico）。
"""

from __future__ import annotations

import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

for _s in (sys.stdout, sys.stderr):
    if hasattr(_s, "reconfigure"):
        _s.reconfigure(encoding="utf-8", errors="replace")

ROOT = Path(__file__).resolve().parent.parent
SVG = ROOT / "assets" / "icon" / "icon.svg"

#: 测试版图标（ADR 0234）：同一枚标志缩小上移，底部一条「BETA」。从 icon.svg 现推，标志改了两版一起变。
#: 32 px 及以下字会糊，只留色条。字母用几何折线画，不依赖构建机上的字体。
BETA_BAND = "#1b1b18"
BETA_INK = "#f2f2ef"
BETA_BAND_H = 218
BETA_MARK_SCALE = 0.80
BETA_TEXT_MIN_PX = 48

# macOS iconset 要求的尺寸组合（@1x/@2x 成对）
ICNS_SIZES = [16, 32, 64, 128, 256, 512, 1024]
ICO_SIZES = [16, 24, 32, 48, 64, 128, 256]

# Tauri 壳直接引用的 PNG（tauri.conf.json / tauri.beta.conf.json 的 bundle.icon）——
# 和 .icns/.ico 出自同一份 SVG，忘了重出会让 dmg 窗口图标停在旧画面
TAURI_PNGS = [
    ("128x128.png", 128),
    ("icon.png", 512),
]

# 直接可用的方形 PNG（社交账号头像、GitHub org 头像这类「上传一张图」的场合
# 用不了 .icns/.ico）。与其余产物出自同一份 SVG，改了 icon.svg 一起重出。
AVATAR_PNGS = [(ROOT / "assets" / "icon" / f"icon-{s}.png", s) for s in (256, 512, 1024)]


def need(tool: str) -> str:
    p = shutil.which(tool)
    if p is None:
        print(f"找不到 {tool}", file=sys.stderr)
        raise SystemExit(1)
    return p


def beta_svg(svg: str, *, label: bool) -> str:
    """正式版 SVG → 测试版 SVG。认不出标志那一层就失败：静默产出一枚没有角标的图标等于两版长得一样。"""
    m = re.search(r'<g transform="translate\(([\d.]+) \1\) scale\(([\d.]+)\)">', svg)
    tail = "    </g>\n  </g>\n</svg>"
    if m is None or svg.count(tail) != 1:
        raise SystemExit("icon.svg 的结构变了：找不到标志那一层，测试版图标没法从它推出来")
    scale = float(m[2]) * BETA_MARK_SCALE
    center = (512 - float(m[1])) / float(m[2])  # 标志自己坐标系里的中心
    x, y = 512 - center * scale, (1024 - BETA_BAND_H) / 2 + 6 - center * scale
    svg = svg.replace(m[0], f'<g transform="translate({x:.3f} {y:.3f}) scale({scale:.5f})">')
    band = f'    <rect y="{1024 - BETA_BAND_H}" width="1024" height="{BETA_BAND_H}" fill="{BETA_BAND}"/>\n'
    if label:
        band += _beta_word(cx=512, cy=912, h=92, stroke=20)
    return svg.replace(tail, f"    </g>\n{band}  </g>\n</svg>")


def _beta_word(*, cx: float, cy: float, h: float, stroke: float) -> str:
    w, gap = h * 0.68, h * 0.46
    r1, r2 = h * 0.27, h * 0.23
    glyphs = {
        "B": f"M0 0V{h}H{w * 0.62:.1f}A{r1:.1f} {r1:.1f} 0 0 0 {w * 0.62:.1f} {h * 0.46:.1f}H0"
        f"M{w * 0.56:.1f} {h * 0.46:.1f}A{r2:.1f} {r2:.1f} 0 0 0 {w * 0.56:.1f} 0H0",
        "E": f"M{w * 0.9:.1f} 0H0V{h}H{w * 0.9:.1f}M0 {h * 0.48:.1f}H{w * 0.78:.1f}",
        "T": f"M0 0H{w:.1f}M{w / 2:.1f} 0V{h}",
        "A": f"M0 {h}L{w / 2:.1f} 0L{w:.1f} {h}M{w * 0.2:.1f} {h * 0.66:.1f}H{w * 0.8:.1f}",
    }
    x = cx - (4 * w + 3 * gap) / 2
    paths = ""
    for ch in "BETA":
        paths += f'<path transform="translate({x:.1f} {cy - h / 2:.1f})" d="{glyphs[ch]}"/>'
        x += w + gap
    return (
        f'    <g fill="none" stroke="{BETA_INK}" stroke-width="{stroke}" '
        f'stroke-linejoin="round" stroke-linecap="round">{paths}</g>\n'
    )


def render(rsvg: str, size: int, out: Path, *, beta: bool = False) -> None:
    svg = SVG.read_text(encoding="utf-8")
    if beta:
        svg = beta_svg(svg, label=size >= BETA_TEXT_MIN_PX)
    subprocess.run(
        [rsvg, "-w", str(size), "-h", str(size), "-o", str(out)],
        input=svg.encode("utf-8"),
        check=True,
    )


def build_app_icons(rsvg: str, *, beta: bool) -> None:
    """一版应用要的全部图标：.icns / .ico / Tauri 直接引用的 PNG。测试版放在各自目录的 `beta/` 下。"""
    sub = "beta" if beta else ""
    icon_dir = ROOT / "assets" / "icon" / sub
    icns, ico = icon_dir / "icon.icns", icon_dir / "icon.ico"
    icon_dir.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory() as td:
        tmp = Path(td)

        # ---- .icns ----
        if sys.platform == "darwin":
            iconset = tmp / "icon.iconset"
            iconset.mkdir()
            for s in ICNS_SIZES:
                render(rsvg, s, iconset / f"icon_{s}x{s}.png", beta=beta)
                if s * 2 <= 1024:  # @2x：iconutil 靠文件名识别
                    render(rsvg, s * 2, iconset / f"icon_{s}x{s}@2x.png", beta=beta)
            subprocess.run(
                [need("iconutil"), "-c", "icns", str(iconset), "-o", str(icns)], check=True
            )
            print(f"✓ {icns.relative_to(ROOT)}  {icns.stat().st_size:,} bytes")
        else:
            print("跳过 .icns（只能在 macOS 上用 iconutil 生成）")

        # ---- .ico ----
        pngs = []
        for s in ICO_SIZES:
            p = tmp / f"{s}.png"
            render(rsvg, s, p, beta=beta)
            pngs.append(str(p))
        subprocess.run([need("magick"), *pngs, str(ico)], check=True)
        print(f"✓ {ico.relative_to(ROOT)}  {ico.stat().st_size:,} bytes")

    # ---- Tauri PNGs ----
    tauri_dir = ROOT / "src-tauri" / "icons" / sub
    tauri_dir.mkdir(parents=True, exist_ok=True)
    for name, size in TAURI_PNGS:
        out = tauri_dir / name
        render(rsvg, size, out, beta=beta)
        print(f"✓ {out.relative_to(ROOT)}  {out.stat().st_size:,} bytes")


def main(argv: list[str] | None = None) -> int:
    args = sys.argv[1:] if argv is None else argv
    avatars_only = "--avatars-only" in args
    if not SVG.is_file():
        print(f"缺少 {SVG}", file=sys.stderr)
        return 1
    rsvg = need("rsvg-convert")

    if "--beta-only" not in args:
        # ---- 头像 PNG（不依赖 magick/iconutil，任何平台都能出）----
        for out, size in AVATAR_PNGS:
            render(rsvg, size, out)
            print(f"✓ {out.relative_to(ROOT)}  {out.stat().st_size:,} bytes")
        if avatars_only:
            return 0
        build_app_icons(rsvg, beta=False)
    build_app_icons(rsvg, beta=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
