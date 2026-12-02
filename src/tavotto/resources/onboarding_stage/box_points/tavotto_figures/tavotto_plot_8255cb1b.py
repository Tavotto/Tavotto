"""Tavotto 生成的绘图公共模块：读表（CSV / TSV / XLSX）、单元格解析、汇总、布局、抖动、箱线 / 核密度 / 拟合的数值函数。

由 Tavotto 生成，被**同目录里 Tavotto 生成的绘图脚本**共用；请不要修改它——文件名里的 8 位十六进制是本文件全部字节的
sha256 前缀，内容变了名字就对不上。Tavotto 只新建、不覆盖：以后版本换了实现会生成另一个名字的文件，现有脚本继续用
它们当时 import 的这一份。模块里不含任何数据。
"""
from __future__ import annotations

import bisect
import csv
import io
import itertools
import json
import math
import re

import datetime as _dt
_ISO_DATE = re.compile(r"\d{4}-\d{2}-\d{2}")
_EPOCH = _dt.date(1970, 1, 1)


class SemicolonCell(str):
    """分号分隔的文本表里带逗号的格子（`table_from_text` 打的标记，内容仍是原文）：分号文件里的逗号多半是欧式小数点，
    `parse_cell` 对它**不按千分位认**（`1,234` 是 1.234 还是 1234 分不清，不猜）——整格是文字，走「数值列混了文字」问用户。
    **运行时类**（与 `parse_cell` 一起进公共模块）。"""


class NumberCell(str):
    """整列写法一致才认的数值格（`tag_columns` 打的标记）：内容是原文（`52.3%`、`1,5`），`number` 是它的数值；`parse_cell` 见到它直接给 `numeric`。
    `strip` 返回自己——取数处都写 `cell.strip()`，标记要留住。**运行时类**（与 `parse_cell` 一起进公共模块）。"""

    def __new__(cls, text, number):
        obj = super().__new__(cls, text)
        obj.number = number
        return obj

    def __getnewargs__(self):
        return (str(self), self.number)

    def strip(self, chars=None):
        return self


class ColumnTagger:
    """整列判定的累加器（`tag_columns` 与大表的预扫描**共用这一个实现**，小表整份读与大表流式读由此得到同一个判定）：逐行 `feed`，最后 `tags()` 给出
    `{列下标: 真 = 百分号 / 假 = 小数逗号}`。判据（列级，整列每个非空格都要符合，有一格不符整列照旧）：
    * **百分号**：每格都是 `数字%`（`52.3%`，允许正负号、小数、`%` 前的空白）→ 数值是 `%` 前面的数（**不除以 100**）；
    * **小数逗号**：只在分隔符是分号 / 制表符时；每格都是 `数字` 或 `数字,数字`、至少一格带逗号、且**没有任何一格长得像千分位**（`1,234`：首组 1–3 位不以 0 开头、
      其后每组恰好 3 位）→ 逗号是小数点（`1,5` → 1.5）。有一格像千分位就分不清是 1.234 还是 1234，整列照旧（分号文件里是文字，制表符文件里按千分位认）；逗号分隔、空白分隔的表里绝不这样读。
    **运行时类**。"""

    def __init__(self, width, delimiter):
        self.pct = [True] * width
        self.dec = [delimiter in (";", "\t")] * width
        self.comma = [False] * width
        self.seen = [False] * width

    def feed(self, cells):
        for j, cell in enumerate(cells[: len(self.seen)]):
            t = cell.strip()
            if not t:
                continue
            self.seen[j] = True
            if self.pct[j] and not re.fullmatch(r"[-+]?[0-9]+(?:\.[0-9]+)?\s*%", t):
                self.pct[j] = False
            if self.dec[j]:
                if not re.fullmatch(r"[-+]?[0-9]+(?:,[0-9]+)?", t) or re.fullmatch(
                    r"[-+]?[1-9][0-9]{0,2}(?:,[0-9]{3})+", t
                ):
                    self.dec[j] = False
                elif "," in t:
                    self.comma[j] = True

    def tags(self):
        out = {}
        for j, seen in enumerate(self.seen):
            if not seen:
                continue
            if self.pct[j]:
                out[j] = True
            elif self.dec[j] and self.comma[j]:
                out[j] = False
        return out


def apply_tags(cells, tags):
    """一行的格子按 `tags`（`ColumnTagger.tags()`）把判定为数值的列换成 `NumberCell`（原文 + 数值），别的格原样；没有 `tags` 原样返回。**运行时函数**。"""
    if not tags:
        return cells
    out = list(cells)
    for j, percent in tags.items():
        if j < len(out) and out[j].strip():
            t = out[j].strip()
            out[j] = NumberCell(t, float(t[:-1]) if percent else float(t.replace(",", ".")))
    return out


class NumCat(str):
    """整数编码的类别格子（`apply_numcat` 打的标记）：内容是**规范整数写法**（`0`、`1`、`-1`，没有 `0.0` / `01` / 空白），`number` 是它的数值。
    运行时的 `distinct` 看见一列全是它，就按数值升序排类别（而不是首次出现的顺序）。`strip` 返回自己——取数处都写 `cell.strip()`，标记要留住。
    **运行时类**（进公共模块）。"""

    def __new__(cls, text, number):
        obj = super().__new__(cls, text)
        obj.number = number
        return obj

    def strip(self, chars=None):
        return self


def parse_cell(s: str) -> tuple[str, float | None]:
    """`(类别, 值)`：`empty` / `nan`（缺失，值为 NaN）、`numeric`（有限浮点）、`text`（不是数，值为 None）。

    **千分位**（v2）：`1,000` / `-12,345,678.9` 认成数。规则只有一条——整格（去首尾空白）是「首组 1–3 位且不以 0 开头，
    后面每组恰好 3 位」的逗号分组整数，可跟小数点与小数：`1,000` → 1000、`1,000.5` → 1000.5；**不认**的有：`1,2` / `0,5` /
    `12,75`（欧式小数，各组不是 3 位或首组是 0）、`1,000,5` / `1,00` / `1,0000`（乱格式）、`,100`、`1,000,`。
    三位小数的欧式写法（`1,234` = 1.234）与千分位无法区分：**分号分隔的表**里带逗号的格子（`SemicolonCell`）一律不按千分位认、
    也不猜成小数，整格是文字（于是该列是「混了文字」或「没有数值」，由用户决定）；逗号 / 制表 / 空白分隔的表按千分位读。
    同一列里出现过不符合千分位写法的逗号数（`1,5`）时，那一列本来就是混列、先问用户，`1,234` 不会被悄悄认成数。
    **整列判定**（`ColumnTagger` / `tag_columns`；大表先预扫一遍定出同一个判定）：整列每一格都带 `%`（`52.3%`）、或分号 / 制表符分隔的表里整列一致用逗号当小数点（`1,5`）时，
    那一列的格子被打上 `NumberCell`，这里直接认成数（`52.3%` → 52.3，不除以 100；`1,5` → 1.5）；单格看不出来，所以 `parse_cell` 自己仍不认裸的 `52.3%` / `1,5`。
    **这是运行时函数**：父进程与生成的脚本共用同一份源码；v1 的摘要走 `legacy_parse_cell`（不认千分位，v1 逐字不变）。"""
    if isinstance(s, NumberCell):
        return "numeric", s.number
    t = s.strip()
    if not t:
        return "empty", math.nan
    try:
        v = float(t)
    except ValueError:
        if (
            "," in t
            and not isinstance(s, SemicolonCell)
            and re.fullmatch(r"[-+]?[1-9]\d{0,2}(?:,\d{3})+(?:\.\d+)?", t)
        ):
            return "numeric", float(t.replace(",", ""))
        return "text", None
    if math.isnan(v):
        return "nan", math.nan
    if math.isinf(v):
        return "text", None
    return "numeric", v


def parse_date(s: str) -> _dt.date | None:
    """v1 的日期规则：只认 ISO `YYYY-MM-DD`（v1 的摘要、期望数据与它自己的脚本是一套，**逐字不变**）；v2 用 `parse_when`。"""
    t = s.strip()
    if not _ISO_DATE.fullmatch(t):
        return None
    try:
        return _dt.date.fromisoformat(t)
    except ValueError:
        return None


def parse_when(s):
    """v2 的日期 / 日期时刻：认三种**年份在最前、不会分不清日月**的写法，别的一律不是日期（`03/04/2026` 是 3 月 4 日还是 4 月 3 日分不清，不猜）：
    ISO `2026-03-01`，可带时刻（`T` 或一个空格分隔，`HH:MM` 或 `HH:MM:SS`，如 `2026-03-01 08:00`、`2026-03-01T08:00:30`）；`2026/3/1`（月、日可以只写一位）；
    `2026年3月1日`。只有日期 → `datetime.date`（与 `parse_date` 对 ISO 日期的结果一样）；带时刻 → `datetime.datetime`（无时区；`Z` / `+08:00` 之类的时区后缀不认）。
    不合法（`2026-02-30`、`25:00`）→ None。**运行时函数**；`date_number` 把它们折成自 1970-01-01 起的天数（带时刻的是小数天）。"""
    t = s.strip()
    m = re.fullmatch(
        r"([0-9]{4})-([0-9]{2})-([0-9]{2})(?:[T ]([0-9]{2}):([0-9]{2})(?::([0-9]{2}))?)?", t
    )
    if m is None:
        m = re.fullmatch(r"([0-9]{4})/([0-9]{1,2})/([0-9]{1,2})()()()", t) or re.fullmatch(
            r"([0-9]{4})年([0-9]{1,2})月([0-9]{1,2})日()()()", t
        )
    if m is None:
        return None
    y, mo, d, hh, mi, ss = m.groups()
    try:
        if hh:
            return _dt.datetime(int(y), int(mo), int(d), int(hh), int(mi), int(ss or 0))
        return _dt.date(int(y), int(mo), int(d))
    except ValueError:
        return None


def date_number(d) -> float:
    """日期 → 自 1970-01-01 起的天数；带时刻（`datetime`）的折成小数天（同一天不同时刻是不同的横坐标，不会被当成重复的 x）。**运行时函数**。"""
    if isinstance(d, _dt.datetime):
        return float((d.date() - _EPOCH).days) + (d.hour * 3600 + d.minute * 60 + d.second) / 86400
    return float((d - _EPOCH).days)


def iter_records(lines, delimiter):
    """行迭代器（文件对象以 `newline=""` 打开，或 `io.StringIO(text, newline="")`）→ 逐条产出 `(起始物理行号, 单元格列表, 原行文字 | None)`；
    全空记录（空行、只有分隔符的行）丢掉。`ws` = 每行按连续空白切（原行文字给 `resolve_header` 用）；其余按 `csv` 规则（原行文字是 None）。
    **流式**：不把整份文本留在内存里。**运行时函数**（生成的脚本里也是它）。"""
    if delimiter == "ws":
        for n, line in enumerate(lines, start=1):
            cells = line.split()
            if cells:
                yield n, cells, line.rstrip("\r\n")
        return
    reader = csv.reader(lines, delimiter=delimiter)
    prev = 0
    for row in reader:
        if any(c.strip() for c in row):
            yield prev + 1, row, None
        prev = reader.line_num


def delimited_records(text, delimiter):
    """全文 → `[(起始物理行号, 单元格列表)]`；全空记录（空行、只有分隔符的行）丢掉。`ws` = 每行按连续空白切；其余按 `csv` 规则。
    `iter_records` 的整份文本版（同一份实现）。**这是运行时函数**（生成的脚本里也是它）。"""
    return [(n, cells) for n, cells, _raw in iter_records(io.StringIO(text, newline=""), delimiter)]


def resolve_header(cells, raw, delimiter, width):
    """显式表头行 → 列名。去掉行首的 `#` 说明标记（`# time voltage`）；`ws` 切出来的个数对不上数据列数时，改按「两个以上空白或制表符」
    切（`Time (s)   Voltage (V)` 这种列名里带空格的）。**运行时函数**。"""
    if delimiter == "ws":
        t = raw.strip()
        if t.startswith("#"):
            t = t[1:].strip()
        out = t.split()
        if len(out) != width:
            wide = [c.strip() for c in re.split(r"\s{2,}|\t", t)]
            if len(wide) == width:
                out = wide
        return out
    out = [c.strip() for c in cells]
    if out and out[0].startswith("#"):
        out[0] = out[0][1:].strip()
    return out


