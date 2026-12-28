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
#: 界面列给用户挑的几块最多读几块（给模型看的是 `BLOCK_READINGS`，那是为了少发字）
PICK_BLOCKS = 40
#: 一块的标题后面最多补几个与别的块不同的实验条件
BLOCK_CONDITIONS = 4
#: 并排几张表：各自的横轴至少这么多个不同的值（几行的表碰巧排好序，不算证据）
SIDE_MIN_ROWS = 5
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
        r0, c0 = int(m[2]), adf._region_column(m[1])
        r1, c1 = (int(m[4]), adf._region_column(m[3])) if m[3] else (ur1, uc1)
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


def _open(path: Path):
    """工作簿，或当成一张工作表读的文本表（`adf.TextBook`）；两者都不是 = `DataSourceError`。"""
    if adf.table_kind(path) == "xlsx":
        return xlsxread.XlsxBook(path)
    book = adf.text_book(path)
    if book is None:
        raise adf.DataSourceError("data_header_invalid")
    return book


def _call(s, path: Path, module: str) -> str | None:
    """脚本里读出这张表的那一句（与规则读表生成的画图脚本同一个 `_xlsx_reader_expr` / `_reader_expr`）：几层表头、分隔列、单位行都已写好。"""
    from . import ai_data_template  # 延后 import：只有整理任务用得到

    if s.large is not None:
        return None
    entry = SimpleNamespace(summary=s, path=str(path))
    if s.kind == "xlsx":
        expr = ai_data_template._xlsx_reader_expr(entry, "path", repr(s.sheet), f"{module}.")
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
    j, lo, hi = adf._region_column(m[1]), int(m[2]), int(m[4] or m[2])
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
    except adf.LevelRowUnsure as exc:
        if module is None and book is not None and header_row is None:
            # 给用户挑的块：照样列出来，挑中以后再问列名行（`ai_data_overview`）
            return _reading(path, sheet, None, book, region, exc.line)
        return {"ok": False, "code": exc.code}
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


def _block_readings(
    book, sheet: str, path: Path, blocks: list[dict], module: str | None, pick: bool
) -> None:
    """整张表读不成时，每一块数据各按规则读一遍（ADR 0249 修订 2026-12-23）：读得成的块带上自己的 `reading`。就地改 `blocks`。"""
    for b in [b for b in blocks if b["data"]][: PICK_BLOCKS if pick else BLOCK_READINGS]:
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
            if pick:
                b["labels"] = _labels_above(book, sheet, b["range"], got["header_row"])
                if not titled and b.get("title"):
                    b["labels"].append(b["title"])
                b["conditions"] = _conditions_above(book, sheet, b["range"], got["header_row"])


def _labels_above(book, sheet: str, region: str, header_row: int) -> list[str]:
    """块里列名上面、整行只有一格有字的那几格（`Figure 6E`、`5 min`）：这一块自己的标题。"""
    c0, r0, c1, _r1 = adf.region_bounds(region)
    out = []
    for n, row in zip(book.row_numbers, book.read(sheet)):
        if n >= header_row:
            break
        cells = [c.strip() for c in row[c0 : c1 + 1] if c.strip()]
        if n >= r0 and len(cells) == 1:
            # 多组同一个量，条件常写在单位前面。保留末尾的条件，完整量名仍供坐标轴使用。
            label = cells[0]
            if len(label) > LAYOUT_CELL_CHARS and label.endswith((")", "）")):
                if unit := re.search(r"\s+[（(][^()（）]{1,24}[)）]$", label):
                    end = min(12 + len(unit[0]), LAYOUT_CELL_CHARS - 11)
                    label = label[: LAYOUT_CELL_CHARS - end - 1] + "…" + label[-end:]
            out.append(_cell(label))
    return out


