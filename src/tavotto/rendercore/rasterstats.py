"""位图图类识别的**像素统计**（ADR 0227 第 2 期，native 适配层）。

Pillow 只在这里（函数内延后 import）。只产出四个千分数整数统计量，不下结论——
阈值与判定在纯标准库的 `engine/rasterkind.py`，经 `pdfbackend.raster_kind_stats` 取。

* `other`：每通道量化到 5 bit 后，前 `TOP_N` 种颜色**没覆盖**的像素占比。
* `ink`：除最常见那种颜色外的像素占比（全白 / 纯色图没有内容）。
* `flat`：近白（三通道都 ≥ 240）或近黑（三通道都 ≤ 15）像素占比。
* `smooth`：与右邻、下邻各通道差都在 1..12、且不是近白 / 近黑的像素占比（平滑渐变）。

先看头里的像素总数（超过 `MAX_PIXELS` 不解码）；JPEG 用 `draft()` 缩着解；带透明的合到
白底上；缩到长边 ≤ `THUMB_EDGE`（固定 BOX 重采样）。读不了 / 太大 / 太小一律 `None`。
"""

from __future__ import annotations

import logging
import warnings

LOG = logging.getLogger(__name__)

MAX_PIXELS = 150_000_000
THUMB_EDGE = 512
MIN_PIXELS = 1024  # 缩略后不到这么多像素：信息太少，不判
TOP_N = 16
SMOOTH_MAX_STEP = 12
NEAR_WHITE = 240
NEAR_BLACK = 15


def _to_rgb(im):
    """任意模式 → 8 bit RGB；带透明的合到白底上。"""
    from PIL import Image

    if im.mode in ("I;16", "I;16L", "I;16B", "I"):
        im = im.point(lambda v: v / 256).convert("L")
    if im.mode in ("RGBA", "LA", "PA") or (im.mode == "P" and "transparency" in im.info):
        rgba = im.convert("RGBA")
        bg = Image.new("RGBA", rgba.size, (255, 255, 255, 255))
        return Image.alpha_composite(bg, rgba).convert("RGB")
    return im.convert("RGB")


def _per_mille(count: int, total: int) -> int:
    return count * 1000 // total if total else 0


def raster_kind_stats(path) -> dict | None:
    """读像素并算四个千分数统计量；读不了返回 None。不抛异常。"""
    try:
        from PIL import Image, ImageChops

        with warnings.catch_warnings():
            warnings.simplefilter("ignore")  # 炸弹告警：我们自己先看像素总数
            with Image.open(path) as im:
                w, h = im.size
                if w <= 0 or h <= 0 or w * h > MAX_PIXELS:
                    return None
                if im.format == "JPEG":
                    im.draft("RGB", (THUMB_EDGE, THUMB_EDGE))
                rgb = _to_rgb(im)
        w, h = rgb.size
        long_edge = max(w, h)
        if long_edge > THUMB_EDGE:
            scale = THUMB_EDGE / long_edge
            rgb = rgb.resize(
                (max(1, round(w * scale)), max(1, round(h * scale))), Image.Resampling.BOX
            )
        w, h = rgb.size
        total = w * h
        if total < MIN_PIXELS:
            return None

        # a. 前 N 种颜色（每通道 5 bit）没覆盖的占比
        quant = rgb.point(lambda v: v & 0xF8)
        colors = quant.getcolors(maxcolors=total) or []
        counts = sorted((c for c, _ in colors), reverse=True)
        other = _per_mille(total - sum(counts[:TOP_N]), total)
        ink = _per_mille(total - (counts[0] if counts else total), total)

        # b. 近白 / 近黑占比
        r, g, b = rgb.split()
        lo = ImageChops.darker(ImageChops.darker(r, g), b)  # 最小通道
        hi = ImageChops.lighter(ImageChops.lighter(r, g), b)  # 最大通道
        white = lo.point(lambda v: 255 if v >= NEAR_WHITE else 0)
        black = hi.point(lambda v: 255 if v <= NEAR_BLACK else 0)
        flat_mask = ImageChops.lighter(white, black)
        flat = _per_mille(flat_mask.histogram()[255], total)

        # c. 平滑渐变：与右邻、下邻各通道差都在 1..12，且不在近白 / 近黑里
        smooth = 0
        if w >= 2 and h >= 2:
            step = None
            for ch in (r, g, b):
                a = ch.crop((0, 0, w - 1, h - 1))
                dx = ImageChops.difference(a, ch.crop((1, 0, w, h - 1)))
                dy = ImageChops.difference(a, ch.crop((0, 1, w - 1, h)))
                d = ImageChops.lighter(dx, dy)
                step = d if step is None else ImageChops.lighter(step, d)
            ok = step.point(lambda v: 255 if 1 <= v <= SMOOTH_MAX_STEP else 0)
            not_flat = flat_mask.crop((0, 0, w - 1, h - 1)).point(lambda v: 255 - v)
            smooth = _per_mille(ImageChops.darker(ok, not_flat).histogram()[255], total)
        return {"other": other, "ink": ink, "flat": flat, "smooth": smooth, "pixels": total}
    except Exception:  # noqa: BLE001 — 打不开 / 损坏 / 内存：一律当判不出
        LOG.info("位图图类统计读取失败: %s", path, exc_info=True)
        return None
