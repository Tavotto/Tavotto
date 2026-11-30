"""位图「看起来」是哪一类图：线条图 / 照片 / 组合图（ADR 0227 第 2 期）。

**这个结论只是「看起来」，不是判据。** 它是一条后端事实（素材条目的 `raster_kind`），
本期没有任何求值器读它：预检、导出、界面都不依赖它。拿不准就返回 `unknown`，宁可
漏判也不硬猜——误把照片说成线条图会让用户看到不该有的提示。

**纯标准库**（Flask 父进程 import）：像素统计在 `rendercore/rasterstats.py`（Pillow 只在
那里），经 `pdfbackend.raster_kind_stats` 取四个千分数整数统计量 `other / ink / flat / smooth`
（含义见 rasterstats）。本模块只有阈值、判定、进程内 LRU 缓存（按 (绝对路径, mtime_ns,
size)，文件变了自然失效）和「拿不到统计就是 unknown」的兜底。永不抛异常。
"""

from __future__ import annotations

import functools
import os
from pathlib import Path

VERSION = 1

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


def _extract(path: str) -> dict | None:
    """经后端边界取统计量；任何失败 → None。"""
    try:
        from .. import pdfbackend

        return pdfbackend.raster_kind_stats(path)
    except Exception:  # noqa: BLE001 — 后端装不上 / 统计失败：当判不出
        return None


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