def xvg_label(text):
    """Grace 标签里的转义 → 纯文字（保守）：去掉上 / 下标与回正常的标记（`\\S` `\\s` `\\N`）和字体切换（`\\f{...}`），`\\x` + 一个字母按 Symbol 字体
    换成对应的希腊字母（`\\xl` → λ）；**认不出的原样保留**，不猜。上 / 下标的文字留着（`nm\\S2\\N` → `nm2`）。**运行时函数**。"""
    greek = dict(
        zip(
            "abcdefghiklmnopqrstuwxyzDFGLPQSUWXY",
            "αβχδεφγηικλμνοπθρστυωξψζΔΦΓΛΠΘΣΥΩΞΨ",
        )
    )

    def one(m):
        tok = m.group(0)
        if tok.startswith("\\x"):
            return greek.get(tok[2:], tok)
        return ""

    out = re.sub(r"\\x[A-Za-z]|\\[SsN]|\\f\{[^}]*\}", one, text)
    return " ".join(out.split())


def xvg_text(text):
    """`.xvg`（GROMACS / Grace）全文 → 制表符分隔、带表头行的文本，**行数与原文一致**（物理行号照旧）：
    只读第一个数据集（数据集在一行 `&` 处、或数据之后再出现 `@target` / `@type` 处结束，其后的行清空）；`#` 注释行与 `@` 指令行读完即清空（留着的话，列数碰巧与数据相同的注释会被嗅探当成表头）；
    数据行按空白切开改用制表符连。列名取自指令：`xaxis label` → 第 1 列，`s<N> legend`（N 从 0 起）→ 第 N+2 列，只有一条数据列且没有 legend 时用
    `yaxis label`（经 `xvg_label` 清洗）；缺的列叫 `col<N>`；一个名字都没有就不写表头行（交给既有的「没有表头」流程）。表头写在第一条数据行的**前一行**
    （原来那一行指令 / 注释被它替换；数据从第 1 行起就没有地方放，同样不写表头）。**运行时函数**。"""
    lines = re.split(r"\r\n|\r|\n", text)
    first = None
    end = len(lines)
    labels = {}
    for i, line in enumerate(lines):
        t = line.strip()
        if not t or t[0] == "#":
            continue
        if t[0] == "&":
            if first is not None:
                end = i
                break
            continue
        if t[0] == "@":
            if first is not None and re.match(r"@\s*(target|type)\b", t, re.I):
                end = i
                break
            m = re.match(r'@\s*(xaxis|yaxis)\s+label\s+"(.*)"\s*$', t, re.I)
            if m:
                labels.setdefault(m.group(1).lower(), m.group(2))
            m = re.match(r'@\s*s(\d+)\s+legend\s+"(.*)"\s*$', t, re.I)
            if m:
                labels.setdefault("s" + m.group(1), m.group(2))
            continue
        if first is None:
            first = i
    out = []
    for i, line in enumerate(lines):
        t = line.strip()
        if i >= end or (first is not None and i >= first and t[:1] in ("@", "&")):
            out.append("")
        elif first is not None and i >= first and t and t[0] != "#":
            out.append("\t".join(t.split()))
        elif t[:1] in ("@", "#"):
            out.append("")
        else:
            out.append(line)
    if first is not None and first >= 1:
        width = len(lines[first].split())
        names = [labels.get("xaxis")] + [labels.get(f"s{k}") for k in range(width - 1)]
        if width == 2 and names[1] is None:
            names[1] = labels.get("yaxis")
        if any(n is not None for n in names):
            cells = []
            for k, n in enumerate(names):
                n = xvg_label(n) if n is not None else ""
                cells.append(n.replace('"', "'") or f"col{k + 1}")
            out[first - 1] = "\t".join(cells)
    return "\n".join(out)


class JsonlError(ValueError):
    """`jsonl_text` 读不成表：`code` 是 `ERROR_CODES` 里的稳定码（`data_malformed` / `data_too_wide` / `data_empty`）。**运行时类**。"""

    def __init__(self, code):
        super().__init__(code)
        self.code = code


def jsonl_text(text, max_columns=64):
    """JSON Lines（`.jsonl` / `.ndjson`）全文 → 逗号分隔、带表头行的 CSV 文本（下一步照旧按 `table_from_text` 读）。**运行时函数**。

    每个非空行是一个**扁平对象**，值只能是数字 / 字符串 / 布尔 / null；列 = 各行的键按首次出现顺序取并集，缺键与 null 都是空格子。
    数字照原文写法（`1e5`、大整数不经 float 往返）；布尔写成 `true` / `false`；字符串原样。**不猜、一律拒绝**（`JsonlError`，码 `data_malformed`）：
    不是 JSON、不是对象、值是嵌套对象 / 数组、同一行重复键、`NaN` / `Infinity` 这类非标准记号、含 NUL / 孤立代理字符的文字、
    第一格以 `#` 开头（读表时会被当成注释行整行丢掉，不静默丢）；列数超 `max_columns` → `data_too_wide`；没有任何记录 → `data_empty`。
    物理行号：表头占第 1 行，原文第 n 行的记录在第 n + 1 行（空行保留为空行）。"""

    def bad(_name):
        raise ValueError("nonstandard constant")

    def pairs(items):
        if len({k for k, _ in items}) != len(items):
            raise ValueError("duplicate key")
        return dict(items)

    keys = {}
    records = []
    for line in re.split(r"\r\n|\r|\n", text):
        t = line.strip()
        if not t:
            records.append(None)
            continue
        try:
            obj = json.loads(
                t, object_pairs_hook=pairs, parse_float=str, parse_int=str, parse_constant=bad
            )
        except (ValueError, RecursionError):
            raise JsonlError("data_malformed") from None
        if not isinstance(obj, dict):
            raise JsonlError("data_malformed")
        for k, v in obj.items():
            if isinstance(v, (dict, list)):
                raise JsonlError("data_malformed")
            for piece in (k, v):
                if isinstance(piece, str):
                    if "\x00" in piece:
                        raise JsonlError("data_malformed")
                    try:
                        piece.encode("utf-8")
                    except UnicodeEncodeError:
                        raise JsonlError("data_malformed") from None
            keys.setdefault(k, None)
            if len(keys) > max_columns:
                raise JsonlError("data_too_wide")
        records.append(obj)
    if not keys:
        raise JsonlError("data_empty")

    def cell(v):
        if v is None:
            return ""
        if v is True:
            return "true"
        if v is False:
            return "false"
        return v

    names = list(keys)
    if names[0].lstrip().startswith("#"):
        raise JsonlError("data_malformed")
    out = io.StringIO()
    writer = csv.writer(out, lineterminator="\n")
    writer.writerow(names)
    for r in records:
        if r is None:
            out.write("\n")
            continue
        row = [cell(r.get(k)) for k in names]
        if row[0].lstrip().startswith("#"):
            raise JsonlError("data_malformed")
        writer.writerow(row)
    return out.getvalue()


def fill_header(header):
    """表头里**第一列**的名字是空的（pandas `to_csv()` 把行索引写成第一列、表头留空；R `write.csv`、Excel 的 A1 同理）→ 把它叫 `col1`，
    与 `xvg_text` 的缺名列同一个叫法（`col<N>`，N 从 1 数）。**只放宽第一列**：其余位置的空名字、重复名字（含与 `col1` 撞名）原样留着，
    由调用方照旧判 `data_header_invalid`——说明读到的不是表头行（标题行 `实验一,,,`），不替用户猜。返回新列表。**运行时函数**。"""
    out = list(header)
    if len(out) >= 2 and not out[0].strip():
        out[0] = "col1"
    return out


class NamelessTailData(ValueError):
    """表头末尾「没有名字」的列里有数据（`cut_tail` 抛）：那一列不是 Excel 另存时多出来的空列，读表的调用方一律按 `data_header_invalid` 处理。
    **运行时类**（与 `cut_tail` 一起进公共模块；生成的脚本里它只会在父进程已核过的表上不出现）。"""


def nameless_tail(header):
    """表头末尾**连续**名字为空的列有几个（至少留一列）。Excel / WPS 另存 CSV 时常在每行末尾多出几个空格子（`a,b,c,,`），表头里它们也是空名字。
    只数尾部：中间的空名字（`a,,c`）不算，仍是 `data_header_invalid`。**运行时函数**。"""
    k = 0
    while k < len(header) - 1 and not header[-1 - k].strip():
        k += 1
    return k


def cut_tail(cells, keep, total):
    """一行数据去掉表头里没有名字的尾部列：只保留前 `keep` 格。这一行的宽度不是表头原来的宽度 `total`、或被去掉的格子里有一格不是空的，就抛
    `NamelessTailData`——前者不是「每行末尾都多了几个空格子」的表，后者是名字空、整列却有数据；两种都与此前一样按 `data_header_invalid`
    处理（表头里有空名字时，表头判定先于行宽判定），不替用户丢数据、也不改报错的先后。**运行时函数**：整份读（`iter_table` / `_summarize` /
    `read_xlsx`）与流式读是同一个判据。"""
    if len(cells) != total or any(c.strip() for c in cells[keep:]):
        raise NamelessTailData("data_header_invalid")
    return cells[:keep]


def _trim_tail(header, body):
    """`(表头, 数据行迭代器)` → 去掉表头末尾没有名字的列（`nameless_tail`）与各行对应的格子（`cut_tail`）；没有这样的列原样返回。**运行时函数**。"""
    k = nameless_tail(header)
    if not k:
        return header, body
    total = len(header)
    keep = total - k
    return header[:keep], ((n, cut_tail(c, keep, total)) for n, c in body)


def _tagged(body, tags):
    """数据行迭代器按 `tags` 逐行 `apply_tags`；没有 `tags` 原样返回。**运行时函数**。"""
    if not tags:
        return body
    return ((n, apply_tags(c, tags)) for n, c in body)


def _tagged_table(result, tags):
    """`(表头, 数据行迭代器)` 的数据行套 `_tagged`。**运行时函数**。"""
    header, body = result
    return header, _tagged(body, tags)


def iter_table(lines, delimiter, header_row=None, units_row=False, no_header=False, tags=None):
    """`(表头, 数据行迭代器)`；迭代器逐条产出 `(物理行号, 单元格列表)`。读法与 `table_from_text` 完全一样（这就是它的实现）：
    `header_row` 为 None：第一条非空记录是表头，其余都是数据（老读法，干净的 CSV / TSV 与它逐字相同）。给了行号：从该行起（第一条起始行号 ≥ 它的记录）
    是表头，之前的行都是说明、不读；表头之后以 `#` 开头**且列数与表头不同**的行是注释、丢掉（列数相同的 `#` 行是数据）。`units_row` 真：表头之后的
    第一条记录是单位行，不是数据，切掉（嗅探认出来才由调用方给；切掉后数据行的物理行号不变）。`no_header` 真：这张表没有表头行（嗅探认出来才由调用方给：第一条记录整行都是数值、
    下面也是数值），列名叫 `col1`、`col2`…（与 `xvg_text` / `fill_header` 同一个叫法），第一条记录（从 `header_row` 起算）是数据；表头之后的 `#` 行规则同显式表头行。`tags`（`ColumnTagger.tags()`，大表预扫出来的整列判定）给了就逐行 `apply_tags`。没有任何记录 → `([], 空迭代器)`。
    **流式、运行时函数**：父进程与生成的脚本读出来的必然是同一张表；大文件一遍扫过，内存只与表头和（显式表头行时）开头的注释行有关。"""
    records = iter_records(lines, delimiter)
    if header_row is not None:
        records = (r for r in records if r[0] >= header_row)
    first = next(records, None)
    if first is None:
        return [], iter(())
    first_line, first_cells, first_raw = first
    rest = ((n, c) for n, c, _raw in records)
    if no_header:
        rest = itertools.chain([(first_line, first_cells)], rest)  # 第一条记录也是数据
    if delimiter == ";":
        rest = ((n, [SemicolonCell(c) if "," in c else c for c in cells]) for n, cells in rest)
    if units_row:
        next(rest, None)
    if no_header:
        width = len(first_cells)

        def data():
            for n, c in rest:
                if len(c) == width or not c[0].lstrip().startswith("#"):
                    yield n, c

        return ["col" + str(k + 1) for k in range(width)], _tagged(data(), tags)
    if header_row is None:
        return _tagged_table(_trim_tail(fill_header([h.strip() for h in first_cells]), rest), tags)
    # 列数以表头之后第一条非 `#` 记录为准（没有就取紧跟的第一条）；探测时读过的记录接回去，不丢
    held = []
    probe = None
    for n, c in rest:
        held.append((n, c))
        if not c[0].lstrip().startswith("#"):
            probe = c
            break
    if probe is None and held:
        probe = held[0][1]
    header = fill_header(
        resolve_header(
            first_cells,
            first_raw or "",
            delimiter,
            len(probe) if probe is not None else len(first_cells),
        )
    )

    def body():
        for n, c in itertools.chain(held, rest):
            if len(c) == len(header) or not c[0].lstrip().startswith("#"):
                yield n, c

    return _tagged_table(_trim_tail(header, body()), tags)


