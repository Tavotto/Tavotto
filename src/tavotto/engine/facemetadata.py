"""Per-face metadata needed by font pickers, including during the first Matplotlib import.

Only the standard library belongs here. The bundled worker sees open FreeType faces during
discovery, before importing the plotting engine. All other paths use the same measurements
when they open a face for the manifest.
"""

from __future__ import annotations

import contextlib
import os
from bisect import bisect_left
from collections.abc import Iterable

# One-shot handoff from font discovery to the ordinary file-keyed manifest cache. Do not
# retain FreeType handles, charmaps or font bytes. Never populated by user scripts.
imported: dict[tuple, tuple[bool, dict[str, str]]] = {}
_MAX_IMPORT_FACES = 4096

#: name 表里「族名」的两个 nameID：16 = typographic family（FreeType 优先），1 = family。
_FAMILY_NAME_IDS = (16, 1)
#: 中文记录的偏好顺序：Windows 平台的语言 ID（简体大陆 / 新加坡 → 繁体台湾 / 香港 / 澳门），
#: 再到 Mac 平台（33 = 简体、19 = 繁体）。
_ZH_WIN_LANGS = (0x0804, 0x1004, 0x0404, 0x0C04, 0x1404)
_ZH_MAC_LANGS = (33, 19)
#: Mac 平台记录的编码 → Python 编解码器（其它编码的 Mac 记录跳过）
_MAC_CODECS = {0: "mac_roman", 25: "gb2312", 2: "big5"}


def _decode_sfnt_name(plat: int, enc: int, raw: bytes) -> str | None:
    try:
        if plat in (0, 3):
            s = raw.decode("utf-16-be")
        elif plat == 1 and enc == 0 and any(b >= 0x80 for b in raw):
            # Mac Roman 记录里的高位字节多半是被标错编码的 GBK / Big5（实测
            # 「【肆柒】忍冬藤」解成 `Áèç`）：猜不准就不解
            return None
        elif plat == 1 and enc in _MAC_CODECS:
            s = raw.decode(_MAC_CODECS[enc])
        else:
            return None
    except UnicodeDecodeError:
        return None
    s = s.strip("\x00").strip()
    return s or None


def _freetype_ascii(plat: int, raw: bytes) -> str:
    """FreeType 把一条 name 记录变成 `family_name` 的方式：Unicode 平台按 UTF-16
    码元、其它平台按字节，可打印 ASCII 原样、其余一律 `?`。matplotlib 登记的名字
    就是这个——用它反推 FreeType 当初读的是哪一条记录。"""
    if plat in (0, 3):
        units = [int.from_bytes(raw[i : i + 2], "big") for i in range(0, len(raw) - 1, 2)]
    else:
        units = list(raw)
    return "".join(chr(u) if 32 <= u < 127 else "?" for u in units).strip()


def _family_records(font) -> list[tuple[int, int, int, str, str]]:
    """一张脸 name 表里的族名记录 → (nameID, 平台, 语言, 解码后的名字, FreeType 会读成的样子)。"""
    out = []
    sfnt = font.get_sfnt()
    for (plat, enc, lang, nid), raw in sfnt.items():
        if nid not in _FAMILY_NAME_IDS:
            continue
        text = _decode_sfnt_name(plat, enc, raw)
        if text:
            out.append((nid, plat, lang, text, _freetype_ascii(plat, raw)))
    return out


def _zh_rank(plat: int, lang: int) -> int | None:
    if plat == 3 and lang in _ZH_WIN_LANGS:
        return _ZH_WIN_LANGS.index(lang)
    if plat == 1 and lang in _ZH_MAC_LANGS:
        return len(_ZH_WIN_LANGS) + _ZH_MAC_LANGS.index(lang)
    return None


def entry_face_index(entry) -> int:
    """注册表一条登记（`FontEntry`）指的是字体集里第几张脸——读登记的**唯一**出处。

    matplotlib 3.11+ 的 `FontEntry` 有 `index` 字段（`ttfFontProperty` 从
    `FT2Font.face_index` 抄进来，`addfont` 给字体集的每张脸各登记一条）；登记的
    `fname` 若是 `FontPath`，索引也可能挂在它身上（`font_face_index`）。两处都认，
    先认字段。3.10 及以前两处都没有，恒为 0。漏掉它，同一个 `.ttc` 的每张脸都会
    被当成第 0 张：名字张冠李戴、别名互相覆盖。
    """
    return int(getattr(entry, "index", 0) or 0) or font_face_index(entry.fname)


