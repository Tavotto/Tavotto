"""数据出图 v2 的两个只读出口（ADR 0178「数据概览与来源」一节）。

纯标准库，Flask 父进程 import；**只读**：不写任何文件、不调模型、不执行任何代码、不发遥测。表里的文字与脚本里的注释都是不可信输入，
只显示、只做严格解析。

1. `overview(root, path, sheet=, header_row=)`：一个数据文件（文本表或 XLSX 的一张表）的概览——状态、行列数、每列的名字与类型、
   前 `PREVIEW_ROWS` 行单元格原文、表头行之前被跳过的说明行。**读表就是 propose 读表的那一份**（文本：`read_text_table`，
   XLSX：`inspect_data_source(v2=True)`），所以预览里看到的就是之后出图读到的那张表；`header_row` 与 propose 的 `header_rows` 同一口径。
2. `generated_from(root, script_rel)` / `annotate_generated_from`：某个脚本是不是 v2 生成的、来源是哪个数据文件（项目相对路径，XLSX 带工作表名）。
   只给路径与工作表名，不给配方、不给哈希。
"""

from __future__ import annotations

import os
import posixpath
import re
from decimal import Decimal
from pathlib import Path, PurePosixPath

from . import (
    ai_data_figure as adf,
    ai_data_layout as layout_mod,
    ai_data_propose as propose_mod,
    ai_data_template as tpl,
    datalink,
    discover,
    projectenv,
)
from .xlsxread import XlsxBook, XlsxError

#: 每个响应的上界：前多少行、每格 / 每个列名最多多少字符（超出截断加 `…`）。说明行的条数与长度上界在 `adf.LEAD_MAX_LINES` / `adf.PREVIEW_CHARS`
PREVIEW_ROWS = 20
CELL_CHARS = 80
NAME_CHARS = 200

#: 单元格 / 列名里的控制字符（含制表符与换行、C1 控制符）换成空格——它们只显示
_CONTROL = re.compile(r"[\x00-\x1f\x7f-\x9f]")


def _clip(text: str, limit: int) -> str:
    t = _CONTROL.sub(" ", text)
    return t if len(t) <= limit else t[: limit - 1] + "…"


#: XLSX 里存的浮点数文字（`0.6840000000000001`）：有小数点 / 指数、数字位 > 15 才是「浮点误差的尾巴」，整数与位数不多的原样
_FLOAT_LITERAL = re.compile(r"^[+-]?(?:\d+\.\d*|\.\d+|\d+(?=[eE]))(?:[eE][+-]?\d+)?$")


def display_number(text: str) -> str:
    """XLSX 数值格的预览文字：与 Excel 自己显示一样取 15 位有效数字（`0.6840000000000001` → `0.684`），**只给人看**，读表 / 类型 / 资格 /
    出图用的仍是原文。规则：整格是带小数点或指数的十进制字面量且有效数字 > 15 位才改（整数、位数不多的、日期 `2026-01-01`、
    `TRUE` / `#N/A` / 普通文字都原样）；改写后去掉多余的尾零；绝对值在 [1e-9, 1e15) 用普通小数写法（不出科学计数法），更大 / 更小的才用
    科学计数法（`1.5e-12`）。无法确定的原样给。"""
    if not _FLOAT_LITERAL.match(text):
        return text
    mantissa = re.split(r"[eE]", text)[0].lstrip("+-").replace(".", "").lstrip("0")
    if len(mantissa) <= 15:
        return text
    try:
        x = float(text)
    except ValueError:
        return text
    if x != x or x in (float("inf"), float("-inf")):
        return text
    sci = f"{x:.14e}"  # 15 位有效数字
    if x == 0 or 1e-9 <= abs(x) < 1e15:
        out = format(Decimal(sci), "f")
        if "." in out:
            out = out.rstrip("0").rstrip(".")
        return out
    m, _, e = sci.partition("e")
    m = m.rstrip("0").rstrip(".")
    return f"{m}e{int(e)}"


def _lines(pairs) -> list[dict]:
    return [{"line": n, "text": t} for n, t in pairs]


def _base(rel: str, status: str, code: str | None = None) -> dict:
    return {
        "path": rel,
        "sheet": None,
        "status": status,
        "code": code,
        "delimiter": None,
        "encoding": None,
        "header_row": None,
        "rows": None,
        "columns": None,
        "layout": None,
        "fields": [],
        "preview_rows": [],
        "truncated": False,
        "lead_lines": [],
        "raw_lines": [],
    }