def tag_columns(header, rows, delimiter):
    """整份读的文本表里「整列写法一致」才认的两种数值（判据见 `ColumnTagger`）：整列符合的每格换成 `NumberCell`，别的列原样；返回新的行列表
    （没有符合的列时就是传进来的那个）。只改内存里的副本，不碰文件。大表（流式）由 `read_text_table` 先预扫一遍定出同一个 `tags`、读表时按它逐行 `apply_tags`。**运行时函数**。"""
    tagger = ColumnTagger(len(header), delimiter)
    for r in rows:
        tagger.feed(r)
    tags = tagger.tags()
    return [apply_tags(r, tags) for r in rows] if tags else rows


def table_from_text(text, delimiter, header_row=None, units_row=False, no_header=False):
    """`(表头, 数据行, 数据行的物理行号)`：`iter_table` 的整份文本版（同一份读法，见它的文档），多一步整列判定 `tag_columns`（整列带 `%` / 整列小数逗号）。**运行时函数**。"""
    header, body = iter_table(
        io.StringIO(text, newline=""), delimiter, header_row, units_row, no_header
    )
    pairs = list(body)
    return header, tag_columns(header, [c for _, c in pairs], delimiter), [n for n, _ in pairs]


def read_delimited(path, delimiter, header_row=None, units_row=False, no_header=False):
    """文本表格 → `(表头, 数据行)`：UTF-8（可带 BOM）；全空行不算数据行；表头去首尾空白。`delimiter` 是 `,` / `\t` / `;` / `ws`（连续空白）；
    `header_row`（1 起的物理行号）不给 = 第一条非空记录是表头，给了 = 跳过它之前的说明行；`units_row` 真 = 表头后紧跟的单位行不是数据、切掉
    （读法全文在 `table_from_text`，Tavotto 读出来的是同一张表）。"""
    with open(path, newline="", encoding="utf-8-sig") as fh:
        text = fh.read()
    header, rows, _lines = table_from_text(text, delimiter, header_row, units_row, no_header)
    return header, rows


def read_xlsx(path, sheet, header_row=None):
    """XLSX 一张表 → `(表头, 数据行)`：读法就是内嵌的 `XlsxBook`（与 Tavotto 的 `xlsxread` 同一份源码）。`header_row`（工作表里的行号，1 起）不给 =
    第一条非空行是表头，给了 = 跳过它之前的行（标题行）；Tavotto 只在真的跳过了行时才把它写进脚本。"""
    with XlsxBook(path) as book:  # noqa: F821 - 由内嵌的 xlsxread 源码提供
        cells = book.read(sheet)
        numbers = book.row_numbers  # 与 `cells` 逐项对应的工作表行号（全空行已丢掉）
    table = [
        r
        for n, r in zip(numbers, cells)
        if any(c.strip() for c in r) and (header_row is None or n >= header_row)
    ]
    header, body = _trim_tail(
        fill_header([h.strip() for h in table[0]]), ((0, r) for r in table[1:])
    )
    return header, [r for _, r in body]


def apply_cells(header, rows, rules):
    """数值列里夹着的文字格（`<0.1`、`n/a`、`12.5*`）按用户选定的规则处理，**只改这次读到的内存里的副本，不碰文件**。
    **这是运行时函数**：父进程算期望值与生成的脚本调用同一份源码（`inspect.getsource` 内嵌进公共模块）。

    `rules`：`[(列名, 方式, 映射, 其余)]`。方式 `skip`：文字格当缺失（该行这一格不画、不计 n，折线在那里断开，同空格）；
    `extract`：取格子里**第一个**数（`12.5*` → 12.5、`<0.5` → 0.5、`3.2 mg` → 3.2、`<1,000` → 1000，千分位规则同 `parse_cell`；
    `1,2` / `1,000,5` 这类不是千分位写法的，仍只取逗号前那个数 1），取不出就当缺失；`map`：原文（去首尾空白后精确匹配）
    → 数或 None（缺失），不在映射里的按「其余」（`skip` / `extract`）。非文字格（数、空、NaN）一律原样。
    返回 `(新行, 说明, 统计)`：说明是图下方写的几句英文（每列一句，没有可说的不写），统计是 `[{列, 方式, 忽略, 取数, 映射}]`。"""
    idx = {h: i for i, h in enumerate(header)}
    out = [list(r) for r in rows]
    notes = []
    stats = []
    for col, mode, mapping, rest in rules:
        i = idx[col]
        ignored = 0
        extracted = 0
        mapped = {}
        for r in out:
            if i >= len(r) or parse_cell(r[i])[0] != "text":
                continue
            text = r[i].strip()
            if mode == "map" and text in mapping:
                v = mapping[text]
                r[i] = "" if v is None else repr(float(v))
                mapped[text] = mapped.get(text, 0) + 1
                continue
            how = rest if mode == "map" else mode
            m = (
                re.search(
                    r"[-+]?(?:[1-9]\d{0,2}(?:,\d{3})+(?:\.\d+)?(?![\d,])|\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?",
                    text,
                )
                if how == "extract"
                else None
            )
            if m is not None:
                r[i] = repr(float(m.group(0).replace(",", "")))
                extracted += 1
            else:
                r[i] = ""
                ignored += 1
        stats.append(
            {
                "column": col,
                "mode": mode,
                "ignored": ignored,
                "extracted": extracted,
                "mapped": mapped,
            }
        )
        parts = []
        for text, n in mapped.items():
            v = mapping[text]
            parts.append(f"{text} = {v:g}" if v is not None else f"{text} treated as missing")
        if extracted:
            parts.append(f"number taken from {extracted} text cell{'s' if extracted != 1 else ''}")
        if ignored:
            parts.append(f"{ignored} non-numeric cell{'s' if ignored != 1 else ''} ignored")
        if parts:
            notes.append(f"{col}: " + ", ".join(parts))
    return out, notes, stats


def apply_numcat(header, rows, cols):
    """整数编码的类别列读表后的处理：这些列的每个数值格换成 `NumCat`（规范整数写法 + 数值）；空格 / 不是数的格原样（那一行当缺失，同文字分组）。
    只改这次读到的内存里的副本，不碰文件。**这是运行时函数**：父进程算期望值与生成的脚本调用同一份源码。"""
    idx = {h: i for i, h in enumerate(header)}
    out = [list(r) for r in rows]
    for col in cols:
        i = idx[col]
        for r in out:
            kind, v = parse_cell(r[i])
            if kind == "numeric":
                r[i] = NumCat(str(int(v)) if v.is_integer() else r[i].strip(), v)
    return out


def apply_stack(header, rows, cols, value_name, cat_name):
    """「把这几列当分组」读表后的转换（宽表 → 长表，只在内存里的副本上做，不碰文件）：返回 `([value_name, cat_name], 行)`——一列「值」、一列「类别」（= 原来的列名原文）。
    **按列逐列**取（先 `cols[0]` 的全部、再 `cols[1]` 的……），所以类别的首次出现顺序恒等于 `cols` 的顺序，与哪一行先有值无关；只取数值格（空格子 / `nan` 不是观测，
    那一格不产生行），值保留去首尾空白的原文（之后与别的路径一样由 `parse_cell` 解析）。其余列不进结果。**这是运行时函数**：父进程算期望值与生成的脚本调用同一份源码。"""
    idx = {h: i for i, h in enumerate(header)}
    out = []
    for col in cols:
        i = idx[col]
        for r in rows:
            if parse_cell(r[i])[0] == "numeric":
                out.append([r[i].strip(), col])
    return [value_name, cat_name], out


def group_key(label):
    """一个分组列的单元格在分组时的键：去首尾空白、区分大小写、不做 Unicode 规范化——`comparison_data` / `trend_data` / `relationship_data` 与
    `ai_data_figure._summarize` 的取值集合都是这个写法（`cell.strip()`）。合画的文件标签是否「分得开」就按它判（`merge_tables` 与父进程同一个函数）。"""
    return label.strip()


def merge_tables(tables, labels, column):
    """几份列名与顺序都相同的表 → 一张表（合画）：按给定顺序逐份拼行，表头末尾多一列 `column`，值是该份的 `labels[i]`。
    `tables` 是 `[(表头, 数据行), …]`（各份读法与单份一样，由调用方先读好）；某份表头与第一份不同直接 `ValueError`——数据在生成之后变了，
    不悄悄错位拼接；标签按 `group_key` 有重复也直接 `ValueError("tables_labels_collide")`。只拼内存里的副本，数据文件不动。"""
    header = list(tables[0][0])
    if len({group_key(lab) for lab in labels}) != len(labels):
        raise ValueError(
            "tables_labels_collide"
        )  # 两个文件的标签在分组时会被并成一组：绝不静默并组
    out = []
    for (head, rows), label in zip(tables, labels):
        if list(head) != header:
            raise ValueError("tables_columns_differ")
        out.extend([*r, label] for r in rows)
    return [*header, column], out


def distinct(values):
    """按首次出现的顺序去重；整列都是整数编码的类别（`NumCat`，见 `apply_numcat`）时改按数值升序（类别顺序按编码大小，不看谁先出现）。"""
    out = list(dict.fromkeys(values))
    if out and all(isinstance(v, NumCat) for v in out):
        out.sort(key=lambda v: v.number)
    return out


def make_label(mark, *parts):
    """artist 的 label：`图元 | 分组 | 分面 | …`（空的部分略去）。每个数据 artist 的 label 在整张图里唯一——
    Tavotto 按 label 找「画的是哪份数据」。`mark` 由模板给（同一图元在两层出现时带层的 role，见 `_layer_tags`）；数据里的文字
    先把反斜杠与竖线转义，不会靠自带的「 | 」把两个不同的格拼成同一个名字。"""
    return " | ".join([mark] + [p.replace("\\", "\\\\").replace("|", "\\|") for p in parts if p])


def mean_of(vals):
    return math.fsum(vals) / len(vals)


def sd_of(vals):
    """样本标准差（n - 1）；n < 2 → NaN。"""
    n = len(vals)
    if n < 2:
        return math.nan
    m = mean_of(vals)
    return math.sqrt(math.fsum((v - m) ** 2 for v in vals) / (n - 1))


def quantile(sorted_vals, p):
    """线性插值分位数（与 numpy 默认、Excel QUARTILE.INC 同一个定义）。"""
    h = (len(sorted_vals) - 1) * p
    lo = math.floor(h)
    hi = min(lo + 1, len(sorted_vals) - 1)
    return sorted_vals[lo] + (sorted_vals[hi] - sorted_vals[lo]) * (h - lo)


def t_crit95(df):
    """双侧 95% 的 t 分布临界值（df ≥ 1）：1–30 查表，之后在 40 / 60 / 120 / ∞ 之间按 1/df 线性插值。"""
    table = (
        12.7062, 4.3027, 3.1824, 2.7764, 2.5706, 2.4469, 2.3646, 2.3060, 2.2622, 2.2281,
        2.2010, 2.1788, 2.1604, 2.1448, 2.1314, 2.1199, 2.1098, 2.1009, 2.0930, 2.0860,
        2.0796, 2.0739, 2.0687, 2.0639, 2.0595, 2.0555, 2.0518, 2.0484, 2.0452, 2.0423,
    )  # fmt: skip
    if df < 1:
        return math.nan
    if df <= 30:
        return table[df - 1]
    anchors = ((30, 2.0423), (40, 2.0211), (60, 2.0003), (120, 1.9799), (math.inf, 1.9600))
    for (d0, t0), (d1, t1) in zip(anchors, anchors[1:]):
        if df <= d1:
            w0 = 1.0 / d0
            w1 = 0.0 if d1 == math.inf else 1.0 / d1
            return t1 + (t0 - t1) * ((1.0 / df) - w1) / (w0 - w1)
    return 1.96


