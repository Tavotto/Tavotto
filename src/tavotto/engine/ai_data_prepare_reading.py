"""整理 agent 只交「读哪一块」、不写脚本（ADR 0249 第 3 期）：`finish(reading={sheet, region, header_row})` → Tavotto 写的 `prepare.py`。

表本身已经整齐、只是不知道该读哪一块时用。脚本由固定模板生成：读表那一句与规则读表生成的画图脚本是同一个 `_xlsx_reader_expr`，读出来的表原样写成 CSV。
之后的试跑、检查、暂存、采用与模型自己写的脚本**是同一条路**，契约不变（ADR 0215）。只认 XLSX：文本表没有「块」。
"""

from __future__ import annotations

from dataclasses import dataclass
from types import SimpleNamespace

from . import ai_data_figure as adf, ai_data_template

READING_KEYS = frozenset({"sheet", "region", "header_row"})
_SHEET_MAX = 255

_TEMPLATE = """\
import csv
import json
import sys

from {module} import {names}

SHEET = {sheet!r}

header, rows = {reader}
with open(sys.argv[2], "w", encoding="utf-8", newline="") as fh:
    out = csv.writer(fh, lineterminator="\\n")
    out.writerow(header)
{units}    out.writerows(rows)
print(json.dumps({{"rows_in": len(rows), "rows_out": len(rows), "dropped": []}}))
"""


class ReadingError(ValueError):
    """读法不成立。`code` 是稳定码：`bad_arguments`（形状不对）、`reading_not_xlsx`，或规则读表的码（`data_header_invalid` …）。"""

    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


@dataclass(frozen=True)
class ReadingScript:
    script: str
    #: 规则读表读到的列名与行数：输出表读回来必须相同（`Checker.check` 核）
    columns: tuple[str, ...]
    rows: int


def build(path: str, reading: object, module: str) -> ReadingScript:
    """按 `reading` 用规则读表读一遍，读得成才生成脚本。`module` 是读表模块名（不带 `.py`）。只读数据文件。"""
    if not isinstance(reading, dict) or not reading or set(reading) - READING_KEYS:
        raise ReadingError("bad_arguments")
    sheet, region, row = (reading.get(k) for k in ("sheet", "region", "header_row"))
    if sheet is not None and (type(sheet) is not str or not 0 < len(sheet) <= _SHEET_MAX):
        raise ReadingError("bad_arguments")
    if region is not None and type(region) is not str:
        raise ReadingError("bad_arguments")
    if row is not None and (type(row) is not int or row < 1):
        raise ReadingError("bad_arguments")
    if adf.table_kind(path) != "xlsx":
        raise ReadingError("reading_not_xlsx")
    try:
        s = adf.inspect_data_source(path, sheet, v2=True, header_row=row, region=region)
        if s.source_region:
            s = adf.inspect_data_source(path, sheet, v2=True, region=s.source_region)
    except adf.DataSourceError as exc:
        raise ReadingError(exc.code) from None
    # reading 只负责原样取表，不能让一项出图用的分类汇总冒充受访者逐行数据。
    if s.sections:  # 逐行取表时仍由用户给出具体的表段，不追加分组列或改动排布。
        raise ReadingError("data_header_invalid")
    if s.frequency or s.spatial_grid:
        raise ReadingError("data_too_wide")
    # 单位行（`min | a.u.`）读表时切掉了：写回第二行，出图读这份 CSV 时按同一套规则认出来，单位不丢
    cells = [s.col_units.get(c, "") for c in s.columns]
    units = f"    out.writerow({cells!r})\n" if s.units_row else ""
    script = _TEMPLATE.format(
        module=module,
        sheet=s.sheet,
        names=", ".join(
            [
                *(["clock_table"] if s.clock_mode else []),
                *(["drop_stat_rows"] if s.stat_column is not None else []),
                *(["fill_groups"] if s.fill_down else []),
                "read_xlsx",
            ]
        ),
        reader=ai_data_template._xlsx_reader_expr(
            SimpleNamespace(summary=s), "sys.argv[1]", "SHEET"
        ),
        units=units,
    )
    rows = s.row_count if s.row_count is not None else len(s.rows)
    return ReadingScript(script, tuple(s.columns), rows)
