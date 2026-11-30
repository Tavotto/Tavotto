"""位图「看起来」是哪一类图：线条图 / 照片 / 组合图（ADR 0227 第 2 期）。

**这个结论只是「看起来」，不是判据。** 它是一条后端事实（素材条目的 `raster_kind`），
本期没有任何求值器读它：预检、导出、界面都不依赖它。拿不准就返回 `unknown`，宁可
漏判也不硬猜——误把照片说成线条图会让用户看到不该有的提示。

只用 Pillow 的整数统计，不用机器学习、不调外部服务。Pillow 只在函数里延后 import，
Flask 启动不加载。

流程：先看头里的像素总数（超过 `MAX_PIXELS` 直接 `unknown`，不解码；JPEG 用 `draft()`
缩着解）→ 转 RGB（带透明的合到白底上）→ 缩到长边 ≤ `THUMB_EDGE`（固定 BOX 重采样）→
三组整数统计：

* `other`：每通道量化到 5 bit 后，前 `TOP_N` 种颜色**没覆盖**的像素占比（千分比）。线条图、
  纯色块图表只有少数几种颜色，`other` 很小；照片颜色分散，`other` 很大。
* `ink`：除最常见的那一种颜色外的像素占比。全白 / 纯色图没有内容，不判。
* `flat`：近白（三通道都 ≥ 240）或近黑（三通道都 ≤ 15）像素占比。
* `smooth`：与右邻、下邻的各通道差都在 1..12 之间、且不是近白 / 近黑的像素占比——平滑渐变。
  纯色区差为 0、边缘差很大，都不算；JPEG 在白底上的边缘杂色落在近白里，也不算。

所有占比都是千分数（整数），阈值见 `THRESHOLDS`；缺席 / 异常一律 `unknown`，永不抛异常。
进程内按 (绝对路径, mtime_ns, size) 做 LRU 缓存，文件变了自然失效。
"""

from __future__ import annotations

import functools
import logging
import os
import warnings
from pathlib import Path

LOG = logging.getLogger(__name__)

VERSION = 1
MAX_PIXELS = 150_000_000  # 头里的像素总数超过它：不解码
THUMB_EDGE = 512
MIN_PIXELS = 1024  # 缩略后不到这么多像素：信息太少，不判
TOP_N = 16
SMOOTH_MAX_STEP = 12
NEAR_WHITE = 240
NEAR_BLACK = 15

# 全部是千分数（整数）。每条判据距真实样本都留了足够余量，见 tests/test_rasterkind.py。
THRESHOLDS = {
    # 线条图：前 16 色之外的像素 ≤ 10%，平滑渐变 ≤ 25%
    "line_other_max": 100,
    "line_smooth_max": 250,
    # 线条图至少要有 0.5% 的「笔迹」（不是最常见的那种颜色）；空白图不判
    "line_ink_min": 5,
    # 照片：前 16 色之外 ≥ 60%，平滑渐变 ≥ 30%，近白 / 近黑 ≤ 15%
    "photo_other_min": 600,
    "photo_smooth_min": 300,
    "photo_flat_max": 150,
    # 组合图：有大块平滑渐变（≥ 12%）又有大块近白 / 近黑（≥ 25%），且颜色并不集中
    "combo_smooth_min": 120,
    "combo_flat_min": 250,
    "combo_other_min": 100,
}


def _unknown() -> dict:
    return {"status": "unknown", "basis": "auto", "version": VERSION}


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


def _extract(path: str) -> dict | None:
    """读像素并算统计量；读不了返回 None。不抛异常。"""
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
        LOG.info("位图图类识别读取失败: %s", path, exc_info=True)
        return None


def _decide(feat: dict | None, t: dict | None = None) -> str:
    if feat is None:
        return "unknown"
    t = t or THRESHOLDS
    other, flat, smooth = feat["other"], feat["flat"], feat["smooth"]
    if (
        other <= t["line_other_max"]
        and smooth <= t["line_smooth_max"]
        and feat["ink"] >= t["line_ink_min"]
    ):
        return "line_art"
    if (
        other >= t["photo_other_min"]
        and smooth >= t["photo_smooth_min"]
        and flat <= t["photo_flat_max"]
    ):
        return "photo"
    if (
        smooth >= t["combo_smooth_min"]
        and flat >= t["combo_flat_min"]
        and other >= t["combo_other_min"]
    ):
        return "combination"
    return "unknown"


@functools.lru_cache(maxsize=512)
def _features_cached(path: str, mtime_ns: int, size: int) -> dict | None:
    return _extract(path)


def classify(path) -> dict:
    """位图素材看起来是哪一类。返回 `{status, basis: "auto", version}`；永不抛异常。

    `status` ∈ line_art / photo / combination / unknown。**只是「看起来」**：拿不准、
    打不开、损坏、像素太多都是 `unknown`，调用方不得把它当判据。
    """
    try:
        p = os.path.abspath(os.fspath(Path(path)))
        st = os.stat(p)
        feat = _features_cached(p, st.st_mtime_ns, st.st_size)
        return {"status": _decide(feat), "basis": "auto", "version": VERSION}
    except Exception:  # noqa: BLE001
        return _unknown()