def _conditions_above(book, sheet: str, region: str, header_row: int) -> list[str]:
    """块里列名上面紧挨着的实验条件行的各格（纯数字不要）；那一行不是条件行 = 空。"""
    c0, r0, c1, _r1 = adf.region_bounds(region)
    above = [
        [c.strip() for c in row[c0 : c1 + 1]]
        for n, row in zip(book.row_numbers, book.read(sheet))
        if r0 <= n < header_row and any(c.strip() for c in row[c0 : c1 + 1])
    ]
    if not above or not adf._condition_row(above[-1]):
        return []
    return [_cell(c) for c in above[-1] if c and adf.parse_cell(c)[0] != "numeric"]


def _telling(found: list[dict], block: dict) -> list[str]:
    """这一块与别的块**不同**的实验条件（最多 `BLOCK_CONDITIONS` 个）：几块标题、日期、列名都一样时，用户靠它认出是哪一组。"""
    sets = [set(b["conditions"]) for b in found if b.get("conditions")]
    if len(sets) < 2:
        return []
    shared = set.intersection(*sets)
    return [c for c in block.get("conditions", ()) if c not in shared][:BLOCK_CONDITIONS]


def _titled_panels(rows, numbers, merges, blocks):
    """一整块里的几个并排面板。标题跨过各自的列或各有可验证的测量布局，列名相同，分隔列从头空到尾。"""
    data = [b for b in blocks if b["data"]]
    if len(data) != 1:
        return None
    parent = data[0]
    left, top, right, end = adf.region_bounds(parent["range"])
    # 标题之上可以有图号。只有两个位置需要检查，不在数据中间找切口。
    if merges:
        for title in (top, top + 1):
            spans = sorted((a, b) for n, a, b in merges if n == title and a <= right and b >= left)
            if spans:
                break
    else:
        # 没有合并标题时，只有空列还不够。每一组都要独立满足量名、单位和错开采样的证据。
        if not numbers or (top, end) != (numbers[0], numbers[-1]):
            return None
        title = top
        spans = [(a, b - 1) for a, b in adf.same_spans(rows) or ()]
        if not all(
            b - a == 2 and adf.sparse_series([r[a : b + 1] for r in rows], numbers)
            for a, b in spans
        ):
            return None
    if (
        not 2 <= len(spans) <= BLOCK_READINGS
        or spans[0][0] != left
        or spans[-1][1] != right
        or not 2 <= spans[0][1] - left + 1 <= READING_COLUMNS
        or len({b - a for a, b in spans}) != 1
        or any(b + 1 >= c for (_, b), (c, _) in zip(spans, spans[1:]))
        or end - title < SIDE_MIN_ROWS + 1
    ):
        return None
    table = {n: row for n, row in zip(numbers, rows) if top <= n <= end}
    if len(table) != end - top + 1 or any(len(row) <= right for row in table.values()):
        return None
    for n, a, b in merges:
        if top <= n <= end and a <= right and b >= left:
            if not any(x <= a <= b <= y for x, y in spans):
                return None
    for (_, b), (c, _) in zip(spans, spans[1:]):
        if any(v.strip() for row in table.values() for v in row[b + 1 : c]):
            return None
    parts = []
    titles = set()
    for a, b in spans:
        name = table[title][a].strip()
        if (
            adf.parse_cell(name)[0] != "text"
            or name in titles
            or any(adf.parse_cell(c)[0] != "text" for c in table[title + 1][a : b + 1] if c.strip())
            or any(c.strip() for c in table[title][a + 1 : b + 1])
            or (
                top != title
                and (
                    not _FIGURE_LABEL.match(table[top][a].strip())
                    or any(c.strip() for c in table[top][a + 1 : b + 1])
                )
            )
        ):
            return None
        titles.add(name)
        parts.append(
            {
                "range": _span(top, a, end, b),
                "data": True,
                "first_row": [_cell(table[top][a])],
            }
        )
    return parent, parts, title + 1, spans[0][1] - left + 1


