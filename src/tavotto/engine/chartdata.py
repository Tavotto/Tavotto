"""绑定用的表格/CSV 数据入口（ADR 0182，SG06）——类型化错误，绝不静默填零。

普通用户带进来的数据是 CSV 或粘贴的表格。这里只做**解析与定位**：每个
问题（非数值、缺失值、日期列、千分位、列长不齐）都带行列地址，让确认
预览能指到具体格子；解析成功的产品是纯 `float` 列，NaN 记缺失、Infinity
记非有限（与 chartmodel 的读入闸同口径）。单元格判据的唯一出处是
`ai_data_figure.parse_cell` / `parse_date`；本模块只保留分隔符探测、引号
表头、格子地址与诊断探针。
"""

from __future__ import annotations

import csv
import io
import math
import re

from .ai_data_figure import MAX_COLUMNS, SMALL_ROWS, parse_cell, parse_date
from .chartfields import MAX_JSON_NODES

#: 图表数据仍是 10 万行：0178 的大表上限（流式读）不适用于这里的整份解析
MAX_ROWS = SMALL_ROWS

#: 数据问题的稳定码（前端文案落地时同步 errors.json）。
ISSUE_CODES = (
    "data_not_numeric",  # 该格不是数（含日期/文字列）
    "data_missing",  # 该格为空或 NaN
    "data_non_finite",  # 该格是 Infinity 或溢出成非有限数的字面量
    "data_thousands_separator",  # 千分位（1,234.5）——需要用户清理，不猜
    "data_row_length",  # 该行列数与表头不一致
    "data_header_invalid",  # 表头列名为空回退后仍重复（会静默吞掉前一列）
    "data_too_long",  # 数据行数超过 0178 的上限
    "data_too_wide",  # 列数超过 0178 的上限
)

_DELIMITERS = ("\t", ";", ",")
_DATE_HINT = re.compile(r"^\d{4}[-/]\d{1,2}([-/]\d{1,2})?$|^\d{1,2}/\d{1,2}/\d{2,4}$")


def _table_delimiter(text: str) -> str:
    """优先按表头选一次；平票时用前几条记录的宽度一致性定，不逐行重新选择。"""
    widths = {}
    uniform = {}
    for delimiter in _DELIMITERS:
        rows = []
        clean = True
        try:
            reader = csv.reader(io.StringIO(text, newline=""), delimiter=delimiter, strict=True)
            for index, row in enumerate(reader):
                rows.append(len(row))
                if index >= 7:
                    break
        except csv.Error:
            # 表头之后才炸的候选不是这张表的方言；仍保留表头宽度参与平票。
            clean = False
        if not rows:
            continue
        widths[delimiter] = rows[0]
        uniform[delimiter] = clean and len(set(rows)) == 1
    highest = max(widths.values(), default=0)
    candidates = [delimiter for delimiter, width in widths.items() if width == highest]
    if highest > 1 and len(candidates) == 1:
        return candidates[0]
    if highest > 1:
        # 表头引号里可以合法出现其他分隔符，宽度会平票；正确方言的整段记录宽度一致。
        steady = [delimiter for delimiter in candidates if uniform[delimiter]]
        if len(steady) == 1:
            return steady[0]
        candidates = steady or candidates
    if highest > 1 or len(widths) < len(_DELIMITERS):
        # 仍无法区分时交给标准库方言探测；候选只来自表头宽度平票集。
        options = "".join(candidates if highest > 1 else _DELIMITERS)
        for sample in (text, io.StringIO(text, newline="").readline()):
            try:
                return csv.Sniffer().sniff(sample, delimiters=options).delimiter
            except csv.Error:
                continue
    return candidates[0] if candidates else _DELIMITERS[0]