def summarize(vals, summary):
    """`(中心, 下限, 上限)`。`mean_sd` / `mean_sem` / `mean_ci95` 的中心是均值，`median_iqr` 是中位数与四分位数；
    样本不够（n < 2 的 SD 类）下限 / 上限为 NaN；没有值 → 全 NaN；`none` 只许恰好一个值（原值）。"""
    nan = math.nan
    n = len(vals)
    if summary == "none":
        if n != 1:
            raise ValueError("summary=none 要求每个位置恰好一个值")
        return vals[0], nan, nan
    if n == 0:
        return nan, nan, nan
    if summary == "median_iqr":
        s = sorted(vals)
        return quantile(s, 0.5), quantile(s, 0.25), quantile(s, 0.75)
    m = mean_of(vals)
    if n < 2:
        return m, nan, nan
    sd = sd_of(vals)
    if summary == "mean_sd":
        half = sd
    elif summary == "mean_sem":
        half = sd / math.sqrt(n)
    elif summary == "mean_ci95":
        half = t_crit95(n - 1) * sd / math.sqrt(n)
    else:
        raise ValueError(summary)
    return m, m - half, m + half


def jitter(k):
    """确定性抖动：第 k 个点的偏移，落在 [-0.5, 0.5)（黄金比例序列，不用随机数——同一数据永远同一张图）。"""
    return ((k * 0.6180339887498949) % 1.0) - 0.5


def cell_pos(ci, gi, ng):
    """第 ci 个类别、第 gi 组（共 ng 组）在横轴上的位置：类别居中，组在 0.8 宽内并排。"""
    return ci + (gi - (ng - 1) / 2) * (0.8 / ng)


def box_stats(vals):
    """箱线统计（Tukey：须 = 1.5 IQR 内最远的数据点；之外的全是离群点，**原样画出、不删**）。"""
    s = sorted(vals)
    q1, med, q3 = quantile(s, 0.25), quantile(s, 0.5), quantile(s, 0.75)
    iqr = q3 - q1
    inside = [v for v in s if q1 - 1.5 * iqr <= v <= q3 + 1.5 * iqr]
    return {
        "med": med,
        "q1": q1,
        "q3": q3,
        "whislo": inside[0],
        "whishi": inside[-1],
        "fliers": [v for v in s if v < inside[0] or v > inside[-1]],
    }


def kde_curve(vals, points=64):
    """高斯核密度（Scott 带宽），在数据范围内取 `points` 个点，密度按最大值归一到 1：`(网格, 密度)`（小提琴的形状）。"""
    lo, hi = min(vals), max(vals)
    bw = scott_bandwidth(vals)
    grid = [lo + (hi - lo) * i / (points - 1) for i in range(points)]
    dens = [math.fsum(math.exp(-0.5 * ((g - v) / bw) ** 2) for v in vals) for g in grid]
    top = max(dens)
    return grid, [d / top for d in dens]


def linear_fit(xs, ys):
    """最小二乘直线 `(截距, 斜率)`；少于 2 个点或 x 全相同 → None。"""
    n = len(xs)
    if n < 2:
        return None
    mx, my = math.fsum(xs) / n, math.fsum(ys) / n
    sxx = math.fsum((x - mx) ** 2 for x in xs)
    if sxx == 0:
        return None
    b = math.fsum((x - mx) * (y - my) for x, y in zip(xs, ys)) / sxx
    return my - b * mx, b


def comparison_data(header, rows, x, y, group, facet, order, err=None):
    """每个（分面, 类别, 分组）格子里的有效 y 值（行序）。没有 x（`x` 为 None，distribution 的一种形态）时只有一个类别 `""`。
    给了 x / 分组 / 分面但格子为空的行不画；y 不是数（空、NaN、文字）的行不画。
    类别顺序：`as_given` = 首次出现；`value_desc` / `value_asc` = 按该类别全部有效值的均值排。
    `err`（误差列名，配方的 `err`）：另给 `d["errs"]`——与 `cells` 同键、同序、逐项对应的误差值（同一份行过滤：画进去的行才有；
    这一行的误差格是空 / NaN / 文字 / 负数 = NaN，即「这个点没有误差线」）。不给 `err` 时返回的字典里没有 `errs`。"""
    xi, yi = (header.index(x) if x else None), header.index(y)
    gi = header.index(group) if group else None
    fi = header.index(facet) if facet else None
    ei = header.index(err) if err else None
    cats, groups, panels, cells, errs = [], [], [], {}, {}
    for r in rows:
        c = r[xi].strip() if xi is not None else ""
        g = r[gi].strip() if gi is not None else ""
        p = r[fi].strip() if fi is not None else ""
        if (xi is not None and not c) or (gi is not None and not g) or (fi is not None and not p):
            continue
        kind, v = parse_cell(r[yi])
        if kind != "numeric":
            continue
        cats.append(c)
        groups.append(g)
        panels.append(p)
        cells.setdefault((p, c, g), []).append(v)
        if ei is not None:
            ek, ev = parse_cell(r[ei])
            errs.setdefault((p, c, g), []).append(ev if ek == "numeric" and ev >= 0 else math.nan)
    cats, groups, panels = distinct(cats), distinct(groups) or [""], distinct(panels) or [""]
    if order != "as_given":
        pooled = {c: [v for (p, cc, g), vs in cells.items() if cc == c for v in vs] for c in cats}
        means = {c: mean_of(vs) for c, vs in pooled.items()}
        cats = sorted(cats, key=lambda c: means[c], reverse=(order == "value_desc"))
    out = {"cats": cats, "groups": groups, "panels": panels, "cells": cells}
    if ei is not None:
        out["errs"] = errs
    return out


def comparison_cells(d, p, g):
    """这一格（分面 p、分组 g）里有数据的类别：`[(类别序号, [y…])]`。"""
    return [
        (ci, d["cells"][(p, c, g)]) for ci, c in enumerate(d["cats"]) if (p, c, g) in d["cells"]
    ]


def comparison_points(cells, gi, ng, jittered):
    xs, ys = [], []
    for ci, vals in cells:
        for k, v in enumerate(vals):
            x = cell_pos(ci, gi, ng)
            if jittered:
                x = x + jitter(k) * (0.8 / ng) * 0.6
            xs.append(x)
            ys.append(v)
    return xs, ys


def comparison_hlines(cells, gi, ng, summary):
    """每个类别一条水平短线（中心值），用 NaN 隔开成一个 artist。"""
    half = (0.8 / ng) * 0.4
    xs, ys = [], []
    for ci, vals in cells:
        c = summarize(vals, summary)[0]
        if c == c:
            x = cell_pos(ci, gi, ng)
            xs += [x - half, x + half, math.nan]
            ys += [c, c, math.nan]
    return xs, ys


def comparison_bars(cells, gi, ng, summary):
    pos, heights = [], []
    for ci, vals in cells:
        c = summarize(vals, summary)[0]
        if c == c:
            pos.append(cell_pos(ci, gi, ng))
            heights.append(c)
    return pos, heights


def comparison_errors(cells, gi, ng, summary):
    pos, centers, lower, upper = [], [], [], []
    for ci, vals in cells:
        c, lo, hi = summarize(vals, summary)
        if lo == lo and hi == hi:
            pos.append(cell_pos(ci, gi, ng))
            centers.append(c)
            lower.append(c - lo)
            upper.append(hi - c)
    return pos, centers, lower, upper


def comparison_error_points(d, p, g, gi, ng):
    """误差线取自现成的误差列：这一格（分面 p、分组 g）里每个有误差值的点 `(横轴位置, 纵轴值, 误差)`——位置与 `comparison_points`（不抖动）一致；
    误差是空 / NaN 的点不出现在这里（点仍由点那一层画出来，只是没有误差线）。"""
    pos, centers, errs = [], [], []
    for ci, vals in comparison_cells(d, p, g):
        for v, e in zip(vals, d["errs"][(p, d["cats"][ci], g)]):
            if e == e:
                pos.append(cell_pos(ci, gi, ng))
                centers.append(v)
                errs.append(e)
    return pos, centers, errs


def comparison_boxes(cells, gi, ng):
    return [cell_pos(ci, gi, ng) for ci, _ in cells], [box_stats(v) for _, v in cells]


def comparison_violins(cells, gi, ng):
    return [(ci, cell_pos(ci, gi, ng), *kde_curve(v)) for ci, v in cells]


def cell_counts(d):
    return sorted({len(v) for v in d["cells"].values()})


def category_labels(d, p, with_n):
    """横轴刻度文字：类别名；各格 n 不一样时再加一行 n（有分组时按组的顺序用 / 隔开）。"""
    out = []
    for c in d["cats"]:
        if with_n:
            n = "/".join(str(len(d["cells"].get((p, c, g), []))) for g in d["groups"])
            out.append(f"{c}\n(n = {n})")
        else:
            out.append(c)
    return out


def trend_data(header, rows, x, ys, group, facet, unit, x_is_date, err=None):
    """每个（分面, 分组, y 列, 个体）一条序列 `(xs, vals)`，按 x 稳定排序（同 x 保持行序）。x 不是值（日期格式不对 / 非数）、
    分组 / 分面 / 个体为空的行不画；y 不是数 → NaN（折线在这里断开，不插值不填 0）。
    `err`（误差列名，配方的 `err`：单个 y 是一个列名，多个 y 是与 `ys` 等长的列名数组，每个 y 配各自的）：另给 `d["errs"]`——每个（分面, 分组, y 列）一条 `(xs, ys, 误差)`，只含 x 与 y 都有值的行，按 x 稳定排序；
    误差格是空 / NaN / 文字 / 负数 = NaN（这个点没有误差线）。不给 `err` 时返回的字典里没有 `errs`。"""
    xi = header.index(x)
    yis = [header.index(y) for y in ys]
    gi = header.index(group) if group else None
    fi = header.index(facet) if facet else None
    ui = header.index(unit) if unit else None
    eis = None
    if err:
        eis = [header.index(e) for e in ([err] if isinstance(err, str) else err)]
    panels, groups, series, epoints = [], [], {}, {}
    for r in rows:
        if x_is_date:
            dv = parse_when(r[xi])
            xv = date_number(dv) if dv is not None else None
        else:
            kind, v = parse_cell(r[xi])
            xv = v if kind == "numeric" else None
        g = r[gi].strip() if gi is not None else ""
        p = r[fi].strip() if fi is not None else ""
        u = r[ui].strip() if ui is not None else ""
        if (
            xv is None
            or (gi is not None and not g)
            or (fi is not None and not p)
            or (ui is not None and not u)
        ):
            continue
        panels.append(p)
        groups.append(g)
        for k, (y, yi) in enumerate(zip(ys, yis)):
            kind, v = parse_cell(r[yi])
            series.setdefault((p, g, y, u), []).append((xv, v if kind == "numeric" else math.nan))
            if eis is not None and kind == "numeric":
                ek, ev = parse_cell(r[eis[k]])
                epoints.setdefault((p, g, y), []).append(
                    (xv, v, ev if ek == "numeric" and ev >= 0 else math.nan)
                )
    out = {}
    for key, pairs in series.items():
        pairs = sorted(pairs, key=lambda t: t[0])
        out[key] = ([a for a, _ in pairs], [b for _, b in pairs])
    result = {
        "panels": distinct(panels) or [""],
        "groups": distinct(groups) or [""],
        "series": out,
    }
    if eis is not None:
        errs = {}
        for key, pts in epoints.items():
            pts = sorted(pts, key=lambda t: t[0])
            errs[key] = ([a for a, _, _ in pts], [b for _, b, _ in pts], [c for _, _, c in pts])
        result["errs"] = errs
    return result


def trend_units(d, p, g, y):
    """这一条（分面, 分组, y 列）下每个个体一条序列：`[(个体, xs, vals)]`（没有个体列时只有一条，个体为空串）。"""
    return [(k[3], xs, vals) for k, (xs, vals) in d["series"].items() if k[:3] == (p, g, y)]


def trend_pool(d, p, g, y):
    """把各个体的序列并起来（按 x 稳定排序）：汇总、散点、拟合、水平线都用它。"""
    pairs = []
    for _, xs, vals in trend_units(d, p, g, y):
        pairs += list(zip(xs, vals))
    pairs.sort(key=lambda t: t[0])
    return [a for a, _ in pairs], [b for _, b in pairs]


def trend_error_points(d, p, g, y):
    """误差线取自现成的误差列：这一条（分面 p、分组 g、y 列）里每个有误差值的点 `(x, y, 误差)`；误差是空 / NaN 的点不出现在这里（点仍由点 / 线那一层画出来）。"""
    xs, ys, errs = d["errs"].get((p, g, y), ([], [], []))
    keep = [(a, b, c) for a, b, c in zip(xs, ys, errs) if c == c]
    return [k[0] for k in keep], [k[1] for k in keep], [k[2] for k in keep]