def _read_panels(book, sheet, path, blocks, module, pick, split):
    """每一块都要能单独重读，列名、宽度、行数互相印证。任何一块不合，保留原来的矩形。"""
    if split:
        parent, parts, header, width = split
        _block_readings(book, sheet, path, parts, module, pick)
        first = parts[0].get("reading")
        if (
            first
            and first["header_row"] == header
            and first["rows"] >= SIDE_MIN_ROWS
            and len(first["columns"]) == width
            and not _numbers_as_names(first["columns"])
            and all(
                "reading" in part
                and all(part["reading"][k] == first[k] for k in ("columns", "rows", "header_row"))
                for part in parts[1:]
            )
        ):
            i = blocks.index(parent)
            blocks[i : i + 1] = parts
            return
    _block_readings(book, sheet, path, blocks, module, pick)


def _interleaved_ranges(rows, numbers, merges, blocks):
    """只有上方合并标题的宽度与交错的两组原值完全一致时，才把零散的短行合读为一个可选区。"""
    if not 10 <= len(rows) <= 5004 or not 1 <= len(merges) <= PICK_BLOCKS:
        return
    cells = dict(zip(numbers, rows))
    if len(cells) != len(rows) or len(set(merges)) != len(merges):
        return
    labels = {}
    added = []
    for n, left, right in merges:
        if (
            n not in cells
            or not 0 <= left < right < len(cells[n])
            or right - left >= READING_COLUMNS
        ):
            continue
        heading = cells[n][left].strip()
        if (
            not heading
            or len(heading) > 500
            or adf.parse_cell(heading)[0] != "text"
            or any(c.strip() for c in cells[n][left + 1 : right + 1])
        ):
            continue
        data = [
            (i, row[left : right + 1])
            for i, row in cells.items()
            if i > n and any(c.strip() for c in row[left : right + 1])
        ]
        if not data or data[0][0] - n not in (1, 2):
            continue
        start, end = data[0][0], data[-1][0]
        if any(
            n <= m <= end and j <= right and k >= left and (m, j, k) != (n, left, right)
            for m, j, k in merges
        ):
            continue
        area = _span(start, left, end, right)
        short = re.match(r"(?i)(?:Source data of )?(Figure\s+\d+[A-Za-z]?)(?:[. :]|$)", heading)
        title = _cell(short[1] if short else heading)
        if any(b["range"] == area for b in blocks):
            labels[area] = title
            continue
        if not adf.interleaved_series([row for _, row in data], [i for i, _ in data], left):
            continue
        if any(
            (left and row[left - 1].strip()) or any(c.strip() for c in row[right + 1 : right + 2])
            for i, row in cells.items()
            if start <= i <= end
        ):
            continue
        added.append(
            {
                "range": area,
                "title": title,
                "first_row": [_cell(c) for c in data[0][1][:BLOCK_NAMES]],
                "data": True,
            }
        )
    if added and len(added) + sum(b["data"] for b in blocks) <= PICK_BLOCKS:
        for b in blocks:
            if b["range"] in labels:
                b["title"] = labels[b["range"]]
        blocks.extend(added)