def _true_name(registered: str, records) -> str | None:
    """登记名里有 `?` 时，FreeType 当初读的那条记录的真名（正确解码）。

    按「那条记录经 FreeType 的 ASCII 化等于登记名」认，nameID 16 优先于 1、
    中文记录优先；认不出就 None（宁可不列，也不给一张脸安错名字）。
    """
    hits = [r for r in records if r[4] == registered and r[3] != registered]
    if not hits:
        return None
    hits.sort(key=lambda r: (_FAMILY_NAME_IDS.index(r[0]), _zh_rank(r[1], r[2]) is None))
    return hits[0][3]


def _zh_display_name(name: str, records) -> str | None:
    """`name`（matplotlib 认的名字）在同一 nameID 下的中文名；没有或相同就 None。"""
    nids = [r[0] for r in records if r[3] == name]
    for nid in sorted(set(nids), key=_FAMILY_NAME_IDS.index):
        zh = sorted(
            (r for r in records if r[0] == nid and _zh_rank(r[1], r[2]) is not None),
            key=lambda r: _zh_rank(r[1], r[2]),
        )
        if zh and zh[0][3] != name:
            return zh[0][3]
    return None


def font_display_labels(face) -> dict[str, str]:
    """同一张脸可能登记了多个族名，各自取同一 nameID 下的中文显示名。"""
    records = _family_records(face)
    if not any(_zh_rank(plat, lang) is not None for _, plat, lang, _, _ in records):
        return {}
    names = {r[3] for r in records}
    return {name: label for name in names if (label := _zh_display_name(name, records))}


def font_face_index(path) -> int:
    """字体路径带的面索引：matplotlib 3.11 起 `findfont` 给的是 `FontPath`（`str` 子类，
    带 `.face_index`），`fname=` 接过去原样存着、渲染也按它读字体集里那一张脸。3.10 及以前
    是普通 `str`，恒为 0。**任何把字体路径变成普通字符串的地方都会丢掉它**
    （`os.path.abspath`、`str()`），所以先取出来再转。"""
    return int(getattr(path, "face_index", 0) or 0)


def font_file_key(path, face_index: int | None = None, *, stamps: dict | None = None) -> tuple:
    """按字体（文件, 面）缓存的**唯一**键：文件本身，不是脚本写的那串路径。native 会话里
    两次 `plt.show()` 之间脚本可以换 cwd，同一个相对 fname（`fonts/main.ttf`）指的就是另一个
    文件；同一个文件被原地换掉（字节变了）也要重新读。字体集（`.ttc` / `.otc`）里不同的脸
    是不同的键——`face_index` 不给就取路径自带的（`font_face_index`）。

    第 0 项是绝对路径、最后一项是面索引，打开字体用这两项。以字体路径作键的缓存都走这里：
    `overrides._FILE_FACE`、`manifest._FT_FONTS`。"""
    index = font_face_index(path) if face_index is None else int(face_index)
    path = os.path.abspath(os.fspath(path))
    # A collection or an alias can contribute many entries to a single scan.
    # The caller owns this snapshot and must discard it after that scan.
    stamp = stamps.get(path) if stamps is not None else None
    if stamp is None:
        try:
            st = os.stat(path)
        except OSError:
            return (path, index)
        stamp = (st.st_dev, st.st_ino, st.st_mtime_ns, st.st_size)
        if stamps is not None:
            stamps[path] = stamp
    return (path, *stamp, index)


# Script ranges for the explicit Chinese-font choice. Fullwidth ASCII letters and
# digits are deliberately excluded; they follow the primary face when present.
_CHINESE_FONT_RANGES = (
    (0x2E80, 0x2FFF),
    (0x3000, 0x303F),
    (0x3100, 0x312F),
    (0x31A0, 0x31EF),
    (0x3400, 0x4DBF),
    (0x4E00, 0x9FFF),
    (0xF900, 0xFAFF),
    (0xFE30, 0xFE4F),
    (0xFF01, 0xFF0F),
    (0xFF1A, 0xFF20),
    (0xFF3B, 0xFF40),
    (0xFF5B, 0xFF60),
    (0xFFE0, 0xFFE6),
    (0x20000, 0x2EE5F),
    (0x2F800, 0x2FA1F),
    (0x30000, 0x3347F),
)


