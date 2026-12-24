"""整理出来的表有没有漏掉原表的数（ADR 0249 修订 2026-12-23）：脚本数错列号时整列的数会不见，而脚本自报的行数照样对得上。

做法：原工作簿每一块里的数，与输出表里的数按出现次数比（忽略顺序，6 位有效数字）。只看**留下来最多的那一块**，并且它的数至少一半都在输出表里——
求过均值、拟合、换过单位、取整过的表留不下几个数，不算；只取一块时别的块不算。脚本申报过丢掉的整行、连续编号列也不算。
百分比的两种写法（`29%` / `0.29`）是同一个数，但要有依据才这样认（`_pay_percent`）：单凭差 100 倍不算，否则 0.29 nm 写成 29 nm 会没有提醒。
只看事实、只报坐标与个数，不回显数据；判断不了一律回 None，绝不因为这一项让检查出错。只认 XLSX。
"""

from __future__ import annotations

import bisect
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


def _times(key: str, factor: float) -> str:
    v = float(key)
    return f"{(v * factor if factor >= 1 else v / round(1 / factor)) + 0.0:.6g}"


#: 列名里说「这一列是百分数」/「是 0–1 的比例」的写法。`95% CI`（数字后面的 %）、percentile、百分位数不是单位
_PERCENT_NAME = re.compile(
    r"(?<![0-9])(?<![0-9]\s)[%％]|percent(?!ile)|(?<![a-z])pct(?![a-z])|百分(?!位)", re.I
)
_FRACTION_NAME = re.compile(r"(?<![a-z])(?:fraction|proportion)(?!al)|比例|占比", re.I)
_TRAILING_UNIT = re.compile(r"[\[(（【]([^\[\](（）)【】]+)[\])）】]\s*$|[/／]\s*([^/／\s]+)\s*$")
_PERCENT_TEXT = re.compile(r"([-+]?[0-9]+(?:\.[0-9]+)?)\s*[%％]")


def _says(text: str) -> str | None:
    """这段列名 / 单位说的是什么：`percent`、`fraction`、`unit`（写明了别的单位），没说 = None。"""
    t = text.strip()
    m = _TRAILING_UNIT.search(t)
    unit = (m.group(1) or m.group(2)).strip() if m else t
    if _PERCENT_NAME.search(unit):
        return "percent"
    suffix = adf.unit_suffix(t)
    # 整格只有一个字母时分不清是单位还是组名（`A`、`K`），不当单位
    bare = m is None and len(unit) == 1
    if (not bare and adf._unit_cell(unit)) or (
        suffix is not None and adf.UNITS[suffix.group("unit")] != "%"
    ):
        return "unit"
    if _PERCENT_NAME.search(t):
        return "percent"
    return "fraction" if _FRACTION_NAME.search(t) else None


def _column_says(rows, numbers, merges, top: int, first: int, c: int) -> str | None:
    """一列第一个数上方的字（列名、单位行、合并的组名），离数最近的先算。"""
    for i in range(bisect.bisect_left(numbers, first) - 1, -1, -1):
        if numbers[i] < top:
            break
        at = next((a for m, a, b in merges if m == numbers[i] and a <= c <= b), c)
        if at < len(rows[i]) and (said := _says(rows[i][at])):
            return said
    return None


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
    """→ `[(工作表名, 首列, 首行, 末列, 末行, {(行号, 列): 键}, {(行号, 列): 依据}), …]`；依据 = `format`（百分比格式的格子）
    或 `_says` 的结果，没有的不列。"""
    out = []
    with xlsxread.XlsxBook(path) as book:
        for info in book.sheets:
            shown = book.read(info.index, percent_cell=adf.NumberCell)
            rows = [[getattr(x, "raw", x) for x in r] for r in shown]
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
                basis: dict[tuple[int, int], str] = {}
                for c in range(c0, c1 + 1):
                    col = [
                        (n, k)
                        for n, r in zip(numbers, rows)
                        if r0 <= n <= r1
                        and n not in heading
                        and c < len(r)
                        and (k := _key(r[c])) is not None
                    ]
                    if not col or _counts(col):
                        continue
                    cells.update({(n, c): k for n, k in col})
                    said = _column_says(rows, numbers, book.merges, r0, col[0][0], c)
                    if said:
                        basis.update({(n, c): said for n, _k in col})
                    basis.update(
                        {
                            (n, c): "format"
                            for n, r in zip(numbers, shown)
                            if (n, c) in cells and isinstance(r[c], adf.NumberCell)
                        }
                    )
                if cells:
                    out.append((info.name, c0, r0, c1, r1, cells, basis))
    return out


def _ref(cell: tuple[int, int]) -> str:
    return f"{adf.col_letter(cell[1])}{cell[0]}"


def _pay_percent(short: Counter, spare: Counter, cells, basis, out_says) -> None:
    """换过百分比写法的数从 `short` 里划掉。原表的格子自己有依据就够：百分比格式、列名说是比例的只认 ×100，列名说是百分数的只认 ÷100；
    原表没说时看输出那一列的名字；原表写明了别的单位（nm、mg…）就不认。"""
    kinds: dict[str, Counter] = {}
    for cell, k in cells.items():
        if k in short:
            kinds.setdefault(k, Counter())[basis.get(cell)] += 1
    for k in list(short):
        have = kinds.get(k, Counter())
        up, down = _times(k, 100), _times(k, 0.01)
        for n, other, said in (
            (have["format"] + have["fraction"], up, None),
            (have["percent"], down, None),
            (have[None], up, "percent"),
            (have[None], down, "fraction"),
        ):
            n = min(short[k], n, spare[other])
            if said:
                n = min(n, out_says[said][other])
                out_says[said][other] -= n
            short[k] -= n
            spare[other] -= n


def _find(blocks, got: Counter, dropped: int, out_says) -> Missing | None:
    total = sum(got.values())
    best = None
    for b in blocks:
        src = Counter(b[5].values())
        kept = sum((src & got).values())
        if best is None or kept > best[0]:
            best = (kept, b, src)
    if best is None:
        return None
    kept, (sheet, c0, r0, c1, r1, cells, basis), src = best
    if kept < KEPT_MIN or kept < KEPT_SHARE * sum(src.values()) or kept < OUT_SHARE * total:
        return None
    short = src - got
    _pay_percent(short, got - src, cells, basis, out_says)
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
            out_says = {"percent": Counter(), "fraction": Counter()}
            with open(out_path, encoding="utf-8-sig", newline="") as fh:
                rows = csv.reader(fh)
                heads = [_says(h) for h in next(rows, None) or []]
                for row in rows:
                    # 长表的单位写在旁边一列
                    unit = "percent" if any(x.strip() in ("%", "％") for x in row) else None
                    for j, cell in enumerate(row):
                        said = (heads[j] if j < len(heads) else None) or unit
                        # 读表模块给的百分比格子写进 CSV 是 `29%`：值是 29，写法自己就是依据
                        if m := _PERCENT_TEXT.fullmatch(cell.strip()):
                            cell, said = m.group(1), "percent"
                        if (k := _key(cell)) is None:
                            continue
                        got[k] += 1
                        if said in out_says:
                            out_says[said][k] += 1
            dropped = sum(d["count"] for d in report["dropped"])
            return _find(self._blocks, got, dropped, out_says)
        except (OSError, ValueError, KeyError, csv.Error, MemoryError):
            self._blocks = self._blocks or []
            return None
