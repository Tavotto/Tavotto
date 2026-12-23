"""看一张表的结构（ADR 0249 第 1 期）：给 agent 的只读视图——工作表清单、有界的格子窗口（A1 坐标）、合并单元格、Tavotto 认出的几块、规则读法。

一个引擎函数、两个工具名：内置整理 agent 的 `look_table`（`agent_runner/prepare_tools`）与宿主插件的 `tavotto_data_layout`（第 3 期）。
**只读**：不改数据文件、不写缓存；读表走 `xlsxread.XlsxBook` 与规则读表本身（防护一条不少）。返回的格子是文件内容的窗口——
发给模型的量由调用方按字符数计进它自己的累计上限（整理 agent = `SOURCE_TOTAL_MAX`），本函数只保证单次有界。纯标准库。
"""

from __future__ import annotations

import csv
import io
import re
from pathlib import Path
from types import SimpleNamespace

from . import ai_data_figure as adf, xlsxread

#: 单次窗口的大小（维护者待定，ADR 0249「待维护者定」第 1 条）
LAYOUT_ROWS = 40
LAYOUT_COLS = 26
LAYOUT_CELL_CHARS = 40
#: 每块给出第一行的几个名字
BLOCK_NAMES = 6
#: 文本表分块分析只看开头这么多条记录（整份读会随文件大小涨内存）
TEXT_BLOCK_ROWS = 2000
#: 整张表读不成时，最多给几块数据各带一份读法
BLOCK_READINGS = 6
#: 规则读法里列名最多列几个
READING_COLUMNS = 40

_RANGE = re.compile(r"^([A-Z]{1,3})(\d{1,7})(?::([A-Z]{1,3})(\d{1,7}))?$")
#: 图号 / 表号开头（`Figure 6B`、`Fig. S3a`、`Supplementary Table 1`、`图 2`）：单列块第一格是标题的凭据
_FIGURE_LABEL = re.compile(
    r"(?:(?:supplementary|supp\.?|extended data)\s+)?(?:(?:figure|fig|table)\b\.?|[图表])\s*S?\d",
    re.I,
)


class LayoutError(ValueError):
    """参数不对（`window` 写错、工作表不存在）：稳定码在 `code`；工作表不存在时 `sheets` 是有哪几张（至多 20 张、每个名字 80 字）。"""

    def __init__(self, code: str, detail: str = "", sheets: tuple[str, ...] = ()):
        super().__init__(f"{code}: {detail}" if detail else code)
        self.code = code
        self.sheets = [s[:80] for s in sheets[:20]]


def _ref(row: int, col: int) -> str:
    return f"{adf.col_letter(col)}{row}"


def _span(r0: int, c0: int, r1: int, c1: int) -> str:
    return f"{_ref(r0, c0)}:{_ref(r1, c1)}"


def _cell(text: str) -> str:
    text = text.replace("\r", " ").replace("\n", " ").strip()
    return text if len(text) <= LAYOUT_CELL_CHARS else text[: LAYOUT_CELL_CHARS - 1] + "…"


def parse_window(window: str | None, used: tuple[int, int, int, int]) -> tuple[int, int, int, int]:
    """`"B7"`（从这一格起）或 `"B7:F40"` → `(首行, 首列, 末行, 末列)`，裁到已用范围与单次上限之内。不给 = 已用范围左上角起。"""
    ur0, uc0, ur1, uc1 = used
    if window is None or not str(window).strip():
        r0, c0 = ur0, uc0
        r1, c1 = ur1, uc1
    else:
        m = _RANGE.match(str(window).strip().upper())
        if m is None:
            raise LayoutError("layout_window_invalid", str(window)[:40])
        r0, c0 = int(m[2]), adf._col_index(m[1])
        r1, c1 = (int(m[4]), adf._col_index(m[3])) if m[3] else (ur1, uc1)
        if r1 < r0 or c1 < c0:
            raise LayoutError("layout_window_invalid", str(window)[:40])
    r1 = min(r1, r0 + LAYOUT_ROWS - 1, max(ur1, r0))
    c1 = min(c1, c0 + LAYOUT_COLS - 1, max(uc1, c0))
    return r0, c0, r1, c1


class _OneRead:
    """同一本工作簿的一张表按几个范围各读一次：格子只解析一遍（每次给一份新的行，读表会就地改百分比格子）。"""

    def __init__(self, book: xlsxread.XlsxBook):
        self._book = book
        self._rows: dict = {}

    def __getattr__(self, name):
        return getattr(self._book, name)

    def read(self, sheet=None, *, percent_cell=None):
        key = (self._book.resolve(sheet).index, percent_cell)
        if key not in self._rows:
            rows = self._book.read(sheet, percent_cell=percent_cell)
            self._rows = {key: rows}
        return [list(r) for r in self._rows[key]]