def _captioned_ranges(rows, numbers, blocks, *, pick):
    """同一行起、同一行落款的平行参照组。扩展短块时保留原来的精确范围。"""
    if not 4 <= len(rows) <= 2000 or not 2 <= len(blocks) <= PICK_BLOCKS:
        return
    by_line = {}
    cells = dict(zip(numbers, rows))
    for block in blocks:
        left, top, right, end = adf.region_bounds(block["range"])
        if right - left not in (1, 2) or not 2 <= end - top <= 101:
            continue
        for last in (end, end + 2, end + 3):
            if last not in cells:
                continue
            area = _span(top, left, last, right)
            cut, ns, _ = adf.picked_cells(numbers, rows, (), area)
            if len(ns) < 4 or ns[-1] != last or ns[0] != top or (last != end and ns[-2] != end):
                continue
            found = adf.captioned_groups(cut, ns, selected=True)
            if not found:
                continue
            names, _, source, (caption,) = found
            header = source[0] - 1
            panel = cells[header][left].strip() if right - left == 2 else ""
            by_line.setdefault((header, last, *names), []).append(
                (left, right, area, block, panel, caption)
            )
            break

    for (header, last, *_), matches in by_line.items():
        anchors = {caption for _, _, area, b, _, caption in matches if area == b["range"]}
        if len(matches) < 2 or not anchors:
            continue
        # 图号只写在每排第一块时，必须至少两排的指标名和顺序完全一致，且列间没有第三组内容。
        order = sorted(matches, key=lambda m: m[0])
        groups = []
        for *_, panel, caption in order:
            if panel:
                groups.append([])
            if groups:
                groups[-1].append((panel, caption))
        labels = [g[0][0] for g in groups]
        repeated = (
            bool(order[0][4])
            and len(set(labels)) == len(labels) >= 2
            and len(groups[0]) >= 2
            and len({tuple(v for _, v in g) for g in groups}) == 1
            and len({v for _, v in groups[0]}) == len(groups[0])
            and all(
                left > right + 1
                and all(
                    not any(c.strip() for c in row[right + 1 : left])
                    for n, row in cells.items()
                    if header <= n <= last
                )
                for (_, right, *_), (left, *_) in zip(order, order[1:])
            )
        )
        current = ""
        for _, _, area, block, panel, caption in order:
            if panel:
                current = panel
            if area != block["range"]:
                # 不能仅凭两个短块靠得近就认尾注。另一块须有同一指标紧跟在数据后面。
                if caption not in anchors or sum(bool(b["data"]) for b in blocks) >= PICK_BLOCKS:
                    continue
                index = blocks.index(block) if pick else len(blocks)
                block = {"range": area, "data": True, "first_row": block["first_row"]}
                blocks.insert(index, block)
            prefix = current if repeated else panel
            block["title"] = f"{prefix} · {caption}" if prefix else caption


def _cited_ranges(rows, numbers, blocks):
    """沿完全空白的列找并排的引用表。只用本段的量名、单位和两处以上的来源，不借邻表列名。"""
    if not 12 <= len(rows) <= 5000:
        return {}
    width = max(map(len, rows))
    if width > 64:
        return {}
    parts = []
    start = None
    used = {j for row in rows for j, v in enumerate(row) if v.strip()}
    for j in range(width + 1):
        if j in used:
            if start is None:
                start = j
        elif start is not None:
            if 3 <= j - start <= 4:
                parts.append((start, j - 1))
            start = None
    spans = []
    for left, right in parts:
        cut = [
            (n, row[left : right + 1])
            for n, row in zip(numbers, rows)
            if any(c.strip() for c in row[left : right + 1])
        ]
        for i in range(min(len(cut) - 11, 3)):
            ids = [n for n, _ in cut[i:]]
            found = adf.cited_pairs([r for _, r in cut[i:]], ids)
            if found:
                spans.append((left, ids[0], right, ids[-1], ids[2], found[-1][0]))
                break
    if not spans:
        return {}
    additions = {}
    for b in blocks:
        if not b["data"]:
            continue
        left, first, right, last = adf.region_bounds(b["range"])
        hits = [
            (j, k, h)
            for j, x, k, y, h, _ in spans
            if x <= first <= last <= y and j <= right and left <= k
        ]
        # 保留自带列名的一段。横跨几个面板时，不能遮住中间没有认出来的另一张表。
        if not hits or hits[0][0] != left or hits[-1][1] != right:
            continue
        covered = {c for j, k, _ in hits for c in range(j, k + 1)}
        if any(c in used and c not in covered for c in range(left, right + 1)):
            continue
        if len(hits) > 1 or first > hits[0][2]:
            b["data"] = False
    panels = []
    for j, a, k, z, _, title in spans:
        name = _span(a, j, z, k)
        if any(b["range"] == name for b in blocks):
            continue
        panels.append({"range": name, "first_row": [_cell(title)], "data": True})
        additions[name] = _cell(title)
    blocks[:0] = panels
    return additions


