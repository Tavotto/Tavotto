"""XLSX 只读取值（TAF 数据出图 v2）：只用 `zipfile` + `xml.etree`，Flask 父进程 import，纯标准库。

**不执行**任何东西、不写任何文件、不把压缩包里的东西解到磁盘（成员只在内存里按名字读）。输出是「格子里写的是什么」的
字符串表，喂进与 CSV 同一套 `ai_data_figure.parse_cell` 规则，不另造一套数值语义。

取值规则（一处文字定义，下面实现）：

* 共享字符串 / 内联字符串 / 公式字符串 → 文字（富文本取各段拼接，忽略拼音注音）；
* 数值 → 默认仍返回存储原文；v2 出图指定转换器时，确知为百分比格式的数值用百分数点（`0.125` → `12.5%`），不碰 General 或字面百分号；
* 布尔 → `TRUE` / `FALSE`（文字，不是数）；错误值（`#N/A` 等）→ 原样文字；
* 公式取**缓存值**（Excel 上次保存时算出的），没有缓存值 = 空格子；不重算任何公式；
* 日期：数值格且「数字格式含年或日」（内置日期格式号，或自定义格式去掉引号 / 方括号 / 转义后含 `y` 或 `d`；`[h]` `[m]` `[s]`
  这类经过时长格式不算）→ 整天的值写 ISO `YYYY-MM-DD`，带时间的写 `YYYY-MM-DDTHH:MM:SS`（后者不是 ISO 日期，当文字）。
  纪元看 `workbookPr/@date1904`：1900 系统以 1899-12-30 为 0（序列号 < 60 的那一段按 Excel 的假 1900-02-29 修正：
  序列号 1 = 1900-01-01，60 = 那个不存在的日子，保持原数不转）；1904 系统以 1904-01-01 为 0。负数、0、超出
  `datetime` 范围的保持原数；
* 合并单元格 / 多行表头**不猜**：每个格子照它所在位置原样读（合并区只有左上角有值），交给上层判布局；
* 隐藏工作表照常列出（`state` 带回 `hidden` / `veryHidden`）；图表页（chartsheet）不是表，不列。

防护（解压缩包是整条链里唯一吃不可信二进制的地方）：成员数上限、**声明**的解压后总大小上限、读取时按实际字节数再卡一次
（声明会撒谎）、成员重名 / 加密 / 路径穿越一律拒绝；XML 里出现 `DOCTYPE` / `ENTITY`（外部实体、十亿笑声的前提）直接
拒绝，且只认 UTF-8（UTF-16 会绕过按字节的扫描）；`.xls` / `.xlsb` 明确拒绝（`data_excel_unsupported`）。
`.xlsm`（带宏的工作簿）与 `.xlsx` 是同一种 zip + XML，只多一个 `xl/vbaProject.bin` 成员：这里只按名字读工作表与共享字符串，
那个成员从不打开、更不执行，所以按 `.xlsx` 同一条路读（后缀的归类在 `ai_data_figure.XLSX_SUFFIXES`），防护一条不少。
"""

from __future__ import annotations

import datetime as _dt
import hashlib
import math
import os
import posixpath
import re
import sys
import xml.etree.ElementTree as ET
import zipfile
import zlib
from dataclasses import dataclass
from decimal import Decimal, DecimalException
from pathlib import Path

#: 列数上限：与 `ai_data_figure.MAX_COLUMNS` 同一个数（那边 import 这里，所以两处各写一份并由测试对拍相等）
MAX_COLUMNS = 64
#: 「由 AI 整理」读原表时的列数上限（维护者 2026-12-23 Desk c-1f50648b2c）：从宽表里挑列要先看得到它；整理好的表与直接出图仍是 `MAX_COLUMNS`。
#: 开销只跟格子数走，格子数照旧由 `max_cells()` 卡
WIDE_COLUMNS = 256
#: 读表预算按本机内存算，不写死文件大小 / 行数（维护者 2026-12-21 Desk c-2848683918；原来是 5 MB / 10 万行，一张 10 万行×10 列的
#: 普通 xlsx 有 8.3 MB 就被挡掉）。XLSX 只能整本读进内存：实测 100 万行×10 列峰值 2.1 GB，每格约 210 字节，取 220。
#: 预算 = 物理内存的 `1 / MEMORY_SHARE`：格子数 ÷ `PEAK_BYTES_PER_CELL`；文件字节数与解压后总大小（防压缩炸弹）各占同一份内存。
#: 成员数不设上限（维护者 2026-12-21 Desk c-65cd71fba6）：检查时压缩包目录已经读完，成员数由文件大小间接限住。
MEMORY_SHARE = 4
PEAK_BYTES_PER_CELL = 220
#: 读不到物理内存时按 8 GB 算
FALLBACK_TOTAL_MEMORY = 8 * 1024**3
#: 测试可设成具体的数覆盖按内存算的预算；`None` = 按内存算
MAX_CELLS: int | None = None
MAX_UNZIPPED: int | None = None