def _has_chinese_font_codepoint(codepoints: Iterable[int]) -> bool:
    # FT2Font doesn't promise a sorted cmap. Check the first key at or above
    # each lower bound instead of testing every glyph against all ranges.
    points = sorted(codepoints)
    for start, end in _CHINESE_FONT_RANGES:
        i = bisect_left(points, start)
        if i < len(points) and points[i] <= end:
            return True
    return False


def measure(face, *, require_complete: bool = False) -> tuple[bool, dict[str, str]]:
    """Do not seed the manifest cache with incomplete observations from discovery."""
    try:
        labels = font_display_labels(face)
    except (RuntimeError, ValueError, OSError):
        if require_complete:
            raise
        labels = {}
    try:
        # Common CJK fonts can be rejected before allocating their huge cmaps.
        if any(face.get_char_index(cp) for cp in (0x4E2D, 0x6587, 0x3001, 0x3002, 0xFF0C, 0x20000)):
            return False, labels
        return not _has_chinese_font_codepoint(face.get_charmap()), labels
    except (RuntimeError, ValueError, OSError):
        if require_complete:
            raise
        return False, labels


def _windows_font_directory() -> str | None:
    """Only the local Windows installation, independent of the registry and user cache."""
    import ctypes

    query = ctypes.WinDLL("kernel32").GetSystemWindowsDirectoryW
    query.argtypes = [ctypes.c_wchar_p, ctypes.c_uint]
    query.restype = ctypes.c_uint
    buf = ctypes.create_unicode_buffer(32768)
    if not 0 < query(buf, len(buf)) < len(buf):
        return None
    drive, _ = os.path.splitdrive(buf.value)
    if len(drive) != 2 or not drive.endswith(":") or not os.path.isabs(buf.value):
        return None
    return os.path.join(buf.value, "Fonts")


def windows_picker_metadata(entries, open_face, suffixes: tuple[str, ...]) -> dict:
    """Measure registered faces of regular files directly inside the system Fonts folder.

    Matplotlib may have read an old fontlist from a writable cache. Never follow a
    registry entry to a file outside the directory, including via a reparse point.
    """
    import stat

    directory = _windows_font_directory()
    if not directory or os.path.normcase(
        os.path.realpath(directory, strict=True)
    ) != os.path.normcase(directory):
        return {}

    def reparse(info):
        return getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT

    if reparse(os.lstat(directory)):
        return {}
    with os.scandir(directory) as files:
        regular = {
            f.name
            for f in files
            if f.name.lower().endswith(suffixes)
            and f.is_file(follow_symlinks=False)
            and not reparse(f.stat(follow_symlinks=False))
        }

    found = {}
    for entry in entries:
        if len(found) >= _MAX_IMPORT_FACES:
            break
        try:
            path = os.fspath(entry.fname)
            if (
                not isinstance(path, str)
                or os.path.normcase(os.path.dirname(path)) != os.path.normcase(directory)
                or os.path.basename(path) not in regular
            ):
                continue
            index = entry_face_index(entry)
            key = font_file_key(path, index)
            if len(key) != 6 or key in found:
                continue
            face = open_face(key[0], index)
            if getattr(face, "face_index", 0) != index or os.fspath(face.fname) != key[0]:
                continue
            result = measure(face, require_complete=True)
            if font_file_key(path, index) == key:
                found[key] = result
        except Exception:
            # The normal manifest lookup will retry unreadable or incomplete faces.
            continue
    return found