def _treatment_range(rows, numbers, blocks):
    """同列的多个条件表另给合读入口。保留原来的逐段选择，不包括上方的仪器参数。"""
    spans = [adf.region_bounds(b["range"]) for b in blocks if b["data"]]
    if not 2 <= len(spans) <= BLOCK_READINGS - 1:
        return None
    left, top, right, _ = spans[0]
    end = spans[-1][3]
    if (
        not 6 <= right - left + 1 <= READING_COLUMNS
        or end - top > 5000
        or any(j != left or k != right for j, _, k, _ in spans)
        or any(not 2 <= y[1] - x[3] <= 3 for x, y in zip(spans, spans[1:]))
    ):
        return None
    ns = [n for n in numbers if top <= n <= end]
    if len(ns) != sum(b - a + 1 for _, a, _, b in spans):
        return None
    table = [r[left : right + 1] for n, r in zip(numbers, rows) if top <= n <= end]
    result = adf.treatment_rows(table, ns, selected=True)
    if not result or len(result[2]) != len(ns) - len(spans):
        return None
    return {
        "range": _span(top, left, end, right),
        "first_row": [_cell(c) for c in table[0][:BLOCK_NAMES]],
        "data": True,
        "title": _cell(result[-1][0]),
    }


def _summary_ranges(rows, numbers):
    """并排统计报告没有单独的数值格。只标出能完整读取的描述统计段，不把下方的检验当观测。"""
    if len(rows) > 2000 or not rows or len(rows[0]) > 64:
        return []
    found = []
    for i, row in enumerate(rows):
        for left, cell in enumerate(row[:-1]):
            if not cell.strip() or not row[left + 1].strip().casefold().startswith(
                "statistical results"
            ):
                continue
            right = left + 1
            while right + 1 < len(row) and row[right + 1].strip().casefold().startswith(
                "statistical results"
            ):
                right += 1
            end = i + 1
            while end < len(rows) and any("±" in v for v in rows[end][left : right + 1]):
                end += 1
            section = [r[left : right + 1] for r in rows[i:end]]
            if not adf.reported_means(section, numbers[i:end]):
                continue
            title = (
                i - 1
                if i
                and _FIGURE_LABEL.match(rows[i - 1][left].strip())
                and not any(rows[i - 1][left + 1 : right + 1])
                else i
            )
            found.append((numbers[title], left, numbers[end - 1], right, True))
    return found


def _profile_ranges(found, rows):
    """同列、多段记录需要相同的测量布局，保留段界。只在列名和各段数值都能相互印证时给出合读区域。"""
    blocks = {}
    for a, j, b, k, data in found:
        if data and 6 <= k - j + 1 <= 14:
            blocks.setdefault((j, k), []).append((a, b))
    ranges = []
    for (j, k), spans in blocks.items():
        if not 2 <= len(spans) <= 6:
            continue
        if any(not 2 <= c - b <= 3 for (_, b), (c, _) in zip(spans, spans[1:])):
            continue
        a = spans[0][0]
        end = spans[-1][1]
        if end - a > 10000:
            continue
        ns = [n for n in range(a, end + 1) if any(rows.get(n, [])[j : k + 1])]
        table = [rows[n][j : k + 1] for n in ns]
        if table and (adf.sample_profiles(table, ns) or adf.kinetic_sections(table, ns)):
            ranges.append((a, j, end, k, True))
    return ranges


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
    if sheet_info and not merges and fetch is None:
        found = _profile_ranges(found, by_row) + found
    if sheet_info and not merges and not any(b[4] for b in found):
        reported = _summary_ranges(rows, numbers)
        if reported:
            found = [
                b
                for b in found
                if not any(
                    b[0] <= r[0] and b[1] <= r[1] and b[2] >= r[2] and b[3] >= r[3]
                    for r in reported
                )
            ] + reported
    for b0, b1, b2, b3, is_data in found:
        if any(
            (a0, a1, a2, a3) != (b0, b1, b2, b3) and a0 <= b0 and a1 <= b1 and b2 <= a2 and b3 <= a3
            for a0, a1, a2, a3, _d in found
        ):
            continue  # 整块落在另一块里面：是那张表里被空格子隔开的一段，不是另一张表
        if is_data and sheet_info and b2 - b0 == 2 and 2 <= b3 - b1 <= 12:
            if adf.sample_totals([by_row.get(n, [])[b1 : b3 + 1] for n in range(b0, b2 + 1)]):
                is_data = False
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
    pick: bool = False,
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
                    cited = _cited_ranges(rows, numbers, out["blocks"]) if not merges else {}
                    if (
                        not merges
                        and not cited
                        and (joined := _treatment_range(rows, numbers, out["blocks"]))
                    ):
                        out["blocks"].append(joined)
                    if merges:
                        _interleaved_ranges(rows, numbers, merges, out["blocks"])
                    if not merges and not cited:
                        _captioned_ranges(rows, numbers, out["blocks"], pick=pick)
                    split = _titled_panels(rows, numbers, merges, out["blocks"])
                    _read_panels(one, info.name, p, out["blocks"], module, pick, split)
                    if pick and cited:
                        for block in out["blocks"]:
                            if block["range"] in cited and "reading" in block:
                                block["labels"] = [cited[block["range"]]]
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