def _call(s, path: Path, module: str) -> str | None:
    """脚本里读出这张表的那一句（与规则读表生成的画图脚本同一个 `_xlsx_reader_expr` / `_reader_expr`）：几层表头、分隔列、单位行都已写好。"""
    from . import ai_data_template  # 延后 import：只有整理任务用得到

    if s.large is not None:
        return None
    entry = SimpleNamespace(summary=s, path=str(path))
    if s.kind == "xlsx":
        expr = f"{module}.{ai_data_template._xlsx_reader_expr(entry, 'path', repr(s.sheet))}"
    else:  # 脚本里的 `path` 是字符串，读字节要先打开；嵌套的运行时函数也得带模块名
        expr = ai_data_template._reader_expr(
            entry, False, "path", prefix=f"{module}.", raw="open(path, 'rb').read()"
        )
    return f"header, rows = {expr}"


def _titled_column(book, sheet: str, region: str) -> tuple[int, str] | None:
    """只有一列的块，第一格是图号 / 表号（`Figure 6B`）、第二格是文字、第三格起是数：第一格是标题，第二格才是列名 → `(列名的行号, 标题)`。

    只凭「两格文字再接数」分不出标题和「列名 + 一条文字观测」（`Value` / `<0.1` / 3.2…），那样会把观测当列名丢掉。"""
    m = _RANGE.match(region)
    if m is None or (m[3] or m[1]) != m[1]:
        return None
    j, lo, hi = adf._col_index(m[1]), int(m[2]), int(m[4] or m[2])
    rows = book.read(sheet)
    got = [
        (n, r[j])
        for n, r in zip(book.row_numbers, rows)
        if lo <= n <= hi and j < len(r) and r[j].strip()
    ][:3]
    kinds = [adf.parse_cell(c)[0] for _n, c in got]
    if kinds != ["text", "text", "numeric"] or not _FIGURE_LABEL.match(got[0][1].strip()):
        return None
    return got[1][0], _cell(got[0][1])


def _reading(
    path: Path,
    sheet: str | None,
    module: str | None = None,
    book=None,
    region=None,
    header_row: int | None = None,
):
    try:
        if book is None:
            s = adf.inspect_data_source(path, sheet, v2=True, allow_large=True)
        else:
            s = adf._summarize_book(
                book, sheet, parse=adf.parse_cell, region=region, header_row=header_row
            )
    except adf.DataSourceError as exc:
        return {"ok": False, "code": exc.code}
    cols = list(s.columns)
    out = {
        "ok": True,
        "header_row": s.header_line,
        "header_layers": s.header_layers[0] if s.header_layers else 1,
        "region": s.region,
        "layout": s.layout,
        "rows": s.row_count if s.row_count is not None else len(s.rows),
        "columns": cols[:READING_COLUMNS],
    }
    if len(cols) > adf.MAX_COLUMNS:  # 宽表要按名字挑列：列名全给
        out["columns"] = cols
    elif len(cols) > READING_COLUMNS:
        out["more_columns"] = len(cols) - READING_COLUMNS
    if module and (call := _call(s, path, module)):
        out["read_with"] = call
    return out


def _block_readings(book, sheet: str, path: Path, blocks: list[dict], module: str | None) -> None:
    """整张表读不成时，每一块数据各按规则读一遍（ADR 0249 修订 2026-12-23）：读得成的块带上自己的 `reading`。就地改 `blocks`。"""
    for b in [b for b in blocks if b["data"]][:BLOCK_READINGS]:
        titled = _titled_column(book, sheet, b["range"])
        got = _reading(path, sheet, module, book, b["range"], titled[0] if titled else None)
        if titled:
            b["title"] = titled[1]
        if got["ok"]:
            b["reading"] = {
                k: got[k]
                for k in ("header_row", "rows", "columns", "more_columns", "read_with")
                if k in got
            }