def _fill(out: dict, summ: adf.DataSummary, *, xlsx: bool = False, outbound: bool = False) -> None:
    def clip(text: str, limit: int) -> str:  # 给 AI 的那份先遮回答选项、再截断；本机显示照原样
        return _clip(adf.mask_options(text) if outbound else text, limit)

    if outbound:
        summ = adf.outbound_summary(summ)
    out["rows"] = summ.row_count if summ.row_count is not None else len(summ.rows)
    out["columns"] = len(summ.columns)
    out["layout"] = summ.layout
    out["fields"] = [
        {
            "name": clip(name, NAME_CHARS),
            "kind": summ.per_column[name].kind,
            "numeric": summ.per_column[name].numeric,
            "text": summ.per_column[name].text_count,
            "empty": summ.per_column[name].empty,
            "nan": summ.per_column[name].nan,
            "id_like": name in summ.id_like,
        }
        for name in summ.columns
    ]
    if summ.frequency and summ.source_shape:
        out["frequency"] = {"rows": summ.source_shape[0], "columns": summ.source_shape[1]}
        if summ.source_region:
            out["frequency"]["region"] = summ.source_region
    if summ.stat_rows:  # 附着的汇总行（`Mean` / `SEM` / `n`）不绘制：说清是哪几行；没有就没有这一项
        out["stat_rows"] = [
            {"name": clip(name, NAME_CHARS), "line": line} for name, line in summ.stat_rows
        ]
    if summ.large is not None:
        out["large"] = (
            True  # 大表：前端据此在请求时带 `request_id` 显示进度（小表的响应没有这一项）
        )
    shown, more = summ.preview(0 if outbound and adf.analyte_columns(summ) else PREVIEW_ROWS)
    out["preview_rows"] = [
        {
            "line": line,
            "cells": [clip(display_number(c) if xlsx else c, CELL_CHARS) for c in row],
        }
        for line, row in shown
    ]
    out["truncated"] = more


def resolve_file(root: str | Path, path) -> tuple[str, Path]:
    """请求里的数据文件路径 → `(规范的项目相对路径, 绝对路径)`。

    不拿用户给的字符串直接拼路径：先 `normalize_rel`（字符串层）与 `projectenv.contained_path`（realpath 后钉在项目内），再让
    `discover.walk_files` 遍历项目（隐藏 / `PRUNE_DIRS` 剪枝、不进链接目录、不列链接文件、表格后缀）把数据文件列出来，只认其中**逐字相等**的那一项，
    返回的路径取自遍历结果。文件夹外、链接、隐藏项、非表格后缀都落不进来。失败抛 `DataSourceError`（`data_path_outside_project` / `data_not_found`）。"""
    if not isinstance(path, str) or len(path) > 1024:
        raise adf.DataSourceError("data_not_found")
    try:
        rel = propose_mod.normalize_rel(path)
    except ValueError:
        raise adf.DataSourceError("data_path_outside_project") from None
    if not rel:
        raise adf.DataSourceError("data_not_found")
    # 关联的外部数据文件夹（`@data/…`）：根换成关联文件夹、相对路径去掉前缀；返回的规范路径仍带前缀。其余与项目内逐字相同
    mounted = datalink.is_mounted(rel)
    got = datalink.split(root, rel)
    if got is None:  # 关联失效：与「文件不在」同一个结局（界面在清单里已经给了重新连接的入口）
        raise adf.DataSourceError("data_not_found")
    base_root, inner = got
    if projectenv.contained_path(base_root, inner) is None:
        raise adf.DataSourceError("data_path_outside_project")
    base = projectenv.contained_path(base_root, "")
    if base is None:
        raise adf.DataSourceError("data_not_found")
    found, _ = adf.walk_data_files(Path(base), scan_max=adf.PROFILE_SCAN_MAX, want=inner)
    hit = next(
        (f[0] for f in found if f[0] == inner and not Path(f[0]).name.startswith("~$")), None
    )
    if hit is None:
        raise adf.DataSourceError("data_not_found")
    if mounted:
        return f"{datalink.MOUNT}/{hit}", Path(base) / PurePosixPath(hit)
    return hit, Path(base) / PurePosixPath(hit)


def sheet_grid(file: Path, sheet: str | None) -> list[dict] | None:
    """一张工作表的原样格子 `[{line, cells}]`，给用户自己框选要画的一块（ADR 0247 修订 2026-12-25）：`line` 是工作表行号，整行为空的不给，每行尾部的空格子不给。
    读不出格子、不到两行、或一个数都没有 = None（没有可框选的）。大小由 `XlsxBook` 自己的格子预算管，这里不另设上限。"""
    try:
        with XlsxBook(file) as book:
            rows = book.read(book.resolve(sheet).index)
            lines = list(book.row_numbers)
    except (XlsxError, OSError):
        return None
    if len(rows) < 2 or not any(adf.parse_cell(c)[0] == "numeric" for r in rows for c in r):
        return None
    out = []
    for line, row in zip(lines, rows):
        cells = [_clip(display_number(c), CELL_CHARS) for c in row]
        while cells and not cells[-1].strip():
            cells.pop()
        out.append({"line": line, "cells": cells})
    return out