def _coretext_font_paths() -> list[str] | None:
    """Read installed font URLs from Core Text. Reject a partial or unreadable result."""
    import ctypes as c

    core = c.CDLL("/System/Library/Frameworks/CoreText.framework/CoreText")
    cf = c.CDLL("/System/Library/Frameworks/CoreFoundation.framework/CoreFoundation")
    ptr, idx = c.c_void_p, c.c_long
    core.CTFontManagerCopyAvailableFontURLs.argtypes = []
    core.CTFontManagerCopyAvailableFontURLs.restype = ptr
    cf.CFArrayGetCount.argtypes = [ptr]
    cf.CFArrayGetCount.restype = idx
    cf.CFArrayGetValueAtIndex.argtypes = [ptr, idx]
    cf.CFArrayGetValueAtIndex.restype = ptr
    cf.CFURLGetFileSystemRepresentation.argtypes = [ptr, c.c_bool, ptr, idx]
    cf.CFURLGetFileSystemRepresentation.restype = c.c_bool
    cf.CFRelease.argtypes = [ptr]
    cf.CFRelease.restype = None
    urls = core.CTFontManagerCopyAvailableFontURLs()
    if not urls:
        return None
    try:
        paths: dict[str, None] = {}
        buf = c.create_string_buffer(4096)
        for i in range(cf.CFArrayGetCount(urls)):
            url = cf.CFArrayGetValueAtIndex(urls, i)
            if not url or not cf.CFURLGetFileSystemRepresentation(url, True, buf, len(buf)):
                return None
            paths[os.fsdecode(buf.value)] = None
        if not paths or not all(os.path.isabs(p) and os.path.isfile(p) for p in paths):
            return None
        return list(paths)
    finally:
        cf.CFRelease(urls)


@contextlib.contextmanager
def _observe_system_faces(fm, paths):
    """Measure already open faces of unchanged system files, for this import only."""
    import sys
    import threading

    original = getattr(fm, "ttfFontProperty", None)
    add = getattr(getattr(fm, "FontManager", None), "addfont", None)
    if (
        getattr(original, "__globals__", None) is not vars(fm)
        or getattr(add, "__globals__", None) is not vars(fm)
        or not hasattr(add, "__code__")
    ):
        yield
        return

    owner = threading.get_ident()
    stamps = {}
    for path in paths:
        font_file_key(path, 0, stamps=stamps)

    def observe(*args, **kwargs):
        entry = original(*args, **kwargs)
        try:
            if (
                len(args) == 1
                and not kwargs
                and threading.get_ident() == owner
                and sys._getframe(1).f_code is add.__code__
                and len(imported) < _MAX_IMPORT_FACES
            ):
                face = args[0]
                index = entry_face_index(entry)
                key = font_file_key(entry.fname, index)
                if (
                    len(key) == 6
                    and stamps.get(key[0]) == key[1:-1]
                    and index == getattr(face, "face_index", 0)
                    and os.fspath(face.fname) == os.fspath(entry.fname)
                ):
                    imported[key] = measure(face, require_complete=True)
        except Exception:
            # Failure of the optional observation must never remove a Matplotlib entry.
            pass
        return entry

    fm.ttfFontProperty = observe
    try:
        yield
    finally:
        fm.ttfFontProperty = original


@contextlib.contextmanager
def macos_font_probe(*, observe_faces: bool = False):
    """Only during the initial font_manager import. No changes to saved dependencies or PATH."""
    import shutil
    import subprocess
    import sys
    import threading

    check_output = subprocess.check_output
    observers = contextlib.ExitStack()
    owner = threading.get_ident()

    def query(*args, **kwargs):
        # A cache hit makes no call. Leave custom tools, other threads and every other
        # command (including fc-list) alone. An upstream change keeps the regular path.
        if (
            len(args) == 1
            and not kwargs
            and type(args[0]) is list
            and args[0] == ["system_profiler", "-xml", "SPFontsDataType"]
            and threading.get_ident() == owner
        ):
            try:
                caller = sys._getframe(1)
                fm = sys.modules.get("matplotlib.font_manager")
                if (
                    fm is not None
                    and caller.f_globals is vars(fm)
                    and caller.f_code.co_name == "_get_macos_fonts"
                    and shutil.which("system_profiler") == "/usr/sbin/system_profiler"
                ):
                    import plistlib

                    paths = _coretext_font_paths()
                    if paths:
                        if observe_faces:
                            with contextlib.suppress(Exception):
                                observers.enter_context(_observe_system_faces(fm, paths))
                        return plistlib.dumps(
                            [{"_items": [{"path": p} for p in paths]}], fmt=plistlib.FMT_BINARY
                        )
            except Exception:
                # An audit hook may deny frame access. Keep normal discovery on any failure.
                pass
        return check_output(*args, **kwargs)

    subprocess.check_output = query
    try:
        yield
    finally:
        subprocess.check_output = check_output
        observers.close()
