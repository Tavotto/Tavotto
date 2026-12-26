"""Windows 上每个文件的「更改时间」（ChangeTime）：内容或属性一动就变，把修改时间拨回去也盖不住。

Python 的 `st_ctime` 在 Windows 上是创建时间，认不出这种改动。扫整个项目时按目录一次取一整批；只看一个文件时单独问它。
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


def to_unix_ns(ticks: int) -> int:
    """Windows 从 1601 年起按 100 纳秒计；换成与 `st_mtime_ns` 同一个钟。0 = 没有这一项（FAT 之类）。"""
    return max((ticks - 116444736000000000) * 100, 0) if ticks else 0


def parse(raw: bytes) -> dict[str, int]:
    """一批目录项 → `{文件名: 更改时间（Unix 纳秒）}`。"""
    out: dict[str, int] = {}
    at = 0
    while True:
        (step,) = struct.unpack_from("<I", raw, at)
        (changed,) = struct.unpack_from("<q", raw, at + _CHANGE)
        (size,) = struct.unpack_from("<I", raw, at + _NAME_LEN)
        name = raw[at + _NAME : at + _NAME + size].decode("utf-16-le", "surrogatepass")
        if changed := to_unix_ns(changed):
            out[name] = changed
        if not step:
            return out
        at += step


def _open(path: str | os.PathLike, access: int):
    # 读 / 写 / 删都共享；OPEN_EXISTING；FILE_FLAG_BACKUP_SEMANTICS（目录要它）
    handle = _K.CreateFileW(os.fspath(path), access, 7, None, 3, 0x02000000, None)
    return None if handle in (None, ctypes.c_void_p(-1).value) else handle


def open_shared(path: str | os.PathLike):
    """只读打开，期间别的程序照样能改写、替换、删除它；取不到（别的平台、被独占、不存在）回 None。

    系统自带的复制（`CopyFile2`，Python 3.12 起 `shutil.copy2` 用它）与普通 `open` 都做不到：复制期间用户存不了这个文件。"""
    if _K is None or (handle := _open(path, 0x80000000)) is None:  # GENERIC_READ
        return None
    import msvcrt  # noqa: PLC0415

    try:
        return os.fdopen(msvcrt.open_osfhandle(handle, os.O_RDONLY | os.O_BINARY), "rb")
    except OSError:
        _K.CloseHandle(handle)
        return None


def of_file(path: str | os.PathLike) -> int | None:
    if _K is None or (handle := _open(path, 0x80)) is None:  # FILE_READ_ATTRIBUTES
        return None
    buf = ctypes.create_string_buffer(40)  # FILE_BASIC_INFO：ChangeTime 在 24
    try:
        if not _K.GetFileInformationByHandleEx(handle, 0, buf, 40):
            return None
        return to_unix_ns(struct.unpack_from("<q", buf.raw, 24)[0]) or None
    finally:
        _K.CloseHandle(handle)


def of_directory(path: str | os.PathLike) -> dict[str, int]:
    if _K is None or (handle := _open(path, 1)) is None:  # FILE_LIST_DIRECTORY
        return {}
    out: dict[str, int] = {}
    buf = ctypes.create_string_buffer(_BUFFER)
    try:
        while _K.GetFileInformationByHandleEx(handle, _INFO_CLASS, buf, _BUFFER):
            out.update(parse(buf.raw))
    finally:
        _K.CloseHandle(handle)
    return out