def _numbers_as_names(columns: list[str]) -> bool:
    """这一块没有自己的列名，第一行数据被当成了列名：列名里有带小数的数，并且第一格是日期、几个数没有顺序、或大半带四位以上小数。
    写出来的剂量 / 年份（`0 | 0.1 | 1 | 10`、`2019 | 2020`）有顺序、位数少，不算。"""
    nums = [(c.strip(), v) for c in columns if (v := adf.parse_cell(c)[1]) is not None]
    if all(c.isdigit() for c, _v in nums):
        return False
    vals = [v for _c, v in nums]
    long = sum(1 for c, _v in nums if re.search(r"\.\d{4}", c))
    return (
        re.match(r"\d{4}-\d{2}-\d{2}", columns[0].strip()) is not None
        or vals not in (sorted(vals), sorted(vals, reverse=True))
        or long * 2 > len(columns)
    )


def _side_tables(path: Path, sheet: str) -> list[dict]:
    """整张读得成、其实并排放着几张表（ADR 0247 修订 2026-12-24）：空列隔开的每一段都以**同名、排好序的数值列**开头（各有各的 `Time (h)`），后面还有别的列。

    `mean | sd |（空）| mean | sd` 这类一张表里的几组不算：开头那列没有顺序，或名字本身是统计量。每一段都要单独读得成，否则 = 空（照旧读整张）。"""
    with _open(path) as book:
        one = _OneRead(book)
        try:
            s = adf._summarize_book(one, sheet, parse=adf.parse_cell)
        except adf.DataSourceError:
            return []
        if not s.header_layers or not s.header_layers[2] or s.region is not None:
            return []
        depth, _names, drop = s.header_layers
        table = [
            (n, r)
            for n, r in zip(book.row_numbers, one.read(sheet, percent_cell=adf.NumberCell))
            if n >= s.header_line and any(c.strip() for c in r)
        ]
        width = max(len(r) for _n, r in table)
        segs: list[list[int]] = [[]]
        for j in range(width):
            if j not in drop:
                segs[-1].append(j)
            elif segs[-1]:
                segs.append([])

        def cell(r, j):
            return r[j].strip() if j < len(r) else ""

        # 下面没有数据的列（图号单独占一列：`Fig.4d`）不算哪张表的列
        segs = [[j for j in g if any(cell(r, j) for _n, r in table[depth:])] for g in segs]
        segs = [g for g in segs if g]
        if len(segs) < 2 or any(len(g) < 2 for g in segs):
            return []

        leaf = {cell(table[depth - 1][1], g[0]).casefold() for g in segs}
        if (
            len(leaf) != 1
            or not (name := leaf.pop())
            or adf._stat_name(name)
            or name in adf._MEAN_WORDS
        ):
            return []
        out = []
        for g in segs:
            axis = [adf.parse_cell(v)[1] for _n, r in table[depth:] if (v := cell(r, g[0]))]
            if len(axis) < SIDE_MIN_ROWS or None in axis or len(set(axis)) < SIDE_MIN_ROWS:
                return []
            if axis not in (sorted(axis), sorted(axis, reverse=True)):
                return []
            last = max(n for n, r in table if any(cell(r, j) for j in g))
            region = _span(s.header_line, g[0], last, g[-1])
            got = _reading(path, sheet, None, one, region)
            if not got["ok"]:
                return []
            top = [c for j in g if (c := cell(table[0][1], j))] if depth > 1 else []
            if (
                len(top) != 1
            ):  # 没有自己的标题：横轴之外的几列量的是同一个量，就用它的名字（`Depth (µm)`）
                top = list(dict.fromkeys(cell(table[depth - 1][1], j) for j in g[1:]))
            out.append(
                {
                    "region": region,
                    "title": _cell(top[0]) if len(top) == 1 and top[0] else None,
                    "rows": got["rows"],
                    "columns": [_cell(c) for c in got["columns"]],
                    "width": len(got["columns"]) + got.get("more_columns", 0),
                }
            )
        return out


