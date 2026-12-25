"""Windows 上每个文件的「更改时间」（ChangeTime）：内容或属性一动就变，把修改时间拨回去也盖不住。

Python 的 `st_ctime` 在 Windows 上是创建时间，认不出这种改动。这里按目录一次取一整批，不逐个打开文件。
别的平台、网盘等取不到的一律回空表，调用方退回 `st_ctime`。纯标准库。
"""

from __future__ import annotations

import ctypes
import os
import struct
import sys

#: FILE_ID_BOTH_DIR_INFO：NextEntryOffset 在 0，ChangeTime 在 32，FileNameLength 在 60，FileName 在 104
_CHANGE, _NAME_LEN, _NAME = 32, 60, 104
_INFO_CLASS = 10
_BUFFER = 64 * 1024


def _load():
    if sys.platform != "win32":
        return None
    from ctypes import wintypes  # noqa: PLC0415

    k = ctypes.WinDLL("kernel32", use_last_error=True)
    k.CreateFileW.argtypes = (
        wintypes.LPCWSTR,
        wintypes.DWORD,
        wintypes.DWORD,
        wintypes.LPVOID,
        wintypes.DWORD,
        wintypes.DWORD,
        wintypes.HANDLE,
    )
    k.CreateFileW.restype = wintypes.HANDLE
    k.GetFileInformationByHandleEx.argtypes = (
        wintypes.HANDLE,
        ctypes.c_int,
        wintypes.LPVOID,
        wintypes.DWORD,
    )
    k.GetFileInformationByHandleEx.restype = wintypes.BOOL
    k.CloseHandle.argtypes = (wintypes.HANDLE,)
    return k


_K = _load()


def parse(raw: bytes) -> dict[str, int]:
    """一批目录项 → `{文件名: 更改时间}`。"""
    out: dict[str, int] = {}
    at = 0
    while True:
        (step,) = struct.unpack_from("<I", raw, at)
        (changed,) = struct.unpack_from("<q", raw, at + _CHANGE)
        (size,) = struct.unpack_from("<I", raw, at + _NAME_LEN)
        name = raw[at + _NAME : at + _NAME + size].decode("utf-16-le", "surrogatepass")
        if changed:  # FAT 之类没有这一项
            out[name] = changed
        if not step:
            return out
        at += step


def of_directory(path: str | os.PathLike) -> dict[str, int]:
    if _K is None:
        return {}
    # FILE_LIST_DIRECTORY；读 / 写 / 删都共享；OPEN_EXISTING；FILE_FLAG_BACKUP_SEMANTICS（目录要它）
    handle = _K.CreateFileW(os.fspath(path), 1, 7, None, 3, 0x02000000, None)
    if handle in (None, ctypes.c_void_p(-1).value):
        return {}
    out: dict[str, int] = {}
    buf = ctypes.create_string_buffer(_BUFFER)
    try:
        while _K.GetFileInformationByHandleEx(handle, _INFO_CLASS, buf, _BUFFER):
            out.update(parse(buf.raw))
    finally:
        _K.CloseHandle(handle)
    return out