def finite_pairs(xs, vals):
    keep = [(a, b) for a, b in zip(xs, vals) if b == b]
    return [a for a, _ in keep], [b for _, b in keep]


def line_xy(xs, vals):
    """逐点折线的数据：全是 NaN（没有一个点可画）→ None。"""
    return (xs, vals) if any(v == v for v in vals) else None


def isolated_idx(vals):
    """孤立的有效位置的下标：自己有值、前后都没有（缺失或到头）。折线在这里画不出线段，要靠标记让它可见；
    给 `markevery` 用（只标这几个点，别给整条线加标记）。"""
    n = len(vals)
    return [
        i
        for i, v in enumerate(vals)
        if v == v
        and (i == 0 or vals[i - 1] != vals[i - 1])
        and (i == n - 1 or vals[i + 1] != vals[i + 1])
    ]


def trend_centers(pool, summary):
    """每个不同的 x 一个汇总值：`(xs, 中心, 下限, 上限)`；这个 x 上没有有效值 → 中心 NaN（线在这里断开）。"""
    xs, vals = pool
    by_x = {}
    for a, b in zip(xs, vals):
        by_x.setdefault(a, [])
        if b == b:
            by_x[a].append(b)
    ux = sorted(by_x)
    cols = [summarize(by_x[a], summary) for a in ux]
    return ux, [c[0] for c in cols], [c[1] for c in cols], [c[2] for c in cols]


def band_xy(xs, lower, upper):
    """误差带的数据：**保留缺失位置**（上下界任一为 NaN → 两个都置 NaN），`fill_between` 在 NaN 处把带断开成几段，与汇总线在
    同样的位置断开——不许把没有观测的区间两侧连起来；没有一个位置能画 → None。"""
    ok = [lo == lo and hi == hi for lo, hi in zip(lower, upper)]
    if not any(ok):
        return None
    nan = math.nan
    return (
        list(xs),
        [lo if k else nan for lo, k in zip(lower, ok)],
        [hi if k else nan for hi, k in zip(upper, ok)],
    )


def error_xy(xs, centers, lower, upper):
    keep = [
        (a, c, c - lo, hi - c)
        for a, c, lo, hi in zip(xs, centers, lower, upper)
        if lo == lo and hi == hi
    ]
    return [k[0] for k in keep], [k[1] for k in keep], [k[2] for k in keep], [k[3] for k in keep]


def fit_segment(pool, logx=False, logy=False):
    """最小二乘直线（描述性）：点不够或 x 全相同 → None。在**画出来的坐标**里拟合：对数轴那一维先取 log10 再拟合，
    再换回数据值——两轴同为线性或同为对数时直线在图上仍是直线，取数据 x 范围两端两个点；只有一维是对数时它在图上是曲线，
    沿 x 取 50 个点。对数轴上有 0 或负数 → None。"""
    xs, ys = finite_pairs(*pool)
    if (logx and any(x <= 0 for x in xs)) or (logy and any(y <= 0 for y in ys)):
        return None
    tx = [math.log10(x) for x in xs] if logx else xs
    ty = [math.log10(y) for y in ys] if logy else ys
    fit = linear_fit(tx, ty)
    if fit is None:
        return None
    a, b = fit
    t0, t1 = min(tx), max(tx)
    n = 2 if logx == logy else 50
    ts = [t0 + (t1 - t0) * i / (n - 1) for i in range(n)]
    fx = [10.0**t if logx else t for t in ts]
    fy = [a + b * t for t in ts]
    return fx, [10.0**v if logy else v for v in fy]


def hline_segment(pool, summary):
    """整条序列一个汇总值的水平线，横跨数据的 x 范围；没有有效值 → None。"""
    xs, ys = finite_pairs(*pool)
    if not ys:
        return None
    c = summarize(ys, summary)[0]
    return [min(xs), max(xs)], [c, c]


def scott_bandwidth(vals):
    """核密度的带宽规则（全产品只有这一条）：Scott 规则 `带宽 = 样本标准差 × n^(-1/5)`；标准差为 0（或 n < 2）时退到
    `|均值| × 0.05`，均值也是 0 就取 1。"""
    n = len(vals)
    sd = sd_of(vals)
    return sd * n ** (-0.2) if sd == sd and sd > 0 else (abs(mean_of(vals)) * 0.05 or 1.0)


def relationship_data(header, rows, x, y, group, facet):
    """每个（分面, 分组）里 x、y 都是有限数的点（行序）；分组 / 分面为空的行不画；x 或 y 不是数（空、NaN、文字）的行不画。"""
    xi, yi = header.index(x), header.index(y)
    gi = header.index(group) if group else None
    fi = header.index(facet) if facet else None
    panels, groups, pairs = [], [], {}
    for r in rows:
        g = r[gi].strip() if gi is not None else ""
        p = r[fi].strip() if fi is not None else ""
        if (gi is not None and not g) or (fi is not None and not p):
            continue
        kx, vx = parse_cell(r[xi])
        ky, vy = parse_cell(r[yi])
        if kx != "numeric" or ky != "numeric":
            continue
        panels.append(p)
        groups.append(g)
        xs, ys = pairs.setdefault((p, g), ([], []))
        xs.append(vx)
        ys.append(vy)
    return {"panels": distinct(panels) or [""], "groups": distinct(groups) or [""], "pairs": pairs}


def relationship_pairs(d, p, g):
    return d["pairs"].get((p, g), ([], []))


def all_values(d):
    """整张图里的全部有效值（各分面、各分组并起来）：直方图的分箱按它定，各组共用同一组分箱才可比。"""
    return [v for vs in d["cells"].values() for v in vs]


def pooled_values(d, p, g):
    """这一格（分面 p、分组 g）里的全部值（并起各类别）。"""
    return [v for (pp, c, gg), vs in d["cells"].items() if pp == p and gg == g for v in vs]


def hist_edges(vals):
    """直方图的分箱规则（全产品只有这一条）：Freedman–Diaconis——箱宽 `2 × IQR × n^(-1/3)`，箱数 = 向上取整(范围 / 箱宽)，
    限制在 1–50；IQR 为 0 时退到 Sturges（箱数 = ceil(log2 n) + 1）；全部值相同则取以该值为中心、宽 1 的一个箱。
    箱边在数据范围内等分，返回 `箱数 + 1` 个边。"""
    s = sorted(vals)
    n = len(s)
    lo, hi = s[0], s[-1]
    if hi == lo:
        return [lo - 0.5, lo + 0.5]
    iqr = quantile(s, 0.75) - quantile(s, 0.25)
    width = 2 * iqr * n ** (-1 / 3)
    bins = math.ceil((hi - lo) / width) if width > 0 else math.ceil(math.log2(n)) + 1
    bins = max(1, min(50, bins))
    return [lo + (hi - lo) * i / bins for i in range(bins + 1)]


def hist_counts(vals, edges):
    """每个箱里的个数：箱左闭右开，最后一个箱右端也算在内（与 numpy 同一约定）。"""
    counts = [0] * (len(edges) - 1)
    for v in vals:
        counts[min(max(bisect.bisect_right(edges, v) - 1, 0), len(counts) - 1)] += 1
    return counts


def hist_heights(counts, n, width, density):
    """柱高：个数；`density` 为真时换成概率密度 `个数 / (n × 箱宽)`（与密度曲线叠画时用，面积为 1）。"""
    return [c / (n * width) for c in counts] if density else [float(c) for c in counts]


def density_curve(vals, points=100):
    """高斯核密度估计（带宽 `scott_bandwidth`），在 `[最小值 - 3 × 带宽, 最大值 + 3 × 带宽]` 上取 `points` 个点：
    `(网格, 概率密度)`，面积约为 1。"""
    n = len(vals)
    bw = scott_bandwidth(vals)
    lo, hi = min(vals) - 3 * bw, max(vals) + 3 * bw
    grid = [lo + (hi - lo) * i / (points - 1) for i in range(points)]
    norm = n * bw * math.sqrt(2 * math.pi)
    return grid, [
        math.fsum(math.exp(-0.5 * ((g - v) / bw) ** 2) for v in vals) / norm for g in grid
    ]


def ecdf_xy(vals):
    """经验累积分布的阶梯：从 `(最小值, 0)` 起，把值排序后第 i 个值处升到 `i / n`（逐点，不分箱、不合并重复）。"""
    s = sorted(vals)
    n = len(s)
    return [s[0]] + s, [0.0] + [(i + 1) / n for i in range(n)]


def bin_update(b, yv, row):
    """把一行（`row = (行序号, 单元格)`，`yv` = 各 y 列的有限数值或 None）并进箱 `b` 的 y 角色：每个 y 列记最小 / 最大值所在行。
    严格比较、行序号递增，所以并列时先出现的赢——与 `bin_merge` 的并列规则（行序号小的赢）一致。"""
    for j in range(len(yv)):
        v = yv[j]
        if v is None:
            continue
        o = 4 + 4 * j
        if b[o] is None or v < b[o]:
            b[o], b[o + 1] = v, row
        if b[o + 2] is None or v > b[o + 2]:
            b[o + 2], b[o + 3] = v, row


def bin_merge(a, b, ny):
    """两个相邻箱并成一个（箱宽翻倍时）：每个角色取两边更极端的；并列取行序号小的。结果只取决于两个箱里的行，与并入的先后无关。"""
    out = list(a)
    if b[0] < a[0] or (b[0] == a[0] and b[1][0] < a[1][0]):
        out[0], out[1] = b[0], b[1]
    if b[2] > a[2] or (b[2] == a[2] and b[3][0] < a[3][0]):
        out[2], out[3] = b[2], b[3]
    for j in range(ny):
        o = 4 + 4 * j
        if b[o] is not None and (
            a[o] is None or b[o] < a[o] or (b[o] == a[o] and b[o + 1][0] < a[o + 1][0])
        ):
            out[o], out[o + 1] = b[o], b[o + 1]
        if b[o + 2] is not None and (
            a[o + 2] is None
            or b[o + 2] > a[o + 2]
            or (b[o + 2] == a[o + 2] and b[o + 3][0] < a[o + 3][0])
        ):
            out[o + 2], out[o + 3] = b[o + 2], b[o + 3]
    return out


def bin_rows(b, ny):
    """一个箱要留下的行：最左 / 最右（按 x）、每个 y 列的最小 / 最大。"""
    out = [b[1], b[3]]
    for j in range(ny):
        o = 4 + 4 * j
        out += [s for s in (b[o + 1], b[o + 3]) if s is not None]
    return out