def _header_names(values: list[str], record: str) -> list[str]:
    """未引用表头沿用旧的去外围空白；引用表头保留精确列名。

    值已经由 csv.reader 解析，按它们的编码长度定位外层引号；这里不再拆分
    或反转义记录。默认 CSV 的字段内引号每个双写一次，故编码长度可直接求得。
    """
    offset = 0
    names = []
    for value in values:
        if record[offset : offset + 1] == '"':
            names.append(value)
            offset += len(value) + value.count('"') + 2
        else:
            names.append(value.strip())
            offset += len(value)
        offset += 1  # 下一个字段前恰有一个已由 csv.reader 验证过的分隔符。
    return names


def _text_issue(raw: str, row: int, col: int, column: str | None = None) -> dict:
    """`parse_cell` 判 `text` 之后的诊断；顺序固定，不复制数值正则。

    日期提示优先；`float()` 能认下的 Infinity/溢出记 `data_non_finite`；
    去千分位后能解析的记 `data_thousands_separator`；其余是
    `data_not_numeric`。表列带 `column`，网格不带。
    """
    text = raw.strip()
    issue = {"row": row, "col": col, **({"column": column} if column is not None else {})}
    if parse_date(text) is not None or _DATE_HINT.fullmatch(text):
        detail = (
            f"column {column!r}: date-like value needs conversion"
            if column is not None
            else f"grid cell {raw!r}"
        )
        return {**issue, "code": "data_not_numeric", "detail": detail}
    try:
        probe = float(text)
    except ValueError:
        probe = None
    if probe is not None and math.isinf(probe):
        detail = f"column {column!r}" if column is not None else f"grid cell {raw!r}"
        return {**issue, "code": "data_non_finite", "detail": detail}
    if "," in text:
        try:
            float(text.replace(",", ""))
        except ValueError:
            pass
        else:
            detail = f"column {column!r}: {raw!r}" if column is not None else f"grid cell {raw!r}"
            return {**issue, "code": "data_thousands_separator", "detail": detail}
    detail = f"column {column!r}: {raw!r}" if column is not None else f"grid cell {raw!r}"
    return {**issue, "code": "data_not_numeric", "detail": detail}


def _table_records(
    text: str, *, sparse_columns=None, bound_width=None
) -> tuple[list[str], list[tuple[int, list[str]]], list[dict]]:
    """Read delimited records once through the shared header and shape rules."""
    stream = io.StringIO(text, newline="")
    reader = csv.reader(stream, delimiter=_table_delimiter(text), strict=True)
    header: list[str] | None = None
    header_names: list[str] = []
    rows: list[tuple[int, list[str]]] = []
    issues: list[dict] = []
    data_rows = 0
    while True:
        start_row, start_offset = reader.line_num + 1, stream.tell()
        try:
            cells = next(reader)
        except StopIteration:
            break
        except csv.Error as exc:
            issues.append(
                {
                    "code": "data_row_length",
                    "row": start_row,
                    "col": 1,
                    "detail": f"invalid delimited record: {exc}",
                }
            )
            break  # 引号破损时无法证明后续物理行是新记录，不猜测恢复点。
        record = text[start_offset : stream.tell()]
        if header is None:
            header = _header_names(cells or [""], record)
            # An imported chart may already bind more columns than a new
            # table can introduce. Preserve that exact width and cell budget.
            if len(header) > MAX_COLUMNS and (
                len(header) != bound_width or len(header) > MAX_JSON_NODES
            ):
                return (
                    [],
                    [],
                    [
                        {
                            "code": "data_too_wide",
                            "row": 1,
                            "col": 1,
                            "detail": f"table has {len(header)} columns (max {MAX_COLUMNS})",
                        }
                    ],
                )
            header_names = [name or f"col{i + 1}" for i, name in enumerate(header)]
            seen: set[str] = set()
            for i, col_name in enumerate(header_names):
                if col_name in seen:
                    return (
                        [],
                        [],
                        [
                            {
                                "code": "data_header_invalid",
                                "row": 1,
                                "col": i + 1,
                                "detail": f"duplicate column name {col_name!r}",
                            }
                        ],
                    )
                seen.add(col_name)
            continue
        if not record.strip():
            if not sparse_columns:
                continue
            if (
                len(header) == 1
                and not cells
                and data_rows < sparse_columns.get(header_names[0], 0)
            ):
                cells = [""]
            elif len(cells) != len(header):
                continue
        data_rows += 1
        if data_rows > MAX_ROWS or data_rows * len(header) > MAX_ROWS * MAX_COLUMNS:
            return (
                [],
                [],
                [
                    {
                        "code": "data_too_long",
                        "row": 1,
                        "col": 1,
                        "detail": f"table exceeds the {MAX_ROWS} row or {MAX_ROWS * MAX_COLUMNS} cell limit",
                    }
                ],
            )
        if len(cells) != len(header):
            issues.append(
                {
                    "code": "data_row_length",
                    "row": start_row,
                    "col": len(cells) + 1,
                    "detail": f"expected {len(header)} cells, got {len(cells)}",
                }
            )
            continue
        rows.append((start_row, cells))
    return header_names, rows, issues


