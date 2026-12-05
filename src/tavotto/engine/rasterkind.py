"""位图「看起来」是哪一类图：线条图 / 照片 / 组合图（ADR 0227 第 2 期）。

**这个结论只是「看起来」，不是判据。** 它是一条后端事实（素材条目的 `raster_kind`），
本期没有任何求值器读它：预检、导出、界面都不依赖它。拿不准就返回 `unknown`，宁可
漏判也不硬猜——误把照片说成线条图会让用户看到不该有的提示。

**纯标准库**（Flask 父进程 import）：像素统计在 `rendercore/rasterstats.py`（Pillow 只在
那里），经 `pdfbackend.raster_kind_stats` 取四个千分数整数统计量 `other / ink / flat / smooth`
（含义见 rasterstats）。本模块只有阈值、判定、进程内 LRU 缓存（按 (绝对路径, mtime_ns,
size)，文件变了自然失效）和「拿不到统计就是 unknown」的兜底。永不抛异常。

素材扫描走 `lookup`：**不在请求线程里读像素**。缓存里有才带 `raster_kind`；没有就**不带这个
键**（缺席 = 还没算；`unknown` = 算过了、判不出），同时交给唯一一个 daemon 后台线程（有界
队列、按缓存键去重、队满丢弃、退出不 join）。
"""

from __future__ import annotations

import os
import queue
import threading
from collections import OrderedDict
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


#: 缓存要装得下一个项目的全部位图（每条只是四个整数），否则超过上限的项目每次扫描都会把旧结论挤掉重算
CACHE_MAX = 4096
QUEUE_MAX = 2048

_LOCK = threading.Lock()
#: 手写 LRU：键 (绝对路径, mtime_ns, size) → 统计量（None = 算过了、读不了）。键在 = 算过了。
_CACHE: OrderedDict[tuple, dict | None] = OrderedDict()
_PENDING: set[tuple] = set()  # 已排队、还没算完的键（同一个文件只排一次）
_QUEUE: queue.Queue = queue.Queue(maxsize=QUEUE_MAX)
_WORKER: threading.Thread | None = None


def _key(path) -> tuple:
    p = os.path.abspath(os.fspath(Path(path)))
    st = os.stat(p)
    return (p, st.st_mtime_ns, st.st_size)


def _store(key: tuple, feat: dict | None) -> None:
    with _LOCK:
        _CACHE[key] = feat
        _CACHE.move_to_end(key)
        while len(_CACHE) > CACHE_MAX:
            _CACHE.popitem(last=False)


def _result(feat: dict | None) -> dict:
    return {"status": _decide(feat), "basis": "auto", "version": VERSION}


def _work() -> None:
    while True:
        key = _QUEUE.get()
        try:
            _store(key, _extract(key[0]))
        except Exception:  # noqa: BLE001 — 后台线程不许死
            _store(key, None)
        finally:
            with _LOCK:
                _PENDING.discard(key)
            _QUEUE.task_done()


def _ensure_worker() -> None:
    global _WORKER
    with _LOCK:
        if _WORKER is not None and _WORKER.is_alive():
            return
        _WORKER = threading.Thread(target=_work, name="rasterkind", daemon=True)
        _WORKER.start()


def classify(path) -> dict:
    """**同步**算一次（缓存命中就不解码）。返回 `{status, basis: "auto", version}`；永不抛异常。

    `status` ∈ line_art / photo / combination / unknown。**只是「看起来」**：拿不准、
    打不开、损坏、像素太多都是 `unknown`，调用方不得把它当判据。素材扫描不用它（会阻塞请求
    线程），用 `lookup`。
    """
    try:
        key = _key(path)
        with _LOCK:
            hit = key in _CACHE
            if hit:
                _CACHE.move_to_end(key)
                feat = _CACHE[key]
        if not hit:
            feat = _extract(key[0])
            _store(key, feat)
        return _result(feat)
    except Exception:  # noqa: BLE001
        return _unknown()


def lookup(path) -> dict | None:
    """素材扫描用：**从不在调用线程里读像素**。

    缓存里有（算过了）→ 返回同 `classify` 形状的结论（`unknown` = 算过了、判不出）；
    没有 → 返回 `None`（= 还没算，调用方**不带** `raster_kind` 这个键）并把文件交给后台
    线程算，下次扫描就有了。队列满了丢弃，下次扫描再交；永不抛异常、永不阻塞。
    """
    try:
        key = _key(path)
        with _LOCK:
            if key in _CACHE:
                _CACHE.move_to_end(key)
                return _result(_CACHE[key])
            if key in _PENDING:
                return None
            try:
                _QUEUE.put_nowait(key)
            except queue.Full:
                return None
            _PENDING.add(key)
        _ensure_worker()
        return None
    except Exception:  # noqa: BLE001
        return None


def wait_idle(timeout: float = 10.0) -> bool:
    """测试钩子：等后台把已排队的都算完。超时回 False。"""
    done = threading.Event()

    def _join() -> None:
        _QUEUE.join()
        done.set()

    threading.Thread(target=_join, daemon=True).start()
    return done.wait(timeout)


def clear_for_tests() -> None:
    with _LOCK:
        _CACHE.clear()