def reduce_trend(header, body, spec):
    """流式缩减一张大表给「趋势」图（折线 / 阶梯 / 点）用：`(留下的行, 信息)`。行是原文单元格（与读表读出来的行同形），按文件顺序；
    下游的 `trend_data` 与小表一字不差地吃这些行。

    **做法**：行按（分面, 分组）分系列，与 `trend_data` 同口径（分组 / 分面为空的行不画；x 不是值的行不画）；每个系列在 **x 值**上分箱
    （不是文件里的位置：未排序、多条交错的序列照样对）：箱宽是 2 的幂、起点是该系列第一行的 x，箱数超过 `spec["bins"]` 时箱宽翻倍并箱
    （一遍扫完，不要先知道 x 的范围）。每个箱留下 最左 / 最右 的行与每个 y 列取最小 / 最大值的行（上下包络），所以
    **每个 y 的全局最小 / 最大、x 的两端都原样在图上**。
    **断开**（`spec["lines"]`，有折线 / 阶梯层时）：折线在 y 不是数的地方断开，所以每个系列每个 y 列里**每一段**缺失（夹在两个有限值之间的连续非数行）
    各留下它的第一行——这样留下的任意两个相邻点之间，只要原数据在它们之间断开过，就一定有一条断开标记；每个系列每个 y 列至多留 `spec["gap_max"]`
    段，更多就不再留并标 `gap_over`（调用方拒绝这张折线，不画一条会把断开连起来的线）。系列数超过 `spec["series_max"]` →
    `ValueError("reduce_series_overflow")`（数据与出备选时不一样了，不悄悄多画）。
    `信息`：读到的行数、x 不是值的行数与前 100 个行号、每个 y 列的（有限数个数, 最小, 最大）——整表上的独立累计，父进程拿它与概览扫描的
    统计对账；`mono`：每个系列的 x 是否按文件顺序不减；`dup`：某个 y 列在同一系列里是否有两个有限观测的 x 相同（只数 x 与该 y 都有限的行，
    与小表的规则同口径；只在 `mono` 时可信）；`x_counts`：每个有（x 与第一个 y 都有限的）观测的系列的不同 x 个数（封顶 4）；
    `ords`：留下的行的行序号；`gap_runs` / `gap_over`：断开的段数 / 是否超过上限；`grid`：每个系列最终的箱（起点, 箱宽）。"""
    xi = header.index(spec["x"])
    yis = [header.index(y) for y in spec["ys"]]
    kis = [header.index(k) for k in spec["keys"]]
    x_is_date = spec["date"]
    nb = spec["bins"]
    smax = spec["series_max"]
    lines = spec.get("lines", False)
    gap_max = spec.get("gap_max", 0)
    ny = len(yis)
    series = {}
    gap_rows = {}
    gap_runs = 0
    gap_over = False
    n_rows = 0
    x_invalid = 0
    key_empty = 0  # 横轴有值、但分组 / 分面 / 个体那一格是空的行（归不到任何一条线 / 一组点里）
    y_invalid = 0  # 只有散点类会加：横轴有值、纵轴不是数的行
    examples = []
    ystat = [[0, None, None] for _ in yis]
    for ln, r in body:
        n_rows += 1
        yv = [None] * ny
        for j in range(ny):
            kind, v = parse_cell(r[yis[j]])
            if kind == "numeric":
                yv[j] = v
                s = ystat[j]
                s[0] += 1
                if s[1] is None:
                    s[1] = s[2] = v
                elif v < s[1]:
                    s[1] = v
                elif v > s[2]:
                    s[2] = v
        if x_is_date:
            dv = parse_when(r[xi])
            xv = date_number(dv) if dv is not None else None
        else:
            kind, v = parse_cell(r[xi])
            xv = v if kind == "numeric" else None
        if xv is None:
            x_invalid += 1
            if len(examples) < 100:
                examples.append(ln)
            continue
        key = tuple(r[k].strip() for k in kis)
        if "" in key:
            key_empty += 1
            if len(examples) < 100:
                examples.append(ln)
            continue
        st = series.get(key)
        if st is None:
            if len(series) >= smax:
                raise ValueError("reduce_series_overflow")
            e = math.frexp(abs(xv))[1] if xv else 0
            st = series[key] = {
                "w": 2.0 ** (e - 52),
                "o": xv,
                "bins": {},
                "prev": None,
                "mono": True,
                "pv": [None] * ny,
                "dup": False,
                "xs": set(),
                "seen": [False] * ny,
                "ingap": [False] * ny,
                "gaps": [0] * ny,
            }
        prev = st["prev"]
        if prev is not None and xv < prev:
            st["mono"] = False
        st["prev"] = xv
        pv = st["pv"]
        for j in range(ny):
            if yv[j] is not None:
                if pv[j] is not None and xv == pv[j]:
                    st["dup"] = True
                pv[j] = xv
        if yv[0] is not None and len(st["xs"]) < 4:
            st["xs"].add(xv)
        row = (n_rows, r)
        if lines:
            for j in range(ny):
                if yv[j] is None:
                    if st["seen"][j] and not st["ingap"][j]:
                        st["ingap"][j] = True
                        gap_runs += 1
                        if st["gaps"][j] < gap_max:
                            st["gaps"][j] += 1
                            gap_rows[n_rows] = r
                        else:
                            gap_over = True
                else:
                    st["seen"][j] = True
                    st["ingap"][j] = False
        bins = st["bins"]
        k = math.floor((xv - st["o"]) / st["w"])
        b = bins.get(k)
        if b is None:
            b = bins[k] = [xv, row, xv, row] + [None] * (4 * ny)
            bin_update(b, yv, row)
            while len(bins) > nb:
                st["w"] *= 2.0
                merged = {}
                for kk, bb in bins.items():
                    nk = kk // 2
                    cur = merged.get(nk)
                    merged[nk] = bb if cur is None else bin_merge(cur, bb, ny)
                bins = st["bins"] = merged
            continue
        if xv < b[0]:
            b[0], b[1] = xv, row
        if xv > b[2]:
            b[2], b[3] = xv, row
        bin_update(b, yv, row)
    kept = dict(gap_rows)
    for st in series.values():
        for b in st["bins"].values():
            for slot in bin_rows(b, ny):
                kept[slot[0]] = slot[1]
    ords = sorted(kept)
    rows = [kept[i] for i in ords]
    counts = [len(s["xs"]) for s in series.values() if s["xs"]]
    info = {
        "rows": n_rows,
        "kept": len(rows),
        "ords": ords,
        "x_invalid": x_invalid,
        "key_empty": key_empty,
        "y_invalid": y_invalid,
        "examples": examples,
        "series": len(series),
        "y": [tuple(s) for s in ystat],
        "mono": all(s["mono"] for s in series.values()),
        "dup": any(s["dup"] for s in series.values()),
        "x_counts": counts,
        "bins": max((len(s["bins"]) for s in series.values()), default=0),
        "gap_runs": gap_runs,
        "gap_over": gap_over,
        "grid": {k: (s["o"], s["w"]) for k, s in series.items()},
    }
    return rows, info


def reduce_relationship(header, body, spec):
    """流式缩减一张大表给「两个量的关系」图（散点）用：`(留下的行, 信息)`。系列 = （分面, 分组），与 `relationship_data` 同口径（分组 / 分面为空、
    x 或 y 不是有限数的行不画）。每个系列留下 **等距抽样 + 四个极值点**：等距抽样 = 该系列第 0, K, 2K… 个有效点（K 是 2 的幂，留下的超过
    `spec["points"]` 就翻倍并丢掉不再满足的，一遍扫完、不要先知道行数）；极值点 = x 与 y 各自的最小 / 最大所在行（并列取先出现的），
    所以坐标范围与离群点照实在图上。系列数超过 `spec["series_max"]` → `ValueError("reduce_series_overflow")`。`信息`：读到的行数、x 不是有限数的行数与前
    100 个行号、x 与 y 在**整表**上的（有限数个数, 最小, 最大）（独立累计，父进程对账用）。"""
    xi = header.index(spec["x"])
    yi = header.index(spec["ys"][0])
    kis = [header.index(k) for k in spec["keys"]]
    cap = spec["points"]
    smax = spec["series_max"]
    series = {}
    n_rows = 0
    x_invalid = 0
    key_empty = 0  # 横轴有值、但分组 / 分面 / 个体那一格是空的行（归不到任何一条线 / 一组点里）
    y_invalid = 0  # 只有散点类会加：横轴有值、纵轴不是数的行
    examples = []
    xstat = [0, None, None]
    ystat = [0, None, None]
    for ln, r in body:
        n_rows += 1
        kx, vx = parse_cell(r[xi])
        ky, vy = parse_cell(r[yi])
        if kx == "numeric":
            xstat[0] += 1
            if xstat[1] is None:
                xstat[1] = xstat[2] = vx
            elif vx < xstat[1]:
                xstat[1] = vx
            elif vx > xstat[2]:
                xstat[2] = vx
        else:
            x_invalid += 1
            if len(examples) < 100:
                examples.append(ln)
        if ky == "numeric":
            ystat[0] += 1
            if ystat[1] is None:
                ystat[1] = ystat[2] = vy
            elif vy < ystat[1]:
                ystat[1] = vy
            elif vy > ystat[2]:
                ystat[2] = vy
        if kx != "numeric" or ky != "numeric":
            if kx == "numeric":  # 横轴有值、纵轴没有：这个点也画不出来（横轴不是值的上面已经记过）
                y_invalid += 1
                if len(examples) < 100:
                    examples.append(ln)
            continue
        key = tuple(r[k].strip() for k in kis)
        if "" in key:
            key_empty += 1
            if len(examples) < 100:
                examples.append(ln)
            continue
        st = series.get(key)
        if st is None:
            if len(series) >= smax:
                raise ValueError("reduce_series_overflow")
            st = series[key] = {"n": 0, "k": 1, "kept": [], "ext": [None] * 4}
        i = st["n"]
        st["n"] = i + 1
        row = (n_rows, r)
        if i % st["k"] == 0:
            st["kept"].append((i, row))
            while len(st["kept"]) > cap:
                st["k"] *= 2
                st["kept"] = [t for t in st["kept"] if t[0] % st["k"] == 0]
        ext = st["ext"]
        if ext[0] is None or vx < ext[0][0]:
            ext[0] = (vx, row)
        if ext[1] is None or vx > ext[1][0]:
            ext[1] = (vx, row)
        if ext[2] is None or vy < ext[2][0]:
            ext[2] = (vy, row)
        if ext[3] is None or vy > ext[3][0]:
            ext[3] = (vy, row)
    kept = {}
    for st in series.values():
        for _i, slot in st["kept"]:
            kept[slot[0]] = slot[1]
        for e in st["ext"]:
            if e is not None:
                kept[e[1][0]] = e[1][1]
    ords = sorted(kept)
    rows = [kept[i] for i in ords]
    info = {
        "rows": n_rows,
        "kept": len(rows),
        "ords": ords,
        "x_invalid": x_invalid,
        "key_empty": key_empty,
        "y_invalid": y_invalid,
        "examples": examples,
        "series": len(series),
        "x": tuple(xstat),
        "y": [tuple(ystat)],
        "valid": min((s["n"] for s in series.values()), default=0),
        "strides": {k: s["k"] for k, s in series.items()},
    }
    return rows, info


def tick_rows(body, raw, progress):
    """透传 `body`，每 65536 行调一次 `progress(已读字节)`（父进程的进度 / 取消检查点；脚本里不传，不经过这里）。"""
    n = 0
    for item in body:
        n += 1
        if not n & 0xFFFF:
            progress(raw.tell())
        yield item


def reduce_file(
    path, delimiter, header_row, units_row, codec, spec, progress=None, no_header=False, tags=None
):
    """大表文件 → `(表头, 缩减后的行, 信息)`：流式读（`iter_table`，读法与小表同一份）+ 按 `spec["kind"]` 缩减。`codec` 是 Python 的 codec 名
    （由父进程按文件定下、以字面量写进脚本，脚本不探测）。`progress`：可选的 `f(已读字节)`，父进程用它报进度并在取消时抛异常。"""
    with open(path, "rb") as raw, io.TextIOWrapper(raw, encoding=codec, newline="") as fh:
        header, body = iter_table(fh, delimiter, header_row, units_row, no_header, tags)
        if progress is not None:
            body = tick_rows(body, raw, progress)
        if spec["kind"] == "trend":
            rows, info = reduce_trend(header, body, spec)
        elif spec["kind"] == "relationship":
            rows, info = reduce_relationship(header, body, spec)
        else:
            raise ValueError("reduce_kind_unsupported")
    return header, rows, info


def read_reduced(path, delimiter, header_row, units_row, codec, spec, no_header=False, tags=None):
    """生成的脚本在大表上读表的那一句：`(表头, 缩减后的行)`；之后与小表同一份画图代码。"""
    return reduce_file(
        path, delimiter, header_row, units_row, codec, spec, no_header=no_header, tags=tags
    )[:2]


def pick_fonts(latin, cjk):
    """从候选里各挑**第一个本机真有的**（常规与粗体字重都在）字体（拉丁文一个、中文回退一个）：整张候选清单都塞进 `font.family` 会让
    matplotlib 为每个缺字重 / 缺字体的名字各报一条 findfont 警告。"""
    from matplotlib import font_manager

    weights = {}
    for f in font_manager.fontManager.ttflist:
        weights.setdefault(f.name, set()).add(font_manager.weight_dict.get(f.weight, f.weight))
    have = {
        n for n, w in weights.items() if 400 in w and 700 in w
    }  # 常规与粗体都有的才用（轴标题是粗体）
    return [
        next(n for n in names if n in have)
        for names in (latin, cjk)
        if any(n in have for n in names)
    ]