def table_summary(text: str, *, bound_width=None) -> dict:
    """Exact column keys and row count for choosing axes before binding."""
    names, rows, issues = (
        _table_records(text, bound_width=bound_width) if text.strip() else ([], [], [])
    )
    return {"columns": names, "rows": len(rows), "issue": issues[0] if issues else None}


def parse_table(
    text: str,
    *,
    trim_column_padding: bool = False,
    bound_width=None,
    literal_columns=(),
    sparse_columns=None,
    mixed_columns=None,
) -> dict:
    """解析表格文本 → ``{"columns": {...}, "issues": [...]}``。

    列名取第一个 CSV 记录；分隔符只按表头引号外的候选定一次。
    引号、双写引号和跨行单元格由标准库解析；格地址使用记录的物理起始行。
    显式声明的稀疏数值列保留空格位，其余 columns 只含全数值的列；含问题的列缺席并记 issues。
    新表遵守 0178 的列/行上限，已绑定的宽表可按原列数回读。超过预算时整表拒绝。
    """
    if not text.strip():
        return {
            "columns": {},
            "issues": [{"code": "data_missing", "row": 1, "col": 1, "detail": "empty table"}],
        }

    header_names, rows, issues = _table_records(
        text, sparse_columns=sparse_columns, bound_width=bound_width
    )

    columns: dict[str, list[float | str]] = {}
    text_columns: dict[str, list[str]] = {}
    for c, col_name in enumerate(header_names):
        values: list[float | str] = []
        texts: list[str] = []
        text_ok = True
        column_issues: list[dict] = []
        end = len(rows)
        if trim_column_padding:
            minimum = (sparse_columns or {}).get(col_name, 0)
            while end > minimum:
                last = rows[end - 1][1][c]
                if last and (col_name in literal_columns or last.strip()):
                    break
                end -= 1
        if mixed_columns and col_name in mixed_columns:
            source = mixed_columns[col_name]
            for i, (_, cells) in enumerate(rows[:end]):
                raw = cells[c]
                kind, number = parse_cell(raw)
                if i < len(source) and isinstance(source[i], str):
                    values.append(raw)
                elif kind == "numeric" and "," not in raw:
                    values.append(float(number))
                else:
                    values.append(raw)
            columns[col_name] = values
            continue
        if col_name in literal_columns:
            texts = [cells[c] for _, cells in rows[:end]]
            for r, cells in rows[:end]:
                if not cells[c]:
                    issues.append(
                        {
                            "code": "data_missing",
                            "row": r,
                            "col": c + 1,
                            "column": col_name,
                            "detail": "empty category",
                        }
                    )
            text_columns[col_name] = texts
            continue
        for r, cells in rows[:end]:
            raw = cells[c]
            kind, value = parse_cell(raw)
            if kind == "empty" and sparse_columns and col_name in sparse_columns:
                values.append("")
                continue
            if kind in ("empty", "nan"):
                column_issues.append(
                    {
                        "code": "data_missing",
                        "row": r,
                        "col": c + 1,
                        "column": col_name,
                        "detail": f"column {col_name!r}",
                    }
                )
                text_ok = False
                continue
            if kind == "numeric":
                if "," in raw:
                    # 0178 的 parse_cell 把合法千分位当数值；chartdata 的合同仍是
                    # 「报告、不猜」，所以含逗号的数值格回落到 _text_issue
                    # （data_thousands_separator），不把值收进数值列。
                    texts.append(raw)
                    column_issues.append(_text_issue(raw, r, c + 1, col_name))
                    continue
                values.append(float(value))
                texts.append(raw)
                continue
            texts.append(raw)  # 非数值格：数值列的 issue；文本列候选同步积累
            issue = _text_issue(raw, r, c + 1, col_name)
            column_issues.append(issue)
            if issue["code"] == "data_non_finite":
                text_ok = False
        if not column_issues:
            columns[col_name] = values
        else:
            issues.extend(column_issues)
            # 无缺失、全非空的文本列保留（类别/标签的**显式指认**来源，绝不自动当数值）
            if text_ok and texts and all(t for t in texts):
                text_columns[col_name] = texts
    return {"columns": columns, "text_columns": text_columns, "issues": issues}