def _grid(
    rows: list[list[str]],
    numbers: list[int],
    merges,
    sheet_info,
    window,
    path,
    sheet,
    used=None,
    fetch=None,
):
    """`used` / `fetch` 只给文本表用：已用范围由流式扫描得出，`fetch(r0, r1)` 再流式取窗口行；`rows` 只是供分块分析的开头样本。"""
    width = max((len(r) for r in rows), default=0)
    if not rows or width == 0:
        return {"used": None, "window": None, "cells": {}, "merges": [], "blocks": [], "next": None}
    if used is None:
        used = (numbers[0], 0, numbers[-1], width - 1)
    r0, c0, r1, c1 = parse_window(window, used)
    by_row = dict(zip(numbers, rows)) if fetch is None else fetch(r0, r1)
    cells: dict[str, str] = {}
    for n in range(r0, r1 + 1):
        row = by_row.get(n)
        if row is None:
            continue
        for j in range(c0, min(c1, len(row) - 1) + 1):
            if row[j].strip():
                cells[_ref(n, j)] = _cell(row[j])
    spans = [
        _span(row, a, row, b) for row, a, b in merges if r0 <= row <= r1 and a <= c1 and b >= c0
    ]
    blocks = []
    found = adf.xlsx_blocks(rows, numbers, merges)
    for b0, b1, b2, b3, is_data in found:
        if any(
            (a0, a1, a2, a3) != (b0, b1, b2, b3) and a0 <= b0 and a1 <= b1 and b2 <= a2 and b3 <= a3
            for a0, a1, a2, a3, _d in found
        ):
            continue  # 整块落在另一块里面：是那张表里被空格子隔开的一段，不是另一张表
        first = by_row.get(b0, [])
        names = [
            _cell(first[j]) for j in range(b1, min(b3, len(first) - 1) + 1) if first[j].strip()
        ]
        blocks.append(
            {
                "range": _span(b0, b1, b2, b3),
                "data": bool(is_data),
                "first_row": names[:BLOCK_NAMES],
            }
        )
    nxt = {}
    if r1 < used[2]:
        nxt["down"] = _ref(r1 + 1, c0)
    if c1 < used[3]:
        nxt["right"] = _ref(r0, c1 + 1)
    return {
        "used": _span(*used),
        "window": _span(r0, c0, r1, c1),
        "cells": cells,
        "merges": spans,
        "blocks": blocks,
        "next": nxt or None,
    }


def table_layout(
    path: str | Path,
    sheet: str | None = None,
    window: str | None = None,
    module: str | None = None,
) -> dict:
    """一张表的结构视图（见模块说明）。`module`（整理 agent 给，脚本里读表模块的名字）：读得成的读法多带一句能照抄的 `read_with`。读不了的文件 → `{"ok": False, "code": …}`；参数错 → `LayoutError`。"""
    p = Path(path)
    if adf.table_kind(p) == "xlsx":
        try:
            # 只有整理 agent 读得到宽表；宿主工具接着就要直接出图，照旧 `MAX_COLUMNS`
            with xlsxread.XlsxBook(p, xlsxread.WIDE_COLUMNS if module else None) as book:
                sheets = [{"name": s.name, "hidden": s.hidden} for s in book.sheets]
                try:
                    info = book.resolve(sheet)
                except xlsxread.XlsxError:
                    raise LayoutError(
                        "layout_sheet_not_found",
                        str(sheet)[:80],
                        tuple(s.name for s in book.sheets if not s.hidden),
                    ) from None
                rows = book.read(info.name)
                numbers = list(book.row_numbers)
                merges = list(book.merges)
                out = {"ok": True, "kind": "xlsx", "sheets": sheets, "sheet": info.name}
                out.update(_grid(rows, numbers, merges, info, window, p, info.name))
                one = _OneRead(book)
                out["reading"] = _reading(p, info.name, module, one)
                if out["reading"]["ok"] and len(out["blocks"]) == 1:
                    # 每列不到 `BLOCK_MIN_NUMBERS` 个数的小表：整张都读得成，就不能同时说这一块不是数据
                    out["blocks"][0]["data"] = True
                if out["reading"].get("code") == "data_header_invalid":
                    _block_readings(one, info.name, p, out["blocks"], module)
        except xlsxread.XlsxError as exc:
            return {"ok": False, "code": exc.code}
        return out
    # 文本表：按规则读法的分隔符切开（读不成时按逗号）；窗口里是文件的物理行
    info = adf.read_text_table(p)
    if info.encoding is None:
        return {"ok": False, "code": info.code or "data_unreadable"}
    delim = info.delimiter or ","
    codec = adf.large_codec(info.encoding)

    def records():
        # 同一份读法解析（引号 / 跨行字段按一条记录，行号 = 起始物理行号）；流式，不把整份文件留在内存里
        with io.TextIOWrapper(p.open("rb"), encoding=codec, newline="") as fh:
            for n, cells, _raw in adf.iter_records(fh, delim):
                yield n, cells

    rows, numbers = [], []
    first = last = None
    width = 0
    try:
        for n, cells in records():
            if first is None:
                first = n
            last = n
            width = max(width, len(cells))
            if len(rows) < TEXT_BLOCK_ROWS:
                rows.append(cells)
                numbers.append(n)
    except (OSError, UnicodeDecodeError, csv.Error):
        return {"ok": False, "code": "data_unreadable"}

    def fetch(r0: int, r1: int) -> dict[int, list[str]]:
        got: dict[int, list[str]] = {}
        for n, cells in records():
            if n > r1:
                break
            if n >= r0:
                got[n] = cells
        return got

    used = None if first is None else (first, 0, last, max(width, 1) - 1)
    out = {"ok": True, "kind": "text", "sheets": [], "sheet": None}
    out.update(_grid(rows, numbers, (), None, window, p, None, used, fetch))
    out["reading"] = _reading(p, None, module)
    return out
