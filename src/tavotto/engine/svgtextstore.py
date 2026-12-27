"""画面存档旁存的「可编辑文字」SVG（ADR 0144 修订 2026-12-27）。

存档（`svgstore`）只收轮廓版；重开软件或常驻进程被挤掉后没有活 Figure，文字版就从这里取。它是
`figure_snapshots` 的**兄弟目录**，不进存档记录与项目包。文件名 `<轮廓版 sha256 前 32 位>.<文字版前 16 位>.svg`：
前一段认「同一次绘制的那幅画」，后一段核内容。截短是为了 Windows 的 260 字符路径上限：全路径不长于存档
自己的 `figure_snapshots/blobs/<sha256>.svg`，存档写得下的项目文件夹，旁存件就写得下。轮廓版从存档回收时一并删除。存的是 worker 原样写出的
字节，取用方照成品的同一道闸处理。读写都是尽力而为：拿不到就交轮廓版。

上限：每份 `MAX_BYTES`，全目录 `MAX_TOTAL_BYTES`（与存档自己的单份 / 总量同值），每份轮廓版至多一份。
"""

from __future__ import annotations

import hashlib
import re
import stat
from collections.abc import Callable
from pathlib import Path

from . import atomicio

DIRNAME = "figure_snapshot_text"
MAX_BYTES = 64 * 1024 * 1024
MAX_TOTAL_BYTES = 512 * 1024 * 1024
_NAME = re.compile(r"([0-9a-f]{32})\.([0-9a-f]{16})\.svg\Z")


def _outline_key(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()[:32]


def _text_key(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()[:16]


def _entries(store: Path) -> list[tuple[Path, str, str]]:
    """`store` 是这个项目的 `figure_snapshots` 目录。"""
    directory = Path(store).parent / DIRNAME
    if directory.is_symlink() or not directory.is_dir():
        return []
    return [(p, m[1], m[2]) for p in directory.iterdir() if (m := _NAME.fullmatch(p.name))]


def prune(store: Path) -> None:
    """清掉轮廓版已不在存档里的旁存件。"""
    entries = _entries(store)
    if not entries:
        return
    blobs = Path(store) / "blobs"
    kept = {p.name[:32] for p in blobs.glob("*.svg")} if blobs.is_dir() else set()
    for path, outline, _text in entries:
        if outline not in kept:
            path.unlink(missing_ok=True)


def put(store: Path, outline: bytes, text: bytes) -> None:
    """轮廓版已经入档之后调用，外面要持有存档的锁（`svgstore.keep_text`）。

    同一份轮廓版只留最新的一份文字版；先发布新件再删旧件，写不下时旧件仍可用。"""
    if not 0 < len(text) <= MAX_BYTES:
        return
    directory = Path(store).parent / DIRNAME
    if directory.is_symlink():
        raise ValueError("unsafe Figure text directory")
    directory.mkdir(exist_ok=True)
    prune(store)
    key = _outline_key(outline)
    target = directory / f"{key}.{_text_key(text)}.svg"
    entries = _entries(store)
    others = sum(path.lstat().st_size for path, owner, _text in entries if owner != key)
    if others + len(text) > MAX_TOTAL_BYTES:
        return
    atomicio.write_bytes(target, text, mode=0o600)
    for path, owner, _text in entries:
        if owner == key and path != target:
            path.unlink(missing_ok=True)


def get(store: Callable[[], Path], outline: bytes) -> bytes | None:
    """`store` 现取：没开项目、目录不可信、读不到、内容对不上名字，都只是没有这一份。"""
    try:
        key = _outline_key(outline)
        for path, owner, digest in _entries(store()):
            info = path.lstat()
            if owner == key and stat.S_ISREG(info.st_mode) and info.st_size <= MAX_BYTES:
                data = path.read_bytes()
                if _text_key(data) == digest:
                    return data
    except Exception:  # noqa: BLE001 — 有就用，没有就照原路走
        return None
    return None
