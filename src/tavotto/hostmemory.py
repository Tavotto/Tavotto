"""本机物理内存总量，以及由它算出的像素预算（2026-12-21 维护者：不能规定一亿像素这种上限）。

位图解码类的预算（`rendercore.raster.SOURCE_MAX_PIXELS` / `DOCUMENT_MAX_PIXELS`、`engine.referenceimage.MAX_PIXELS`、
child 的地址空间上限）原先是写死的像素数：压缩得很小的高分辨率图解开是几百 MB，导出进程会被挤死而不是报错
（Codex #463 两轮 P2），所以**这层保护不能丢**——但它真正的约束是「这台电脑装得下多少」，不是一个与机器无关的数。
这里按**总量**（不是此刻可用量）算：同一台电脑、同一张图，导不导得出不随开了几个别的程序而变。

纯标准库、不起子进程（读不到回 None，调用方回落到 `FALLBACK_TOTAL_BYTES`）。
`engine/figcapture.py` 里有一份就地写的同名读取（它在 worker / bridge / 浏览器里当顶层模块平铺 import，不能依赖本包）：
两份逻辑相同，改一份要同步另一份。
"""

from __future__ import annotations

import os
import sys

#: 读不到物理内存总量时按这个算（与 `figcapture._FALLBACK_TOTAL_MEMORY` 同值）。
FALLBACK_TOTAL_BYTES = 8 * 1024**3


def total_memory_bytes() -> int | None:
    """物理内存总量（字节）；读不到回 None。"""
    try:
        if sys.platform == "win32":
            import ctypes

            class _Status(ctypes.Structure):
                _fields_ = [
                    ("dwLength", ctypes.c_ulong),
                    ("dwMemoryLoad", ctypes.c_ulong),
                    ("ullTotalPhys", ctypes.c_ulonglong),
                    ("ullAvailPhys", ctypes.c_ulonglong),
                    ("ullTotalPageFile", ctypes.c_ulonglong),
                    ("ullAvailPageFile", ctypes.c_ulonglong),
                    ("ullTotalVirtual", ctypes.c_ulonglong),
                    ("ullAvailVirtual", ctypes.c_ulonglong),
                    ("ullAvailExtendedVirtual", ctypes.c_ulonglong),
                ]

            status = _Status()
            status.dwLength = ctypes.sizeof(_Status)
            if not ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(status)):  # type: ignore[attr-defined]
                return None
            got = int(status.ullTotalPhys)
        else:
            got = int(os.sysconf("SC_PHYS_PAGES")) * int(os.sysconf("SC_PAGE_SIZE"))
    except Exception:  # noqa: BLE001 - 读不到内存绝不能影响出图，调用方回落到默认值
        return None
    return got if got > 0 else None


def total_or_fallback() -> int:
    return total_memory_bytes() or FALLBACK_TOTAL_BYTES


def pixel_budget(share: float, bytes_per_pixel: int, *, floor: int = 0) -> int:
    """物理内存总量的 `share` ÷ 每像素字节 = 像素数；不低于 `floor`（从前的固定值：放宽，不收紧）。"""
    return max(int(floor), int(total_or_fallback() * share) // int(bytes_per_pixel))