def _text_layout(path: Path) -> dict:
    """文本表的分块与每块的读法，形状同 `table_layout(pick=True)`。列数对不齐的文件整份不读，只列自己对得齐的块。"""
    with _open(path) as book:
        one = _OneRead(book)
        out = {"ok": True, "kind": "text", "sheet": None}
        out.update(_grid(one.read(), book.row_numbers, (), None, None, path, None))
        whole = {"ok": False, "code": "data_header_invalid"}
        out["reading"] = whole if book.ragged() else _reading(path, None, None, one)
        if not out["reading"]["ok"]:
            out["blocks"] = [b for b in out["blocks"] if not book.ragged(b["range"])]
            _block_readings(one, None, path, out["blocks"], None, True)
    return out


def data_blocks(path: str | Path, sheet: str | None = None) -> list[dict]:
    """整张工作表读不成、因为里面放着几块数据时：读得成的那几块 `[{region, title, rows, columns, width}]`，给用户挑（ADR 0247 修订 2026-12-23）。

    `title` 是列名上面单独成行的字（`Figure 6E · 5 min`），没有 = None；`columns` 是列名（最多 `READING_COLUMNS` 个）、`width` 是实际列数。文本表同样（`adf.TextBook`）。整张读得成、只有一块数据、读不了 = 空。"""
    try:
        if adf.table_kind(Path(path)) == "xlsx":
            lay = table_layout(path, sheet, pick=True)
        else:
            lay = _text_layout(Path(path))
    except (LayoutError, adf.DataSourceError, xlsxread.XlsxError):
        return []
    if not lay.get("ok"):
        return []
    if lay["reading"]["ok"]:
        return _side_tables(Path(path), lay["sheet"])
    if lay["reading"].get("code") != "data_header_invalid":
        return []
    found = [b for b in lay["blocks"] if b["data"]]
    if len(found) < 2:
        return []
    out = []
    for b in found:
        got = b.get("reading")
        if not got or _numbers_as_names(got["columns"]):
            continue
        out.append(
            {
                "region": b["range"],
                "title": " · ".join([*b["labels"], *_telling(found, b)]) or None,
                "rows": got["rows"],
                "columns": [_cell(c) for c in got["columns"]],
                "width": len(got["columns"]) + got.get("more_columns", 0),
            }
        )
    return out


def titled_header(path: str | Path, sheet: str | None, region: str) -> int | None:
    """点名的一块只有一列、第一格是图号时，列名所在的行号（`_titled_column`）；其余 None = 按常规找表头。"""
    try:
        with _open(Path(path)) as book:
            got = _titled_column(_OneRead(book), book.resolve(sheet).name, region)
    except (xlsxread.XlsxError, adf.DataSourceError):
        return None
    return got[0] if got else None