def legend_hits_data(ax, leg, pad=1.0):
    """图例有没有压到这个坐标区里画的数据（线、点、柱 / 箱、填充带）。图例一侧取**真正挡住数据的东西**（与预检同一口径：`docs/sciviz/validation-spec.md` V-011「图例一侧的取法（与数据出图摆放共用）」）：
    画了不透明底框的，整块框都算（图例画在数据上面，框里的空白也把线盖住了）；没有底框或底框全透明的，只算每条文字和每个色块
    各自的外接框——空白处压着线不算。数据一侧用真实几何。调用前图要先排过版（`fig.draw_without_rendering()`）。"""
    from matplotlib.collections import PathCollection, PolyCollection
    from matplotlib.transforms import Bbox

    # 「有框且不透明」= `frameon` 为真且实际画出来的框颜色 alpha > 0（matplotlib 的 framealpha 直接替换颜色里的 alpha）
    if leg.get_frame_on() and leg.get_frame().get_facecolor()[3] > 0:
        boxes = [leg.get_window_extent()]
    else:
        handles = getattr(leg, "legend_handles", None) or leg.legendHandles
        boxes = [t.get_window_extent() for t in leg.get_texts() if t.get_text()]
        boxes += [h.get_window_extent() for h in handles]
    boxes = [
        Bbox.from_extents(b.x0 - pad, b.y0 - pad, b.x1 + pad, b.y1 + pad)
        for b in boxes
        if b.width > 0 and b.height > 0
    ]
    if not boxes:
        return False

    def path_hits(path, transform, filled):
        shown = transform.transform_path(path)
        return any(shown.intersects_bbox(b, filled=filled) for b in boxes)

    def points_hit(points, radius):
        return any(
            b.x0 - radius <= x <= b.x1 + radius and b.y0 - radius <= y <= b.y1 + radius
            for x, y in points
            for b in boxes
        )

    scale = ax.figure.dpi / 72.0
    for line in ax.lines:
        if not line.get_visible():
            continue
        if line.get_linestyle() not in ("None", "none", " ", ""):
            if path_hits(line.get_path(), line.get_transform(), False):
                return True
        if line.get_marker() not in ("None", "none", " ", "", None):
            pts = line.get_transform().transform(line.get_xydata())
            if points_hit(pts, line.get_markersize() * scale / 2):
                return True
    for col in ax.collections:
        if not col.get_visible():
            continue
        if isinstance(col, PathCollection):  # 散点：一个记号形状 + 一批位置
            sizes = col.get_sizes()
            radius = (max(sizes) ** 0.5 if len(sizes) else 3.0) * scale / 2
            if points_hit(col.get_offset_transform().transform(col.get_offsets()), radius):
                return True
        else:  # 填充带 / 小提琴（PolyCollection，哪怕只有一块）按填充路径；线段集合（误差线的帽）按线段
            filled = isinstance(col, PolyCollection)
            if any(path_hits(path, col.get_transform(), filled) for path in col.get_paths()):
                return True
    for patch in ax.patches:
        if patch.get_visible() and path_hits(patch.get_path(), patch.get_transform(), True):
            return True
    return False


def build_legend(ax, loc=None, outside=False, fontsize=None):
    """照原来的条目重建这个坐标区的图例（色块、间距跟着字号走）。`outside`：放到坐标区正上方，列数取「宽度不超过坐标区」的最大值。"""
    old = ax.get_legend()
    handles = getattr(old, "legend_handles", None) or old.legendHandles
    labels = [t.get_text() for t in old.get_texts()]
    size = fontsize if fontsize is not None else old.get_texts()[0].get_fontsize()
    frame = old.get_frame_on()
    if not outside:
        return ax.legend(handles, labels, loc=loc or "best", fontsize=size, frameon=frame)
    leg = None
    for ncol in range(len(labels), 0, -1):
        leg = ax.legend(
            handles,
            labels,
            loc="lower left",
            bbox_to_anchor=(0.0, 1.02),
            borderaxespad=0.0,
            ncol=ncol,
            fontsize=size,
            frameon=frame,
        )
        ax.figure.draw_without_rendering()
        if leg.get_window_extent().width <= ax.bbox.width + 1:
            break
    return leg


def place_legends(fig):
    """每个坐标区的图例：**图内放得下就放图内**（现在的位置不压数据就不动；压了就把图内几个位置挨个试，第一个不压的就用），
    **都放不下才挪到图外**——坐标区正上方排成一行（一行排不下就换行，宽度不超过坐标区），之后的 `tight_layout()` 会给它让出地方。
    「压到」的判法在 `legend_hits_data`（无底框时只看文字和色块，有不透明底框时看整块框）。返回挪到图外的坐标区（退字号时照同样的摆法重建）。"""
    inside = (
        "upper right",
        "upper left",
        "lower right",
        "lower left",
        "center right",
        "center left",
        "upper center",
        "lower center",
    )
    outside = []
    for ax in fig.axes:
        leg = ax.get_legend()
        if leg is None or not leg.get_texts():
            continue
        fig.draw_without_rendering()
        if not legend_hits_data(ax, leg):
            continue
        for loc in inside:
            leg = build_legend(ax, loc=loc)
            fig.draw_without_rendering()
            if not legend_hits_data(ax, leg):
                break
        else:
            build_legend(ax, outside=True)
            outside.append(ax)
    return outside


def fit_fonts(fig, floor=None, step=0.5):
    """排完版后的收尾：先摆图例（`place_legends`：图内放得下就图内，放不下挪到图外），再在给了 `floor`（期刊的字号下限）时，
    让**同一类文字一起**往下退字号，直到互不干涉或退到下限为止。三类各自一个字号：刻度数字、轴标题（含子图标题）、图例。
    判「干涉」：相邻刻度数字的框相交；轴标题 / 图例伸出了图的边界；图外的图例比坐标区还宽，或高过坐标区的四分之一。退的是整类（所有子图一起），
    所以同一类对象的字号始终一致；一类退到下限还干涉就不再动它。每退一步重新 `tight_layout()`。"""
    outside = place_legends(fig)
    if outside:
        fig.tight_layout()
    if floor is None:
        return

    def roles():
        ticks, labels, legends = [], [], []
        for ax in fig.axes:
            ticks += [t for t in ax.get_xticklabels() + ax.get_yticklabels() if t.get_text()]
            labels += [t for t in (ax.xaxis.label, ax.yaxis.label, ax.title) if t.get_text()]
        for leg in [*fig.legends, *(ax.get_legend() for ax in fig.axes)]:
            if leg is not None:
                legends += [t for t in leg.get_texts() if t.get_text()]
        return {"tick": ticks, "label": labels, "legend": legends}

    def beyond(b, whole):
        return (
            b.x0 < whole.x0 - 1 or b.y0 < whole.y0 - 1 or b.x1 > whole.x1 + 1 or b.y1 > whole.y1 + 1
        )

    def crowded():
        fig.draw_without_rendering()
        whole = fig.bbox
        bad = set()
        for ax in fig.axes:
            for axis in (ax.xaxis, ax.yaxis):
                boxes = [
                    t.get_window_extent()
                    for t in axis.get_ticklabels()
                    if t.get_visible() and t.get_text()
                ]
                if any(a.overlaps(b) for a, b in zip(boxes, boxes[1:])):
                    bad.add("tick")
            for t in (ax.xaxis.label, ax.yaxis.label, ax.title):
                if t.get_text() and beyond(t.get_window_extent(), whole):
                    bad.add("label")
            leg = ax.get_legend()
            if leg is not None:
                b = leg.get_window_extent()
                tall = (
                    ax in outside and b.height > 0.25 * ax.bbox.height
                )  # 图外的图例把坐标区挤扁了
                if beyond(b, whole) or tall or (ax in outside and b.width > ax.bbox.width + 1):
                    bad.add("legend")
        for leg in fig.legends:
            if beyond(leg.get_window_extent(), whole):
                bad.add("legend")
        return bad

    for _ in range(200):
        bad = crowded()
        moved = False
        texts = roles()
        for role in sorted(bad):
            size = max((t.get_fontsize() for t in texts[role]), default=0.0)
            if size - step < floor - 1e-9:
                continue
            if role == "legend":
                for ax in fig.axes:
                    if ax.get_legend() is not None and ax.get_legend().get_texts():
                        build_legend(ax, outside=ax in outside, fontsize=size - step)
                for leg in fig.legends:
                    for t in leg.get_texts():
                        t.set_fontsize(size - step)
            else:
                for t in texts[role]:
                    t.set_fontsize(size - step)
            moved = True
        if not moved:
            break
        fig.tight_layout()


# ---- begin xlsxread（Tavotto 的 XLSX 读取，原文内嵌）
import datetime as _dt
import hashlib
import posixpath
import re
import xml.etree.ElementTree as ET
import zipfile
import zlib
from dataclasses import dataclass
from pathlib import Path

#: 与 `ai_data_figure` 的上限同一口径（那边 import 这里，所以数在两处各写一份并由测试对拍相等）
MAX_BYTES = 5 * 1024 * 1024
MAX_ROWS = 100_000
MAX_COLUMNS = 64
#: 压缩包成员数 / 声明的解压后总大小 / 单个成员解压上限
MAX_MEMBERS = 1000
MAX_UNZIPPED = 100 * 1024 * 1024
#: Excel 的列上限（XFD）；超了不是合法引用
_MAX_COL = 16384

#: `XlsxError.code` 的稳定码闭集（并进 `ai_data_figure.ERROR_CODES`；前端 `errors:backend.<code>` 有中英文文案）
ERROR_CODES = (
    "data_excel_unsupported",
    "data_xlsx_invalid",
    "data_xlsx_too_large",
    "data_xlsx_unsafe",
    "data_sheet_not_found",
    "data_too_large",
    "data_too_long",
    "data_too_wide",
    "data_unreadable",
)

LEGACY_SUFFIXES = (".xls", ".xlsb")


class XlsxError(ValueError):
    """XLSX 读不了；`code` 在 `ERROR_CODES` 里（构造时校验）。"""

    def __init__(self, code: str, detail: str = ""):
        if code not in ERROR_CODES:
            raise ValueError(f"未登记的 XlsxError 码：{code}")
        super().__init__(f"{code}: {detail}" if detail else code)
        self.code = code


@dataclass(frozen=True)
class SheetInfo:
    name: str
    index: int  # 0 起，工作簿里 `<sheets>` 的顺序（含隐藏表）
    state: str  # visible / hidden / veryHidden

    @property
    def hidden(self) -> bool:
        return self.state != "visible"


# --------------------------------------------------------------------------- XML（防护 + 流式）
_DOCTYPE = re.compile(rb"<!\s*(?:DOCTYPE|ENTITY)", re.IGNORECASE)
_XML_DECL_ENC = re.compile(rb"""^<\?xml[^>]*?encoding\s*=\s*["']([^"']+)["']""", re.IGNORECASE)
_NS = re.compile(r"^\{[^}]*\}")


def _local(tag: str) -> str:
    return _NS.sub("", tag)


def _check_xml_bytes(data: bytes) -> None:
    if b"\x00" in data[:4] or data.startswith((b"\xff\xfe", b"\xfe\xff")):
        raise XlsxError("data_xlsx_unsafe", "non-utf8-xml")
    body = data[3:] if data.startswith(b"\xef\xbb\xbf") else data
    m = _XML_DECL_ENC.match(body)
    if m and m.group(1).lower() not in (b"utf-8", b"utf8"):
        raise XlsxError("data_xlsx_unsafe", "non-utf8-xml")
    if _DOCTYPE.search(data):
        raise XlsxError("data_xlsx_unsafe", "doctype")


def _iter_xml(data: bytes):
    """`(event, elem)`（start / end）流；先过 `_check_xml_bytes`；语法错误 → `data_xlsx_invalid`。"""
    _check_xml_bytes(data)
    parser = ET.XMLPullParser(events=("start", "end"))
    try:
        for i in range(0, len(data), 1 << 16):
            parser.feed(data[i : i + (1 << 16)])
            yield from parser.read_events()
        parser.close()
        yield from parser.read_events()
    except ET.ParseError:
        raise XlsxError("data_xlsx_invalid", "xml") from None


def _parse_small(data: bytes) -> ET.Element:
    """小文件（workbook / rels / styles / sharedStrings 之外的整树解析）：同样的防护，整树返回。"""
    _check_xml_bytes(data)
    try:
        return ET.fromstring(data)
    except ET.ParseError:
        raise XlsxError("data_xlsx_invalid", "xml") from None


# --------------------------------------------------------------------------- 日期
#: 内置数字格式号里含年 / 日的（18–21 / 32–35 / 45–47 是纯时间，不在内）
_BUILTIN_DATE_FMT = frozenset({14, 15, 16, 17, 22, 27, 28, 29, 30, 31, 36}) | frozenset(
    range(50, 59)
)
_FMT_STRIP = re.compile(r'"[^"]*"|\[[^\]]*\]|\\.|_.|\*.')