def total_memory() -> int:
    """物理内存总量（字节）；读不到回 `FALLBACK_TOTAL_MEMORY`。纯标准库、不起子进程（本模块原文内嵌进生成的脚本）。"""
    got = 0
    try:
        if sys.platform == "win32":
            import ctypes

            class _Status(ctypes.Structure):
                _fields_ = [
                    ("dwLength", ctypes.c_ulong),
                    ("dwMemoryLoad", ctypes.c_ulong),
                    ("ullTotalPhys", ctypes.c_ulonglong),
                    ("ullAvailPhys", ctypes.c_ulonglong),
                    ("ullTotalPageFile", ctypes.c_ulonglong),
                    ("ullAvailPageFile", ctypes.c_ulonglong),
                    ("ullTotalVirtual", ctypes.c_ulonglong),
                    ("ullAvailVirtual", ctypes.c_ulonglong),
                    ("ullAvailExtendedVirtual", ctypes.c_ulonglong),
                ]

            status = _Status()
            status.dwLength = ctypes.sizeof(_Status)
            if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(status)):  # type: ignore[attr-defined]
                got = int(status.ullTotalPhys)
        else:
            got = int(os.sysconf("SC_PHYS_PAGES")) * int(os.sysconf("SC_PAGE_SIZE"))
    except Exception:  # noqa: BLE001 - 读不到内存绝不能影响读表，回落到默认值
        got = 0
    return got if got > 0 else FALLBACK_TOTAL_MEMORY


def max_cells() -> int:
    """一张表最多读多少个格子（行数 × 补齐后的列数）。"""
    if MAX_CELLS is not None:
        return int(MAX_CELLS)
    return total_memory() // MEMORY_SHARE // PEAK_BYTES_PER_CELL


def max_unzipped() -> int:
    """文件字节数与解压后总大小的上限（字节）。"""
    if MAX_UNZIPPED is not None:
        return int(MAX_UNZIPPED)
    return total_memory() // MEMORY_SHARE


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


def _is_percent_format(code: str) -> bool:
    """只确认数值段的一致比例；无条件的零值段可只显示零、短横或留空。"""
    sections = _FMT_STRIP.sub("", code).split(";")[:3]
    matches = [
        section.count("%") == 1 and bool(re.search(r"[0#?]", section)) for section in sections
    ]
    if all(matches):
        return True
    if matches != [True, True, False] or re.search(r"\[\s*[<>=]", code):
        return False
    # 无条件的第三段只适用于零；仅认留空、短横和普通零，不把别的显示形式当成百分比。
    dash = {'"-"', r"\-"}
    marked = _FMT_STRIP.sub(lambda m: m[0] if m[0] in dash else "x", code).split(";")
    zero = marked[2].strip()
    return zero in dash | {"", "-"} or re.fullmatch(r"0+(?:\.0+)?", zero) is not None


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


class _RunText(str):
    """格子的原文。上、下标的位置留给显示层，比较、查列、转数值始终用原文。"""

    scripts: tuple[tuple[int, int, str], ...]


def _text_of(si: ET.Element) -> str:
    """`<si>` / `<is>`：直接的 `<t>` + 各 `<r><t>`；不取 `<rPh>`（拼音注音）。"""
    out = []
    scripts = []
    offset = 0
    for ch in si:
        tag = _local(ch.tag)
        if tag == "t":
            text = ch.text or ""
        elif tag == "r":
            text = "".join(t.text or "" for t in ch if _local(t.tag) == "t")
            marks = [
                v.get("val")
                for props in ch
                if _local(props.tag) == "rPr"
                for v in props
                if _local(v.tag) == "vertAlign"
            ]
            if (
                text
                and len(marks) == 1
                and marks[0] in ("superscript", "subscript")
                and offset < 256
            ):
                scripts.append((offset, offset + len(text), marks[0]))
        else:
            continue
        out.append(text)
        offset += len(text)
    plain = "".join(out)
    if not scripts or len(plain) > 256 or len(scripts) > 16:
        return plain
    formatted = _RunText(plain)
    formatted.scripts = tuple(scripts)
    return formatted


# 物理网格的「列」是横坐标取值。只在有坐标标记、能展开为完整三列点集的专用读法上适用。
_GRID_X = re.compile(r"(?i)\s*x\s*(?:axis|轴)\s*[=→>\-]*\s*")
_GRID_Y = re.compile(r"(?i)\s*y\s*(?:axis|轴)\s*[|↓v]*\s*")
_GRID_COLUMNS = 2048
_GRID_CELLS = 100_000


