"""Per-face metadata needed by font pickers, including during the first Matplotlib import.

Only the standard library belongs here. The bundled worker sees open FreeType faces during
discovery, before importing the plotting engine. All other paths use the same measurements
when they open a face for the manifest.
"""

from __future__ import annotations

import os
from bisect import bisect_left
from collections.abc import Iterable

# One-shot handoff from font discovery to the ordinary file-keyed manifest cache. Do not
# retain FreeType handles, charmaps or font bytes. Never populated by user scripts.
imported: dict[tuple, tuple[bool, dict[str, str]]] = {}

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
