"""整理出来的表有没有漏掉原表的数（ADR 0249 修订 2026-12-23）：脚本数错列号时整列的数会不见，而脚本自报的行数照样对得上。

做法：原工作簿每一块里的数，与输出表里的数按出现次数比（忽略顺序，6 位有效数字）。只看**留下来最多的那一块**，并且它的数至少一半都在输出表里——
求过均值、拟合、换过单位、取整过的表留不下几个数，不算；只取一块时别的块不算。脚本申报过丢掉的整行、连续编号列、同一个数的百分比写法也不算。
只看事实、只报坐标与个数，不回显数据；判断不了一律回 None，绝不因为这一项让检查出错。只认 XLSX。
"""

from __future__ import annotations

import csv
import math
import re
from collections import Counter
from dataclasses import dataclass

from . import ai_data_figure as adf, xlsxread

#: 一块的数至少这么大一份在输出表里，才算「这张表是照这一块搬的」
KEPT_SHARE = 0.5
#: 输出表的数至少这么大一份出自这一块（长表会多出编号列，所以不是一半）
OUT_SHARE = 0.25
#: 留下的数少于这么多个：碰巧相同也说得通，不判
KEPT_MIN = 4
#: 报给模型的坐标最多几处
PLACES_MAX = 8


@dataclass(frozen=True)
class Missing:
    sheet: str
    region: str
    count: int
    #: 坐标：整列的 `Q3:Q27`，零散的 `G2`；同一个数有几处、说不准少的是哪一处时 `I2 or O3`
    places: tuple[str, ...]
    #: 涉及的列（`("Q",)`）；说不准的不算在内
    columns: tuple[str, ...]


def _key(cell: str) -> str | None:
    kind, value = adf.parse_cell(cell)
    if kind != "numeric" or not isinstance(value, (int, float)) or not math.isfinite(value):
        return None
    return f"{float(value) + 0.0:.6g}"


def _scaled(key: str) -> tuple[str, str]:
    v = float(key)
    return f"{v * 100 + 0.0:.6g}", f"{v / 100 + 0.0:.6g}"


def _counts(cells) -> bool:
    """连续编号（`1 2 3 …`）：序号列，不带走不算漏。"""
    vals = [float(k) for _r, k in cells]
    return len(vals) >= 3 and all(b - a == 1 for a, b in zip(vals, vals[1:]))


def _heading_rows(book, index: int, region: str, filled: list[int]) -> set[int]:
    """这一块里规则读法认作表头的行号（两层表头里的重复号 `1 2 3` 是列名，不是数据）。读不成 = 空集。"""
    try:
        s = adf._summarize_book(book, index, keep_rows=False, parse=adf.parse_cell, region=region)
    except adf.DataSourceError:
        return set()
    first = s.header_row if s.header_row is not None else filled[0]
    depth = s.header_layers[0] if s.header_layers else 1
    return set([n for n in filled if n >= first][:depth])


def _blocks(path: str):
    """→ `[(工作表名, 首列, 首行, 末列, 末行, {(行号, 列): 键}), …]`"""
    out = []
    with xlsxread.XlsxBook(path) as book:
        for info in book.sheets:
            rows = book.read(info.index)
            numbers = list(book.row_numbers)
            for r0, c0, r1, c1, _data in adf.xlsx_blocks(rows, numbers, book.merges):
                filled = [
                    n
                    for n, r in zip(numbers, rows)
                    if r0 <= n <= r1 and any(x.strip() for x in r[c0 : c1 + 1])
                ]
                region = f"{_ref((r0, c0))}:{_ref((r1, c1))}"
                heading = _heading_rows(book, info.index, region, filled)
                cells: dict[tuple[int, int], str] = {}
                for c in range(c0, c1 + 1):
                    col = [
                        (n, k)
                        for n, r in zip(numbers, rows)
                        if r0 <= n <= r1
                        and n not in heading
                        and c < len(r)
                        and (k := _key(r[c])) is not None
                    ]
                    if not _counts(col):
                        cells.update({(n, c): k for n, k in col})
                if cells:
                    out.append((info.name, c0, r0, c1, r1, cells))
    return out


def _ref(cell: tuple[int, int]) -> str:
    return f"{adf.col_letter(cell[1])}{cell[0]}"