def overview(
    root: str | Path, path, *, sheet=None, header_row=None, region=None, outbound: bool = False
) -> dict:
    """一个数据文件（文本表或 XLSX 的一张表）的概览（形状见 ADR 0178「数据概览」）。

    `header_row`：调用方指定的「每列名字在第几行」（1 起的物理行号，与 propose 的 `header_rows` 同一判据）。工作表平时自己认表头；
    组名下面那一行数字说不准是水平还是观测时（`adf.LevelRowUnsure`）回 `unreadable` + `raw_lines`，让用户点一行再带着它重读。`sheet`：XLSX 的工作表名，缺省 = 第一张可见表。
    `region`：只读这张工作表里的一块（`"D1:H80"`，与 propose 的 `region` 同一口径）。整张表因为放着几块数据而读不成、或读得成但其实并排几张表时，
    `blocks` 是读得成的那几块（`ai_data_layout.data_blocks`），给用户挑；其余情况没有这一项。
    工作表认不出表头、又没有可挑的块时，`grid` 是整张表原样的格子（`sheet_grid`），给用户框选；框选的一块读不成时也带着它，可以重选。
    读不了不抛：`status == "unreadable"` + 稳定码；请求本身不对（路径出界 / 文件不在 / 工作表不存在 / 参数形状）抛 `DataSourceError` /
    `ProposeError`。只读，用户文件一个字节不动。"""
    if sheet is not None and (
        not isinstance(sheet, str) or not 0 < len(sheet) <= 255 or "\x00" in sheet
    ):
        raise propose_mod.ProposeError("propose_input_invalid", "sheet")
    hrow = None if header_row is None else propose_mod.parse_header_row(header_row)
    if region is not None and (not isinstance(region, str) or adf.region_bounds(region) is None):
        raise propose_mod.ProposeError("propose_input_invalid", "region")
    rel, file = resolve_file(root, path)
    # 读法的唯一出处：后缀在名单里看后缀，不在名单里按内容（`.out` / 无后缀 / 改了后缀的工作簿）
    kind = adf.table_kind(file)
    if kind == "legacy":
        return _base(rel, "unreadable", "data_excel_unsupported")
    if kind == "xlsx":
        out = _base(rel, "ok")
        try:
            titled = layout_mod.titled_header(file, sheet, region) if region else None
            summ = adf.inspect_data_source(
                file, sheet, v2=True, region=region, header_row=titled if hrow is None else hrow
            )
        except adf.LevelRowUnsure as exc:
            # 组名下面那一行数字说不准：带上原文，让用户点每列名字所在的那一行
            out.update(status="unreadable", code=exc.code, raw_lines=_lines(exc.lines))
            return out
        except adf.DataSourceError as exc:
            if exc.code == "data_sheet_not_found":
                raise
            out.update(status="unreadable", code=exc.code)
            if region is None and exc.code == "data_header_invalid":
                blocks = layout_mod.data_blocks(file, sheet)
                if blocks:
                    out["blocks"] = blocks
            # 没有可挑的块（或框选的那一块读不成）：把整张表原样给出去，由用户自己框选
            if "blocks" not in out and (region is not None or exc.code == "data_header_invalid"):
                grid = sheet_grid(file, sheet)
                if grid:
                    out["grid"] = grid
            return out
        except Exception:  # noqa: BLE001 —— 单个文件的任何意外只是这一个读不了
            out.update(status="unreadable", code="data_unreadable")
            return out
        out["sheet"] = summ.sheet
        out["header_row"] = hrow
        _fill(out, summ, xlsx=True, outbound=outbound)
        if region is None and summ.header_layers and summ.header_layers[2]:
            # 整张读得成、其实并排几张表（各有各的横轴）：也列出来让用户挑
            blocks = layout_mod.data_blocks(file, sheet)
            if blocks:
                out["blocks"] = blocks
        return out
    if region is not None:  # 文本表里的一块：与工作表的一块同一套读法
        out = _base(rel, "ok")
        try:
            titled = layout_mod.titled_header(file, None, region)
            summ = adf.inspect_data_source(
                file, None, v2=True, region=region, header_row=titled if hrow is None else hrow
            )
        except adf.LevelRowUnsure as exc:
            out.update(status="unreadable", code=exc.code, raw_lines=_lines(exc.lines))
            return out
        except adf.DataSourceError as exc:
            out.update(status="unreadable", code=exc.code)
            return out
        out["header_row"] = hrow
        _fill(out, summ, outbound=outbound)
        return out
    try:
        info = adf.read_text_table(file, header_row=hrow, use_cache=True)
    except Exception:  # noqa: BLE001
        return _base(rel, "unreadable", "data_unreadable")
    out = _base(rel, info.status, info.code)
    # 读不了但可以靠指定表头行补救的（`data_ragged`、指定的行读不成表…）：`read_text_table` 带着原文行与猜的 / 用的行号，原样带出去；
    # 真二进制 / 散文 / 编码错这类没有 preview，`raw_lines` 为空 = 没法点一行补救（前端据 `raw_lines` 非空决定要不要让用户点一行）
    out.update(
        delimiter=adf.DELIMITER_NAMES.get(info.delimiter) if info.delimiter else None,
        encoding=info.encoding,
        header_row=info.header_line,
        rows=info.rows,
        columns=info.columns,
        lead_lines=_lines(info.lead),
        raw_lines=_lines(info.preview),
    )
    if info.summary is not None:
        _fill(out, info.summary, outbound=outbound)
    if hrow is None:
        blocks = text_blocks(file, info)
        if blocks:
            out["blocks"] = blocks
    return out