def _is_date_format(code: str) -> bool:
    c = _FMT_STRIP.sub("", code.split(";")[0])
    if c.lower() == "general":
        return False
    if re.search(r"\[\s*[hms]+\s*\]", code, re.IGNORECASE):
        return False
    return re.search(r"[yd]", c, re.IGNORECASE) is not None


def _serial_to_text(raw: str, date1904: bool) -> str:
    """日期格里的数值 → ISO 文本；转不了（负数、0、假 1900-02-29、越界、非数）保持原文。"""
    try:
        v = float(raw)
    except ValueError:
        return raw
    if v < 1 or v >= 3_000_000:
        return raw
    days = int(v)
    frac = v - days
    try:
        if date1904:
            d = _dt.date(1904, 1, 1) + _dt.timedelta(days=days)
        elif days < 60:
            d = _dt.date(1899, 12, 31) + _dt.timedelta(days=days)
        elif days == 60:
            return raw
        else:
            d = _dt.date(1899, 12, 30) + _dt.timedelta(days=days)
    except OverflowError:
        return raw
    if frac < 1e-9:
        return d.isoformat()
    secs = round(frac * 86400)
    if secs >= 86400:  # 23:59:59.9999 进位
        try:
            d += _dt.timedelta(days=1)
        except OverflowError:
            return raw
        secs = 0
    t = _dt.time(secs // 3600, secs % 3600 // 60, secs % 60)
    return f"{d.isoformat()}T{t.isoformat()}"


# --------------------------------------------------------------------------- 工作簿
def _int_or_none(text: str | None) -> int | None:
    try:
        return int(text) if text else None
    except ValueError:
        return None


def _col_index(ref: str) -> int | None:
    m = re.match(r"^([A-Za-z]{1,3})(\d+)$", ref)
    if not m:
        return None
    n = 0
    for ch in m.group(1).upper():
        n = n * 26 + ord(ch) - 64
    return n - 1 if 1 <= n <= _MAX_COL else None


def _row_index(ref: str) -> int | None:
    m = re.match(r"^[A-Za-z]{1,3}(\d+)$", ref)
    return int(m.group(1)) if m else None


def _text_of(si: ET.Element) -> str:
    """`<si>` / `<is>`：直接的 `<t>` + 各 `<r><t>`；不取 `<rPh>`（拼音注音）。"""
    out = []
    for ch in si:
        tag = _local(ch.tag)
        if tag == "t":
            out.append(ch.text or "")
        elif tag == "r":
            out.extend(t.text or "" for t in ch if _local(t.tag) == "t")
    return "".join(out)


class XlsxBook:
    """打开一个 xlsx：校验压缩包、读工作表清单；共享字符串 / 样式第一次取值时才读。`close()` 或 `with` 用完关。"""

    def __init__(self, path: str | Path):
        p = Path(path)
        try:
            size = p.stat().st_size
            if size > MAX_BYTES:
                raise XlsxError("data_too_large", str(size))
            self.raw_sha256, self.size = _sha256_file(p), size
        except OSError as exc:
            raise XlsxError("data_unreadable", type(exc).__name__) from None
        self.name = p.name
        try:
            self._zf = zipfile.ZipFile(p)
        except (zipfile.BadZipFile, OSError, zlib.error, EOFError, NotImplementedError):
            raise XlsxError("data_xlsx_invalid", "zip") from None
        try:
            self._audit_zip()
            self._load_workbook()
        except BaseException:
            self._zf.close()
            raise
        self._sst: list[str] | None = None
        self._date_xf: list[bool] | None = None

    def __enter__(self) -> "XlsxBook":
        return self

    def __exit__(self, *exc) -> None:
        self.close()

    def close(self) -> None:
        self._zf.close()

    # ---- 压缩包
    def _audit_zip(self) -> None:
        infos = self._zf.infolist()
        if len(infos) > MAX_MEMBERS:
            raise XlsxError("data_xlsx_too_large", f"members={len(infos)}")
        names = [i.filename for i in infos]
        if len(set(names)) != len(names):
            raise XlsxError("data_xlsx_invalid", "duplicate-member")
        if sum(i.file_size for i in infos) > MAX_UNZIPPED:
            raise XlsxError("data_xlsx_too_large", "unzipped")
        if any(i.flag_bits & 0x1 for i in infos):
            raise XlsxError("data_xlsx_invalid", "encrypted")

    def _read(self, member: str, *, required: bool = True) -> bytes | None:
        """读一个成员（只在内存里）；按**实际**读到的字节卡上限，不信声明的 `file_size`。"""
        try:
            info = self._zf.getinfo(member)
        except KeyError:
            if required:
                raise XlsxError("data_xlsx_invalid", f"missing:{member}") from None
            return None
        cap = min(info.file_size, MAX_UNZIPPED)
        try:
            with self._zf.open(info) as fh:
                data = fh.read(cap + 1)
        except (
            zipfile.BadZipFile,
            OSError,
            zlib.error,
            EOFError,
            NotImplementedError,
            RuntimeError,
        ):
            raise XlsxError("data_xlsx_invalid", "member") from None
        if len(data) > cap:
            raise XlsxError("data_xlsx_too_large", "member")
        return data

    # ---- 工作簿清单
    def _load_workbook(self) -> None:
        wb = _parse_small(self._read("xl/workbook.xml"))
        rels = _parse_small(self._read("xl/_rels/workbook.xml.rels"))
        targets: dict[str, tuple[str, str]] = {}
        for r in rels:
            if _local(r.tag) == "Relationship" and r.get("Mode") != "External":
                targets[r.get("Id", "")] = (r.get("Type", ""), r.get("Target", ""))
        self.date1904 = False
        sheets: list[SheetInfo] = []
        self._sheet_member: dict[int, str] = {}
        for el in wb.iter():
            tag = _local(el.tag)
            if tag == "workbookPr":
                self.date1904 = (el.get("date1904") or "").lower() in ("1", "true")
            elif tag == "sheet":
                rid = next((v for k, v in el.attrib.items() if _local(k) == "id"), "")
                typ, tgt = targets.get(rid, ("", ""))
                if not typ.endswith("/worksheet") or not tgt:
                    continue  # 图表页 / 宏表 / 悬空引用：不是表
                member = posixpath.normpath(tgt.lstrip("/") if tgt.startswith("/") else f"xl/{tgt}")
                if member.startswith("..") or member.startswith("/"):
                    raise XlsxError("data_xlsx_invalid", "path")
                state = el.get("state") or "visible"
                if state not in ("visible", "hidden", "veryHidden"):
                    state = "visible"
                idx = len(sheets)
                sheets.append(SheetInfo(el.get("name", ""), idx, state))
                self._sheet_member[idx] = member
        if not sheets:
            raise XlsxError("data_xlsx_invalid", "no-sheet")
        self.sheets: list[SheetInfo] = sheets

    def resolve(self, sheet: str | int | None) -> SheetInfo:
        """`None` = 第一张可见表（没有可见的取第一张）；`int` = 序号（0 起）；`str` = 表名（区分大小写）。"""
        if sheet is None:
            return next((s for s in self.sheets if not s.hidden), self.sheets[0])
        if isinstance(sheet, bool):
            raise XlsxError("data_sheet_not_found")
        if isinstance(sheet, int):
            if 0 <= sheet < len(self.sheets):
                return self.sheets[sheet]
            raise XlsxError("data_sheet_not_found", str(sheet))
        for s in self.sheets:
            if s.name == sheet:
                return s
        raise XlsxError("data_sheet_not_found")

    # ---- 共享字符串 / 样式
    def _shared_strings(self) -> list[str]:
        if self._sst is None:
            out: list[str] = []
            data = self._read("xl/sharedStrings.xml", required=False)
            if data:
                for ev, el in _iter_xml(data):
                    if ev == "end" and _local(el.tag) == "si":
                        out.append(_text_of(el))
                        el.clear()
            self._sst = out
        return self._sst

    def _date_styles(self) -> list[bool]:
        """`cellXfs` 每一项（样式号）是不是日期格式。"""
        if self._date_xf is None:
            flags: list[bool] = []
            data = self._read("xl/styles.xml", required=False)
            if data:
                root = _parse_small(data)
                custom: dict[int, str] = {}
                for el in root.iter():
                    if _local(el.tag) == "numFmt":
                        try:
                            custom[int(el.get("numFmtId", ""))] = el.get("formatCode", "")
                        except ValueError:
                            pass
                for xfs in root:
                    if _local(xfs.tag) != "cellXfs":
                        continue
                    for xf in xfs:
                        try:
                            fid = int(xf.get("numFmtId", "0"))
                        except ValueError:
                            fid = 0
                        flags.append(
                            _is_date_format(custom[fid])
                            if fid in custom
                            else fid in _BUILTIN_DATE_FMT
                        )
            self._date_xf = flags
        return self._date_xf

    # ---- 取值
    def read(self, sheet: str | int | None = None) -> list[list[str]]:
        """一张表的格子 → 行列表（全空行丢掉；每行补齐到「最右一个非空格」的宽度）。行数超 `MAX_ROWS + 1`（含表头）
        → `data_too_long`；非空格子落在第 `MAX_COLUMNS` 列之后 → `data_too_wide`（**在补齐之前**判：稀疏表里一个远在
        XFD 列的格子会把每一行撑到 16384 列，几十 KB 的文件就能吃光内存）。"""
        info = self.resolve(sheet)
        data = self._read(self._sheet_member[info.index])
        sst = self._shared_strings()
        date_xf = self._date_styles()
        rows: list[dict[int, str]] = []
        numbers: list[int] = []
        cur: dict[int, str] | None = None
        cur_no = 0
        last_no = 0
        next_col = 0
        for ev, el in _iter_xml(data):
            tag = _local(el.tag)
            if ev == "start":
                if tag == "row":
                    cur, next_col = {}, 0
                    ref_no = _int_or_none(el.get("r"))
                    cur_no = ref_no if ref_no is not None else last_no + 1
                    last_no = cur_no
                continue
            if tag == "c" and cur is not None:
                ref = el.get("r") or ""
                col = _col_index(ref) if ref else next_col
                if col is None:
                    raise XlsxError("data_xlsx_invalid", "cell-ref")
                next_col = col + 1
                val = self._cell_text(el, sst, date_xf)
                if val != "":
                    if col >= MAX_COLUMNS:
                        raise XlsxError("data_too_wide", str(col + 1))
                    cur[col] = val
                el.clear()
            elif tag == "row" and cur is not None:
                if cur:
                    rows.append(cur)
                    numbers.append(cur_no)
                    if len(rows) > MAX_ROWS + 1:
                        raise XlsxError("data_too_long", str(len(rows)))
                cur = None
                el.clear()
        width = max((max(r) + 1 for r in rows), default=0)
        #: 与返回的行逐项对应的工作表行号（人看到的行号：全空行被丢掉，所以不是下标 + 1）
        self.row_numbers = numbers
        return [[r.get(c, "") for c in range(width)] for r in rows]

    def _cell_text(self, c: ET.Element, sst: list[str], date_xf: list[bool]) -> str:
        t = c.get("t") or "n"
        v = None
        inline = None
        for ch in c:
            tag = _local(ch.tag)
            if tag == "v":
                v = ch.text or ""
            elif tag == "is":
                inline = _text_of(ch)
        if t == "inlineStr":
            return inline if inline is not None else (v or "")
        if v is None:
            return ""  # 没有缓存值的公式 / 空格子
        if t == "s":
            try:
                return sst[int(v)]
            except (ValueError, IndexError):
                raise XlsxError("data_xlsx_invalid", "shared-string-index") from None
        if t == "b":
            return "TRUE" if v.strip() == "1" else "FALSE"
        if t in ("str", "e", "d"):
            return v
        v = v.strip()
        try:
            s_idx = int(c.get("s") or "0")
        except ValueError:
            s_idx = 0
        if 0 <= s_idx < len(date_xf) and date_xf[s_idx]:
            return _serial_to_text(v, self.date1904)
        return v


def _sha256_file(p: Path) -> str:
    h = hashlib.sha256()
    with p.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def list_xlsx_sheets(path: str | Path) -> list[SheetInfo]:
    """工作表清单（含隐藏表，工作簿里的顺序）。"""
    with XlsxBook(path) as book:
        return list(book.sheets)


def read_xlsx_values(path: str | Path, sheet: str | int | None = None) -> list[list[str]]:
    """一张工作表的格子值（字符串表，规则见模块文档）。`sheet`：表名 / 序号（0 起）/ `None` = 第一张可见表。"""
    with XlsxBook(path) as book:
        return book.read(sheet)
# ---- end xlsxread