def _spatial_table(table):
    """显式 X、Y 坐标围成的数值网格。返回三个量，按原行序展开，每格一条，不补值、不挪动坐标。"""

    def reject():
        raise XlsxError("data_too_wide")

    if len(table) < 5 or len(table[0]) <= MAX_COLUMNS:
        reject()
    width = len(table[0])
    # X 标记在横坐标的起点上方，Y 标记紧挨首个纵坐标。表头前只收文字说明，不跨过另一张表。
    start = next((i for i, r in enumerate(table[:4]) if _GRID_X.fullmatch(r[2])), None)
    if start is None or len(table) < start + 5:
        reject()
    marker, axis = table[start : start + 2]
    body = table[start + 2 :]
    if (
        any(v for i, v in enumerate(marker) if i != 2)
        or any(axis[:2])
        or not _GRID_Y.fullmatch(body[0][0])
    ):
        reject()
    if any(not re.fullmatch(r"[\s|↓vV]*", r[0]) for r in body[1:]):
        reject()

    def number(value):
        # 不猜千分位、百分数格式、无穷大、缺失或非数。
        if (
            type(value) is not str
            or len(value) > 128
            or not re.fullmatch(r"[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[Ee][+-]?\d+)?", value.strip())
        ):
            reject()
        n = float(value)
        if not math.isfinite(n):
            reject()
        return n

    xs = axis[2:]
    ys = [r[1] for r in body]
    for coords in (xs, ys):
        ordered = [number(a) for a in coords]
        # 渲染器按九位有效数字对齐浮点噪声；两格若会落在同一个位置，就不自动画。
        if len({f"{n:.9g}" for n in ordered}) != len(coords) or not (
            all(a < b for a, b in zip(ordered, ordered[1:]))
            or all(a > b for a, b in zip(ordered, ordered[1:]))
        ):
            reject()
    notes = [v.strip() for row in table[:start] for v in row if v.strip()]
    if len(notes) > 6 or any(re.fullmatch(r"[+\-\d.eE]+", v) or len(v) > 180 for v in notes):
        reject()
    # 仅取说明里明写的一个长度单位、一个以百分数计的量名。没有证据就沿用中性名字。
    units = {
        m[1]
        for v in notes
        if (
            m := re.search(
                r"(?i)\b(?:in|axes|coordinates|positions?)\s*[(（]?([nµμucm]?m)[)）]?\s*$", v
            )
        )
    }
    names = {
        m[1] for v in notes if (m := re.search(r"\b([A-Z][A-Z0-9_]{1,15})\s*[(（]?%[)）]?\s*$", v))
    }
    unit = f" ({next(iter(units))})" if len(units) == 1 else ""
    value = f"{next(iter(names))} (%)" if len(names) == 1 else "Value"
    result = []
    for y, row in zip(ys, body):
        if len(row) != width:
            reject()
        for x, z in zip(xs, row[2:]):
            number(z)
            result.append([x, y, z])
    return [f"X{unit}", f"Y{unit}", value], result