def parse_grid(text: str, *, allow_missing=False) -> dict:
    """解析数值矩阵（空白/逗号分隔，无表头）→ ``{"values": [[...]], "issues": []}``。

    网格数据（热图/标量场）不带类别表头；任何非数值格都是带行列地址的问题，
    绝不静默填零。NaN 记缺失、Infinity/溢出记非有限；逗号分隔的空字段是
    缺失格（`1,,3` 的第二列），不能当分隔符吞掉；纯空白分隔时空格折叠。
    allow_missing 模式保留 NA 及制表符或逗号分隔的空字段。
    超过 0178 的列/行上限时整表拒绝。
    """
    values: list[list[float | None]] = []
    issues: list[dict] = []
    lines = text.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    width = None
    data_rows = 0
    for r, line in enumerate(lines, start=1):
        if not line.strip() and not (allow_missing and "\t" in line):
            continue
        data_rows += 1
        if data_rows > MAX_ROWS:
            return {
                "values": [],
                "issues": [
                    {
                        "code": "data_too_long",
                        "row": 1,
                        "col": 1,
                        "detail": f"grid has more than {MAX_ROWS} rows",
                    }
                ],
            }
        raw_line = line.strip()
        if allow_missing and "\t" in line and "," not in line:
            cells = [cell.strip() for cell in line.split("\t")]
        elif "," in raw_line:
            # 逗号是显式列分隔：空字段 = 缺失格，保留给 parse_cell 记 data_missing。
            cells = [c.strip() for c in raw_line.split(",")]
        else:
            cells = [c for c in re.split(r"\s+", raw_line) if c != ""]
        if width is None:
            width = len(cells)
            if width > MAX_COLUMNS:
                return {
                    "values": [],
                    "issues": [
                        {
                            "code": "data_too_wide",
                            "row": 1,
                            "col": 1,
                            "detail": f"grid has {width} columns (max {MAX_COLUMNS})",
                        }
                    ],
                }
        elif len(cells) != width:
            issues.append(
                {
                    "code": "data_row_length",
                    "row": r,
                    "col": len(cells) + 1,
                    "detail": f"expected {width} cells, got {len(cells)}",
                }
            )
            continue
        row: list[float | None] = []
        for c, raw in enumerate(cells, start=1):
            kind, value = parse_cell(raw)
            if allow_missing and (kind == "empty" or raw.upper() == "NA"):
                row.append(None)
            elif kind in ("empty", "nan"):
                issues.append(
                    {"code": "data_missing", "row": r, "col": c, "detail": f"grid cell {raw!r}"}
                )
            elif kind == "numeric":
                row.append(float(value))
            else:
                issues.append(_text_issue(raw, r, c))
        if len(row) == len(cells):
            values.append(row)
    return {"values": values, "issues": issues}