def text_blocks(file: Path, info: adf.TextTable) -> list[dict]:
    """文本表里的几块（给用户挑）：整份读不成、可能是因为放着几块；或读得成、但有整列为空的分隔列（并排几张表）。其余 = 空，不多读一遍。"""
    s = info.summary
    if s is None:
        maybe = info.status == "unsure" or info.code in ("data_header_invalid", "data_ragged")
    else:
        maybe = bool(s.header_layers and s.header_layers[2])
    return layout_mod.data_blocks(file) if maybe else []


# --------------------------------------------------------------------------- 脚本的来源
#: 一次最多读多少个脚本的开头（大项目里一次请求不至于读遍所有脚本；超出的不带来源，不假装没有）
GENERATED_FROM_MAX = 2000


def _data_path(script_rel: str, data: str) -> str | None:
    """来源注释里的数据路径（相对脚本所在目录）→ 项目相对 POSIX 路径；绝对路径 / 盘符 / 逃出项目 / 不是表格后缀都回 None。纯字符串，不碰文件系统。"""
    if data.startswith("/") or re.match(r"^[A-Za-z]:", data):
        return None
    joined = posixpath.normpath(posixpath.join(posixpath.dirname(script_rel), data))
    if joined in (".", "") or joined == ".." or joined.startswith("../") or joined.startswith("/"):
        return None
    # 只有名字：后缀在名单里或不在「明显不是数据」的闭集里；真不真由 `resolve_file` 的发现遍历判
    if not adf.may_be_data_name(joined):
        return None
    return joined


def generated_from(root: str | Path, script_rel: str) -> dict | None:
    """脚本（项目相对路径）是 Tavotto v2 从数据生成的吗：是 → `{"data": 数据文件的项目相对路径, "sheet": 工作表名 | None}`，否则 None。

    只读脚本开头 `tpl.SOURCE_SCAN_CHARS` 字符，解析走 `ai_data_template.parse_source_comment`（严格，格式不对 = 没有）；路径钉在项目内、
    不跟随链接；**不核对数据文件还在不在**（数据被挪走时这张图仍是「从那份数据生成的」）。"""
    if not isinstance(script_rel, str) or not script_rel.endswith(".py"):
        return None
    real = projectenv.contained_path(root, script_rel)
    if real is None:
        return None
    try:
        if os.path.islink(os.path.join(os.path.realpath(root), *script_rel.split("/"))):
            return None
        with open(real, "rb") as f:
            head = f.read(tpl.SOURCE_SCAN_CHARS)
    except OSError:
        return None
    meta = tpl.parse_source_comment(head.decode("utf-8", errors="replace"))
    if meta is None:
        return None
    data = _data_path(script_rel, meta["data"])
    if data is None:
        return None
    return {"data": data, "sheet": meta["sheet"]}


def annotate_generated_from(root: str | Path, inventory: list[dict]) -> None:
    """给脚本清单（`probe.script_inventory` 的条目）原地加 `generated_from`——**只给认出来源的脚本加**，其余条目一个字节不变。
    基础设施脚本（公共模块 `tavotto_plot_*`）不读。"""
    read = 0
    for item in inventory:
        script = item.get("script")
        if not isinstance(script, str) or discover.is_infrastructure_name(Path(script).name):
            continue
        if read >= GENERATED_FROM_MAX:
            break
        read += 1
        src = generated_from(root, script)
        if src is not None:
            item["generated_from"] = src