class XlsxBook:
    """打开一个 xlsx：校验压缩包、读工作表清单；共享字符串 / 样式第一次取值时才读。`close()` 或 `with` 用完关。"""

    def __init__(self, path: str | Path, max_columns: int | None = None):
        self.max_columns = MAX_COLUMNS if max_columns is None else max_columns
        p = Path(path)
        try:
            size = p.stat().st_size
            if size > max_unzipped():
                raise XlsxError("data_xlsx_too_large", f"size={size}")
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
        self._number_xf: list[str | None] | None = None

    def __enter__(self) -> "XlsxBook":
        return self

    def __exit__(self, *exc) -> None:
        self.close()

    def close(self) -> None:
        self._zf.close()

    # ---- 压缩包
    def _audit_zip(self) -> None:
        infos = self._zf.infolist()
        names = [i.filename for i in infos]
        if len(set(names)) != len(names):
            raise XlsxError("data_xlsx_invalid", "duplicate-member")
        if sum(i.file_size for i in infos) > max_unzipped():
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
        cap = min(info.file_size, max_unzipped())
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

    def _number_styles(self) -> list[str | None]:
        """`cellXfs` 的日期或百分比格式；未知 / 纯数字为 None。"""
        if self._number_xf is None:
            flags: list[str | None] = []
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
                        fmt = custom.get(fid)
                        is_percent = fid in (9, 10) if fmt is None else _is_percent_format(fmt)
                        is_date = fid in _BUILTIN_DATE_FMT if fmt is None else _is_date_format(fmt)
                        if is_percent:
                            flags.append("percent")
                        elif is_date:
                            flags.append("date")
                        else:
                            flags.append(None)
            self._number_xf = flags
        return self._number_xf

    # ---- 取值
    def read(self, sheet: str | int | None = None, *, percent_cell=None) -> list[list[str]]:
        """一张表的格子 → 行列表（全空行丢掉；每行补齐到「最右一个非空格」的宽度）。格子数（行数 × 已见到的最宽一行）超
        `max_cells()` → `data_xlsx_too_large`；非空格子落在第 `max_columns` 列（默认 `MAX_COLUMNS`）之后 → `data_too_wide`（**在补齐之前**判：稀疏表里一个远在
        XFD 列的格子会把每一行撑到 16384 列，几十 KB 的文件就能吃光内存）。"""
        return self._sheet_rows(sheet, percent_cell, self.max_columns, max_cells())

    def read_spatial(self, sheet, *, percent_cell=None):
        """只返回已验证的三列坐标表。为长表和绘图数组留出预算，先限格子数再补齐。"""
        budget = min(_GRID_CELLS, max_cells() // 4)
        raw = self._sheet_rows(sheet, percent_cell, _GRID_COLUMNS, budget, grid=True)
        if (
            not raw
            or any(b != a + 1 for a, b in zip(self.row_numbers, self.row_numbers[1:]))
            or any(n >= self.row_numbers[0] + 2 for n, _a, _b in self.merges)
        ):
            raise XlsxError("data_too_wide")
        return _spatial_table(raw)

    def _sheet_rows(self, sheet, percent_cell, limit, budget, *, grid=False):
        info = self.resolve(sheet)
        data = self._read(self._sheet_member[info.index])
        sst = self._shared_strings()
        number_xf = self._number_styles()
        rows: list[dict[int, str]] = []
        numbers: list[int] = []
        cur: dict[int, str] | None = None
        cur_no = 0
        last_no = 0
        next_col = 0
        merges: list[tuple[int, int, int]] = []
        down: list[tuple[int, int, int]] = []
        width = 0
        grid_header = False
        for ev, el in _iter_xml(data):
            tag = _local(el.tag)
            if tag == "mergeCell" and ev == "end":
                # 合并单元格（`B2:D2`）：只记同一行里横向的，`(工作表行号, 起列, 止列)`（列 0 起）；写错的、跨行的忽略。读表本身不用它
                a, _sep, b = (el.get("ref") or "").partition(":")
                r1, r2, c1, c2 = _row_index(a), _row_index(b), _col_index(a), _col_index(b)
                if None not in (r1, c1, c2) and r1 == r2 and c1 < c2:
                    merges.append((r1, c1, c2))
                elif None not in (r1, r2, c1, c2) and r1 < r2 and c1 == c2:
                    down.append((r1, r2, c1))  # 竖着合并的一列：组名管到哪一行
                el.clear()
                continue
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
                val = self._cell_text(el, sst, number_xf, percent_cell)
                if val != "":
                    if grid and col >= MAX_COLUMNS and not grid_header:
                        grid_header = 1 <= len(rows) <= 4 and bool(
                            _GRID_X.fullmatch(rows[-1].get(2, ""))
                        )
                        if not grid_header:
                            raise XlsxError("data_too_wide")
                    if col >= limit:
                        raise XlsxError("data_too_wide", str(col + 1))
                    cur[col] = val
                el.clear()
            elif tag == "row" and cur is not None:
                if cur:
                    rows.append(cur)
                    numbers.append(cur_no)
                    width = max(width, max(cur) + 1)
                    if len(rows) * width > budget:
                        raise XlsxError("data_xlsx_too_large", f"cells>{budget}")
                cur = None
                el.clear()
        width = max((max(r) + 1 for r in rows), default=0)
        #: 与返回的行逐项对应的工作表行号（人看到的行号：全空行被丢掉，所以不是下标 + 1）
        self.row_numbers = numbers
        #: 这张表里同一行横向合并的单元格 `(工作表行号, 起列, 止列)`：只给「表头有两层」的判读用（`ai_data_figure.xlsx_layers`）
        self.merges = merges
        #: 同一列里竖着合并的单元格 `(起行, 止行, 列)`：组名补到哪一行为止（`ai_data_figure._outside_merges`）
        self.down_merges = down
        return [[r.get(c, "") for c in range(width)] for r in rows]

    def _cell_text(
        self, c: ET.Element, sst: list[str], number_xf: list[str | None], percent_cell
    ) -> str:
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
        style = number_xf[s_idx] if 0 <= s_idx < len(number_xf) else None
        if style == "date":
            return _serial_to_text(v, self.date1904)
        if style == "percent" and t == "n" and percent_cell is not None:
            try:
                # 先按十进制移两位，再转 float：避免 0.29 * 100 得到 28.999…。
                points = Decimal(v).scaleb(2)
                if points.is_finite() and math.isfinite(value := float(points)):
                    cell = percent_cell(f"{points}%", value)
                    cell.raw = v  # 存储原文：同一列还有没设百分比格式的数时，调用方整列退回它
                    return cell
            except (DecimalException, ValueError, OverflowError):
                pass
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