def _find(blocks, got: Counter, dropped: int) -> Missing | None:
    total = sum(got.values())
    best = None
    for b in blocks:
        src = Counter(b[5].values())
        kept = sum((src & got).values())
        if best is None or kept > best[0]:
            best = (kept, b, src)
    if best is None:
        return None
    kept, (sheet, c0, r0, c1, r1, cells), src = best
    if kept < KEPT_MIN or kept < KEPT_SHARE * sum(src.values()) or kept < OUT_SHARE * total:
        return None
    short = src - got
    # 百分比两种写法（`29%` / `0.29`）是同一个数
    spare = got - src
    for k in list(short):
        for other in _scaled(k):
            n = min(short[k], spare[other])
            short[k] -= n
            spare[other] -= n
    short = +short
    if not short:
        return None
    where: dict[str, list[tuple[int, int]]] = {}
    for cell, k in sorted(cells.items()):
        where.setdefault(k, []).append(cell)
    sure = {cell for k, n in short.items() if n == len(where[k]) for cell in where[k]}
    # 脚本申报过丢掉的整行：这一行的数一个不剩，且不超过申报的条数
    by_row: dict[int, set[tuple[int, int]]] = {}
    for cell in cells:
        by_row.setdefault(cell[0], set()).add(cell)
    gone = [
        cs
        for _n, cs in sorted(by_row.items())
        if all(cell in sure or cells[cell] in short for cell in cs)
    ]
    if 0 < len(gone) <= dropped:
        for cs in gone:
            for cell in cs:
                k = cells[cell]
                short[k] -= 1
                where[k].remove(cell)
                sure.discard(cell)
        short = +short
    if not short:
        return None
    # 有的数在几处都有、只少了其中几次：落在已经确定漏了数的列里的先认
    lost = Counter(c for _r, c in sure)
    vague = []
    for k, n in sorted(short.items()):
        if n >= len(where[k]):
            continue
        spots = sorted(where[k], key=lambda s: (-lost[s[1]], s))
        hit = [s for s in spots if lost[s[1]]][:n]
        sure.update(hit)
        if len(hit) < n:
            rest = [s for s in where[k] if s not in hit]
            vague.append(" or ".join(_ref(s) for s in rest[:4]) + (" …" if len(rest) > 4 else ""))
    places = []
    columns = sorted({c for _r, c in sure})
    for c in columns:
        have = sorted(n for n, cc in cells if cc == c)
        miss = sorted(n for n, cc in sure if cc == c)
        if len(miss) > 1 and miss == have:
            places.append(f"{_ref((miss[0], c))}:{_ref((miss[-1], c))}")
        else:
            places += [_ref((n, c)) for n in miss]
    places += vague
    shown = places[:PLACES_MAX]
    if len(places) > PLACES_MAX:
        shown.append(f"and {len(places) - PLACES_MAX} more")
    return Missing(
        sheet,
        f"{_ref((r0, c0))}:{_ref((r1, c1))}",
        sum(short.values()),
        tuple(shown),
        tuple(adf.col_letter(c) for c in columns),
    )


#: 改过一次仍有数没带过来时，接在总结后面给用户看的一句（维护者 2026-12-23 Desk c-280c486300 选 a，原文不改）
_NOTE = {
    "zh": "原表中有 {n} 个数未放入整理后的表（{at}），请核对是否需要。",
    "zh-TW": "原表中有 {n} 個數未放入整理後的表（{at}），請核對是否需要。",
    "en": "{n} numbers from the original table are not in the prepared table ({at}). "
    "Please check whether you need them.",
    "en1": "1 number from the original table is not in the prepared table ({at}). "
    "Please check whether you need it.",
}
_CJK = re.compile(r"[\u4e00-\u9fff]")
_KANA = re.compile(r"[\u3040-\u30ff]")


def user_note(m: Missing, summary: str, language: str | None) -> str:
    """语言跟着它接在后面的那段总结走：中文总结用中文，其余用英文。"""
    if _CJK.search(summary) and not _KANA.search(summary):
        at = "、".join(m.places).replace(" or ", " 或 ")
        at = re.sub(r"、and (\d+) more$", r" 等", at)
        return _NOTE["zh-TW" if language == "zh-TW" else "zh"].format(n=m.count, at=at)
    return _NOTE["en1" if m.count == 1 else "en"].format(n=m.count, at=", ".join(m.places))


class Watch:
    """一次任务一个：原工作簿只读一遍。"""

    def __init__(self, path: str):
        self.path = path
        self._blocks = None

    def look(self, out_path, report: dict) -> Missing | None:
        try:
            if self._blocks is None:
                self._blocks = _blocks(self.path) if adf.table_kind(self.path) == "xlsx" else []
            if not self._blocks:
                return None
            got: Counter = Counter()
            with open(out_path, encoding="utf-8-sig", newline="") as fh:
                rows = csv.reader(fh)
                next(rows, None)
                for row in rows:
                    got.update(k for cell in row if (k := _key(cell)) is not None)
            return _find(self._blocks, got, sum(d["count"] for d in report["dropped"]))
        except (OSError, ValueError, KeyError, csv.Error, MemoryError):
            self._blocks = self._blocks or []
            return None
