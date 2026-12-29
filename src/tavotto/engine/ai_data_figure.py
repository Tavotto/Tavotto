"""TAF 数据出图（`data_to_figure`，ADR 0138 Phase 5）的确定性内核：读 CSV 受控摘要 → 列映射 → 由固定模板生成绘图脚本 →
算「这份脚本画出来应当是什么数据」的期望指纹。纯标准库，Flask 父进程 import；**不执行**任何东西、不写任何文件。

v1 的硬边界（`02-architecture.md` §四、`04-security-model.md`）：被执行的代码**完全由 Tavotto 决定**——模型（若用）只给
结构化的列映射建议，脚本出自这里的模板；CSV 里的任何文字（列名、单元格）只以 `repr()` 字符串字面量进入脚本，
不会成为代码，也不进注释（注释里的来源信息用 `json.dumps(ensure_ascii=True)`，不可能带换行）。

解析规则只有一份文字定义，两处实现（父进程这里算期望值、生成的脚本里画图），`tests/test_ai_data_figure.py` 用真 worker
对拍两边的数据指纹逐字节相等：

* 空单元格、`nan`（`float()` 认得的 NaN 写法）= **缺失**：折线在那里断开，不填 0、不插值；
* 有限浮点数 = 数值；`inf` 与其它文字 = **不是数**：不画（折线上记作断开、柱图里整行不画），并逐行报告原因；
* x 列全部是 ISO 日期（`YYYY-MM-DD`）= 时间轴，不当成类别字符串；日期数值的纪元固定为 1970-01-01（生成的脚本在画图前
  `set_epoch`，不受用户 matplotlibrc 的 `date.epoch` 影响）；
* v2（`profile_folder`）：同一套规则读 CSV / TSV / XLSX（`xlsxread`），整文件夹给受控摘要，不执行、不写文件。
* 单位只取自列名后缀，且只认闭集 `UNITS`（`time_s` → `time (s)`、`temperature_C` → `temperature (°C)`）；不认识就原样写列名，
  **绝不补单位**。
"""

from __future__ import annotations

import codecs
import contextlib
import contextvars
import csv
import datetime as _dt
import hashlib
import io
import itertools
import json
import math
import os
import re
import secrets
import stat
import struct
import threading
import unicodedata
from collections import Counter
from copy import copy
from dataclasses import dataclass, field, replace
from pathlib import Path
from types import SimpleNamespace

from . import (
    ai_data_candidates as candidates_mod,
    ai_data_conventions as conventions,
    ai_data_levels as levels_mod,
    ai_data_progress as progress,
    xlsxread,
)

#: 「小表」的界线（ADR 0178 修订·大表）：不超过它就走原来的整份读进内存的路径（脚本、指纹、摘要逐字不变）；
#: v1（CSV 同目录路径）、XLSX、合画永远只认小表。超过它的文本表格是「大表」，走流式读 + 缩减（`read_large_table` / 模板的 `*_reduced`）。
SMALL_BYTES = 5 * 1024 * 1024
SMALL_ROWS = 100_000
#: 大表的硬上限：超出就拒绝（`data_too_large` / `data_too_long`），不截断着给一个看起来完整的摘要
MAX_BYTES = 500 * 1024 * 1024
MAX_ROWS = 60_000_000
MAX_COLUMNS = 64
#: 每列最多带回多少个文字样本（按出现顺序、不去重；摘要给人看、给模型看，不是数据本身）
TEXT_SAMPLES = 20

#: 列名后缀 → 轴标题里的单位。闭集：不在表里的后缀不是单位（`my_value` 不会变成「my (value)」）
UNITS: dict[str, str] = {
    **{u: u for u in ("s", "ms", "us", "ns", "min", "h", "d")},
    **{u: u for u in ("V", "mV", "uV", "A", "mA", "uA", "W", "mW", "Ohm")},
    **{u: u for u in ("Hz", "kHz", "MHz", "GHz")},
    **{u: u for u in ("m", "cm", "mm", "um", "nm", "km")},
    **{u: u for u in ("g", "mg", "ug", "kg", "mol", "mM", "uM", "nM", "pM", "M")},
    **{u: u for u in ("Pa", "kPa", "MPa", "bar", "K", "J", "kJ", "eV", "dB", "rpm")},
    "C": "°C",
    "degC": "°C",
    "pct": "%",
    "percent": "%",
}

_ISO_DATE = re.compile(r"\d{4}-\d{2}-\d{2}")
_UNIT_SUFFIX = re.compile(r"^(?P<name>.+?)_(?P<unit>[A-Za-z]+)$")
#: 复合单位的判定用：闭集 `UNITS` 之外、常出现在「单位_单位」写法里的单位记号（`S_m`、`mL_min`、`N_m`）。只用来认「这是复合单位」，不进轴标题
_UNIT_TOKENS_EXTRA = frozenset(
    {"S", "mS", "uS", "N", "kN", "L", "mL", "uL", "T", "mT", "F", "uF", "Wh", "kWh", "Da", "kDa"}
    | {"rad", "deg", "px", "cd", "lm", "lx", "Bq", "Gy", "Sv", "per"}
)
_UNIT_POWER = re.compile(r"[A-Za-z]{1,3}[23]")  # `m2`、`cm3`


#: 单个字母的单位记号里，可以当「复合单位的前一节」的那几个。别的单字母（`A` / `B` / `C` / `D` / `K` / `M` / `d`）更常是系列的名字
#: （`conc_A_mM`、`conc_B_mM`、`conc_C_mM` 是三条同单位的线，不是「安培·毫摩尔」），不算
_UNIT_SINGLE_LETTERS = frozenset({"S", "N", "T", "F", "V", "W", "J", "L", "m", "s", "g", "h"})


def _unit_like(token: str) -> bool:
    """这一节像不像单位（判「复合单位」用）：两个字符以上的单位记号、`m2` / `cm3` 这类幂次写法，或 `_UNIT_SINGLE_LETTERS` 里的单字母。"""
    if len(token) == 1:
        return token in _UNIT_SINGLE_LETTERS
    return token in UNITS or token in _UNIT_TOKENS_EXTRA or bool(_UNIT_POWER.fullmatch(token))


def unit_suffix(column: str):
    """列名末尾的闭集单位（`voltage_mV` → 匹配，`name` / `unit` 两组）；认不出 = None。
    **复合单位不拆**：单位前面那一节本身也像单位（`比表面积_m2_g`、`电导率_S_m`、`dose_mg_kg`）时，只取最后一节会把 m²/g 说成 g——
    哪个是分子哪个是分母、是乘是除，列名里没有，所以轴标题不拆（原样显示列名）。单位比较另用 `unit_key`：复合单位有自己的键，不当成没有单位。"""
    m = _UNIT_SUFFIX.match(column)
    if not m or m.group("unit") not in UNITS:
        return None
    # 单位前面那一节（名字里没有下划线时就是整个名字：`m2_g`）
    if _unit_like(m.group("name").rpartition("_")[2]):
        return None
    return m


def unit_key(column: str) -> str | None:
    """「这两列是不是同一个单位」用的键：单一单位 = 它的显示写法（`mV`、`°C`）；复合单位 = 末尾那几节原样连起来（`mg_kg`、`m2_g`），
    只和一模一样的写法相等——所以 `dose_mg_kg` 既不等于 `mass_kg` 也不等于 `voltage_mV`，同单位的判定照样拦得住；认不出 = None。"""
    parts = column.split("_")
    last = parts[-1]
    if len(parts) < 2 or not (last in UNITS or _UNIT_POWER.fullmatch(last)):
        return None
    tail = [parts.pop()]
    # 整个列名都由单位节组成（`m2_g`，没有名字那一节）时，键也取完整写法——与 `unit_suffix` 对这种名字「不拆」一致；
    # 否则只收到 `g`，`m2_g` 就和 `mass_g` 成了同单位、反而和 `surface_area_m2_g` 不同
    while parts and _unit_like(parts[-1]):
        tail.insert(0, parts.pop())
    if len(tail) >= 2:
        return "_".join(tail)  # 复合单位（含末尾是幂次的 `g_cm3`）
    return UNITS.get(tail[0])


_STEM_SAFE = re.compile(r"[^A-Za-z0-9_-]+")

#: 柱图 / 折线的结构化选择（模板只认这两种）
KINDS = ("line", "bar")


#: `DataSourceError` 的稳定码闭集（前端 `errors:backend.<code>` 有中英文文案，`tests/test_error_codes.py` 读这张表）
ERROR_CODES = (
    "data_path_outside_project",
    "data_not_found",
    "data_not_csv",
    "data_too_large",
    "data_unreadable",
    "data_decode_error",
    "data_malformed",
    "data_empty",
    "data_too_wide",
    "data_header_invalid",
    "data_too_long",
    "data_ragged",
    "figure_name_exhausted",
    # v2（数据文件夹 / TSV / XLSX）：不认识的后缀、`.xls` 等旧格式、XLSX 的各种读不了（码表在 `xlsxread.ERROR_CODES`，
    # 其中与上面重名的只登记一次）
    "data_format_unsupported",
    # v2 的文本表格（`read_text_table`）：像二进制 / 有文字但没有成列的数据 / 指定的表头行不对
    "data_binary",
    "data_not_table",
    "data_header_row_invalid",
)
ERROR_CODES = ERROR_CODES + tuple(c for c in xlsxread.ERROR_CODES if c not in ERROR_CODES)


class DataSourceError(ValueError):
    """CSV 读不成受控摘要 / 放不进项目。`code` 必须在 `ERROR_CODES` 里（构造时校验：新码不登记当场抛，不会悄悄漏掉文案）。"""

    def __init__(self, code: str, detail: str = ""):
        if code not in ERROR_CODES:
            raise ValueError(f"未登记的 DataSourceError 码：{code}")
        super().__init__(f"{code}: {detail}" if detail else code)
        self.code = code


class LevelRowUnsure(DataSourceError):
    """组名下面那一行数字分不清是水平还是第一轮观测（`_level_row`）：要用户指认哪一行是列名（`header_row`）。`line` 是那一行的行号，
    `lines` 是给用户点的几行 `((行号, 原文), …)`。码仍是 `data_header_invalid`；各种备用读法见到它都要让路，不许替用户选一种。"""

    def __init__(self, line: int, lines: tuple[tuple[int, str], ...]):
        super().__init__("data_header_invalid", f"level row {line}")
        self.line = line
        self.lines = lines


# --------------------------------------------------------------------------- 单元格解析（与模板里的 `_cell` 同一规则）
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


class UnscaledCell(str):
    """列名写明是百分数、同列别的格子也设了百分比格式，唯独这一格是没设格式的普通数（`settle_percent_scale` 打的标记，内容仍是原文）：
    0.36 是 36% 还是 0.36% 分不清，不猜——`parse_cell` 当文字，走「数值列混了文字」请用户定。**运行时类**（与 `parse_cell` 一起进公共模块）。"""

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
    if isinstance(s, UnscaledCell):
        return "text", None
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


def legacy_parse_cell(s: str) -> tuple[str, float | None]:
    """v1 的单元格规则（不认千分位）：v1 的摘要、期望数据与脚本里的 `_cell` 是一套，**逐字不变**；只给 v1 用。"""
    t = s.strip()
    if not t:
        return "empty", math.nan
    try:
        v = float(t)
    except ValueError:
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


#: 日期数值 = 自 1970-01-01 起的天数；生成的日期脚本会把 matplotlib 的纪元固定成它（见 `_EPOCH_SETUP`）
_EPOCH = _dt.date(1970, 1, 1)


def date_number(d) -> float:
    """日期 → 自 1970-01-01 起的天数；带时刻（`datetime`）的折成小数天（同一天不同时刻是不同的横坐标，不会被当成重复的 x）。**运行时函数**。"""
    if isinstance(d, _dt.datetime):
        return float((d.date() - _EPOCH).days) + (d.hour * 3600 + d.minute * 60 + d.second) / 86400
    return float((d - _EPOCH).days)


# --------------------------------------------------------------------------- 受控摘要
@dataclass
class ColumnSummary:
    name: str
    numeric: int = 0
    empty: int = 0
    nan: int = 0
    text: list[str] = field(default_factory=list)
    text_count: int = 0
    dates: int = 0
    percent_numeric: int = 0  # 整列百分号规则已识别的数值格；不进响应
    unscaled: int = (
        0  # `UnscaledCell` 的格数（计在 `text_count` 里，但它们是数、只差尺度）；不进响应
    )

    @property
    def kind(self) -> str:
        """`numeric`（有数、没有文字）/ `date`（非空值全是 ISO 日期）/ `text`（没有数）/ `mixed`（有数也有文字）。"""
        if self.text_count and self.dates == self.text_count and not self.numeric:
            return "date"
        if self.numeric and not self.text_count:
            return "numeric"
        if self.numeric:
            return "mixed"
        return "text"

    def to_dict(self) -> dict:
        return {
            "numeric": self.numeric,
            "empty": self.empty,
            "nan": self.nan,
            "text": list(self.text),
            "text_count": self.text_count,
            "kind": self.kind,
        }


#: 分组列：不同取值个数的上限（>12 个取值的类别列不当分组，多半是标签 / 名字）
MAX_GROUP_LEVELS = 12
#: 出图时一列最多分几组（`ai_data_recipe.MAX_GROUP_LEVELS` 就是它）
RECIPE_GROUP_LIMIT = 8

#: 「水平很多的分组列」（`many_levels`，ADR 0178 修订 2026-12-03）：不同取值个数的硬上限。再多的文字列（样品编号、文件名一类）不当分组，也不给子集选择。
MAX_MANY_LEVELS = 200
#: 水平很多的分组列：平均每个水平至少几行（`文字格数 >= 它 × 水平数`）。每个水平只有一行的文字列是标签 / 编号，不是「物种 / 菌株 / 样品名」那种分组。
MANY_MIN_ROWS_PER_LEVEL = 2
#: 一张图上同时画出的分组水平数的上限（= `ai_data_recipe.MAX_GROUP_LEVELS`，颜色分不清）；默认选中与自选个数都以它封顶。
MAX_KEEP_LEVELS = 8
#: 能进「只画这几个水平」的水平名：1 到这么多个字符、没有控制字符（它要写进配方、脚本里的 `KEEP` 字面量与来源注释，来源注释有 4096 字符的上限）。
MAX_KEEP_NAME = 40

#: 横向排序点图（`ai_data_recipe` 的 `ranking_dots`，ADR 0178 修订 2026-12-05）：「每行一个名字」的文字列超过一张图放得下的个数时，
#: 只画数值最高的几个：缺省 `RANK_DEFAULT_SHOWN` 个、用户最多可加到 `MAX_RANK_KEEP` 个（= `ai_data_recipe.MAX_RANKING_ITEMS`，那边有断言）；名字最多 `MAX_MANY_LEVELS` 个，
#: 再多不出图（`rank_too_many_labels`）。水平名可以比分组的长：右栏一行放得下 `MAX_RANK_NAME` 个字符的名字，来源注释不收这类配方的水平清单（见 `ai_data_template._source_comment`）。
MAX_RANK_KEEP = 30
#: 排序要有可比的两个：至少选 2 个名字（`_one_row_per_cell` 要求至少两行可画，那条护栏不放松；所以「至少 2 个」是选择本身的规则——界面不让勾到 2 个以下、后端对少于 2 个的 `group_keep` 回 `propose_input_invalid`）
MIN_RANK_KEEP = 2
RANK_DEFAULT_SHOWN = 20
MAX_RANK_NAME = 60

#: 整数编码的分组列（`knockout` 0 / 1、`treatment` 1 / 2 / 3）：不同取值个数的上限。比文字分组的 12 更严——数值本身有大小意义，
#: 取值一多（剂量 / 时间点 / 计数）它更像横轴或测量值而不是类别；6 以内的整数编码才有「几个组互相比较」的读法（见 `numcat_levels`）。
NUMCAT_MAX_LEVELS = 6

LAYOUTS = ("long", "wide", "matrix", "unknown")


@dataclass
class ColStat:
    """大表扫描时一列的精确统计（只算有限数值格）：个数与最小 / 最大。独立于缩减那一遍的另一次累计，用来核对「缩减读到的行没少」。"""

    numeric: int = 0
    lo: float | None = None
    hi: float | None = None


#: 大表预览（数据概览端点只给前 `PREVIEW_ROWS`）：扫描时留下的前几行
LARGE_PREVIEW_ROWS = 40
#: 结构线索里「去重集合」的上限：超过就不再收（保守结局见 `_structure`）
STRUCTURE_SET_CAP = 200_000


@dataclass
class LargeInfo:
    rows: int
    stats: dict[str, ColStat]
    preview: list[list[str]]
    preview_numbers: list[int]
    #: 扫描的文件（绝对路径；父进程内部用，不进任何响应）：缩减那一遍从这里再读一次
    path: str | None = None


@dataclass
class DataSummary:
    """一张表的受控摘要。`layout` / `groups` / `id_like` / `repeats` 的判定规则见 `_structure` 的文档（保守：判不出
    就 `unknown` / 空 / None，不猜）；它们只是给上层（和模型）的线索，不决定任何科学含义。

    `rows` 是行数据（`plan_mapping` / `plotted_data` 要用）；`profile_folder` 的条目为省内存不带行数据（`rows == []`），
    行数记在 `row_count`——要出图再对那个文件 / 工作表 `inspect_data_source` 一次。"""

    path_name: str
    sha256: str
    size: int
    columns: list[str]
    rows: list[list[str]]
    per_column: dict[str, ColumnSummary]
    sheet: str | None = None
    layout: str = "unknown"
    groups: dict[str, int] = field(default_factory=dict)
    #: 整数编码的类别列（`numcat_levels`）：列名 → 不同取值个数。**不是 `groups`**：规则从不把它当分组，只有用户 / 模型点名、配方带上
    #: `FigureRecipe.numcat` 时才按类别用；不进 `to_dict`（对外响应与历史库逐字不变）。大表与合画是空的（这两条路暂不支持）。
    numcat: dict[str, int] = field(default_factory=dict)
    #: 水平很多的文字分组列（`many_levels`）：列名 → 不同取值个数（`MAX_GROUP_LEVELS` < 个数 <= `MAX_MANY_LEVELS`、平均每水平至少 `MANY_MIN_ROWS_PER_LEVEL` 行）。
    #: **不是 `groups`**：规则从不自己拿它分组，只有用户 / 整理建议点名当分组、配方带 `keep_column` / `keep_levels`（只画其中几个水平）时才用；
    #: 不进 `to_dict`、不进「读懂数据」外发的摘要（对外响应、历史库、模型提示逐字不变）。大表与合画是空的（这两条路暂不支持，点名了会被如实说明）。
    many: dict[str, int] = field(default_factory=dict)
    #: 「每行一个名字」且名字很多的文字列（`label_levels`）：列名 → 名字个数（`MAX_RANK_KEEP` < 个数 <= `MAX_MANY_LEVELS`，每个非空格子都不同）。**不是 `groups` / `many`**
    #: （那两个靠重复取值认）：只有横向排序点图（配方 `orient == "h"`）把它当类别横轴、只画数值最高的几个名字时才用；不进 `to_dict`、不进「读懂数据」外发的摘要。
    #: 大表与合画是空的。
    labels: dict[str, int] = field(default_factory=dict)
    id_like: list[str] = field(default_factory=list)
    #: `id_like` 里也能当类别横轴的文字列（`id_axis_columns`）：只有被点名当横轴时才用；不进 `to_dict`。大表 / 合画是空的。
    id_axis: list[str] = field(default_factory=list)
    #: 数值列取值结构的「像条件 / 顺序」线索（`design_kinds`）：列名 → `block`（连续块内按行不减、块间重置：重复测量里的时间）/ `monotone_levels`（少量取值且按行排好序）/
    #: `levels`（2–`DESIGN_MAX_LEVELS` 个取值、每个都重复出现：剂量）。没有的列是「像测量」。只看小表 v2 的行数据；大表 / 合画 / v1 是空（保持现有行为）；不进 `to_dict`。
    design: dict[str, str] = field(default_factory=dict)
    #: 等距网格列（`grid_columns`）：数值列按行严格单调、相邻差值恒定（相对误差 < `GRID_REL_TOL`）、不少于 `GRID_MIN_ROWS` 行（0, 0.5, 1.0, …）。**只是结构事实**：
    #: 等距的测量值也满足，单凭它不认横轴（规则只在「唯一一列等距」或「等距且名字在闭集里」时才用，见 `ai_data_recipe._grid_pick`）。小表 v2 才算；大表 / 合画 / v1 / `stack_view` 是空；不进 `to_dict`（ADR 0178 修订 2026-12-09）。
    grid: list[str] = field(default_factory=list)
    #: 行号列（`row_index_columns` / `_row_index_name`）：名字在小闭集里、且非空取值恰是从 0 或 1 起逐行 +1 的整数。**不是 `id_like`**（个体编号可以重复、
    #: 会触发「同一对象重复测量吗」；行号每行一个，不可能是个体）。规则默认不拿它当横轴 / 纵轴，用户仍可在下拉里自己选；不进 `to_dict`（对外响应逐字不变）。
    row_index: list[str] = field(default_factory=list)
    #: 记录的属性列（`attribute_columns`）：无序重复的取值，且列名说它是摆放位置、或取值像每条记录各自的计数。默认不当横轴，下拉里照旧可选；不进 `to_dict`。
    attributes: list[str] = field(default_factory=list)
    #: 取值全相同的列（`constant_columns`）：纯数值列所有有限数值格都是同一个数（夹着文字格的列不记：它的实际取值取决于处理规则，见 `ai_data_recipe.constant_with_cells`），或日期列所有日期格是同一个日期。**没有有限取值的列不算**。
    #: 规则不拿它当横轴（一条竖线）；大表由扫描时的精确最小 / 最大判。只是事实，不进 `to_dict`（对外响应逐字不变）；`stack_view` 转换后清空。
    constant: list[str] = field(default_factory=list)
    repeats: bool | None = None
    row_count: int | None = None
    #: 与 `rows` 逐项对应的文件行号（人看到的行号，表头算第 1 行；空行被丢掉所以不是下标 + 2）；空 = 不知道，按下标 + 2
    row_numbers: list[int] = field(default_factory=list)
    #: 文本表格的读法（v2；`read_text_table` 给，生成的脚本照抄同一组参数）：`delimiter` 是 `,` / `\t` / `;` / `ws`（连续空白）；
    #: `header_row` 是传给 `read_delimited` 的显式表头行（1 起的物理行号），`None` = 第一条非空记录、没有说明行（老读法）；
    #: `header_line` 是这次实际用的表头物理行号（与预览同一口径）。XLSX 与 v1 都是 None。
    delimiter: str | None = None
    header_row: int | None = None
    header_line: int | None = None
    #: 读法的一部分：表头后紧跟的一行单位已被切掉（嗅探认出来的；只在读法与嗅探的表头行一致时才切）。脚本照抄；False = 读法不变
    units_row: bool = False
    #: 单位行里每一列写的单位（列名 → 显示写法：`min`、`a.u.`、`°C`；那一格空着的列没有）。轴标题补单位、「几列能不能同轴」都看它；
    #: 列名自己带单位时以列名为准（`column_unit`）。只是事实，不进 `to_dict`；没有单位行 = 空
    col_units: dict[str, str] = field(default_factory=dict)
    #: Excel 原表头的格式位置，只供画图排版。不进对外摘要，配方、脚本查列仍用原来的名字。
    label_scripts: dict[str, tuple[tuple[int, int, str], ...]] = field(default_factory=dict)
    #: 读法的一部分：这张表没有表头行，列名是 `col1`…、第一行是数据（嗅探认出来的；`header_line` 是第一条数据行的物理行号）。脚本照抄；False = 读法不变
    no_header: bool = False
    #: 读表时拼出来、带着数据行 / 注释行原文的字样（本机原文 → 外发用的中性名）：`derived_neutral` 给。本机画图、数据页与脚本照用原名，
    #: 只有发给 AI 的那份经 `outbound_summary` / `neutralize` 换掉。列名与单元格分开记：列名还要在句子里换，单元格只认整格
    neutral_columns: dict[str, str] = field(default_factory=dict)
    neutral_cells: dict[str, str] = field(default_factory=dict)
    #: 读法的一部分（XLSX，ADR 0246）：表头有两三层、或夹着整列为空的分隔列时 `(层数, 列名, 删掉的列下标)`——从 `header_row` 起的
    #: `层数` 行是表头，列名是父进程拼好的（`<组> · <下层>`）。脚本照抄（`read_xlsx(…, layers=…)`）；None = 读法不变。不进 `to_dict`
    header_layers: tuple | None = None
    #: 上面那几层表头的原文；生成的脚本重读时逐格核对。
    header_cells: tuple | None = None
    #: 工作表里自动认出的那一块之外有哪些格子（指纹）；脚本重读时核对。
    region_guard: str | None = None
    #: 分段读数时有数字却没进图的行号。
    unread_rows: tuple[int, ...] = ()
    #: 表头上方的标题 / 说明行（原文，只看文字；点名了一块时只取这一块那几列上方的）：判断这张表在记什么时与列名、工作表名一起看。不进 `to_dict`、不外发
    titles: tuple[str, ...] = ()
    #: 文本原表给编号坐标对声明的两个量名。只用于轴标题，不改变列名或数值。
    coordinate_labels: tuple[str, ...] = ()
    #: 工作表首列表头原本空白。内部仍用补出的列名读取，排序图不把占位符画成量名。
    blank_first_header: bool = False
    #: 组名只写在每组第一行、下面空着（合并单元格也是这样）时要往下补的列下标（`_groups_once`）；读法的一部分，脚本多包一层 `fill_groups(…)`。空 = 读法不变
    fill_down: tuple[int, ...] = ()
    #: 组名那一列有合并单元格时，落在合并范围之外的空行（数据行下标，0 起）：归哪一组不知道，不补（ADR 0247 修订 2026-12-26）
    fill_blank: tuple[int, ...] = ()
    #: 观测上方或下方附着的汇总行（`Mean` / `SEM` / `n`）写在第几列（`_stat_rows`）：那几行不是观测，读表时去掉；读法的一部分，脚本多包一层
    #: `drop_stat_rows(…)`。None = 读法不变。`stat_rows` 是去掉的那几行 `((行名, 行号), …)`，行号不知道时为 0；只是事实，不进 `to_dict`
    stat_column: int | None = None
    #: 有日期的小时网格合成时间戳，只有钟点的完整轮次用原行序编号。脚本照同一条规则重读。
    clock_mode: str | None = None
    #: 摘要是分类汇总时，记下计算方法、来源列和原表尺寸。重读原表重算，不把回答文本塞进列名。
    frequency: tuple[str, ...] = ()
    #: 原表的每个空间格点展开为 (x, y, value)，脚本按相同坐标与预算重读。
    spatial_grid: bool = False
    #: 同一表内反复给出完整表头，按段验证的读法。脚本从原表重做，保留用户另选局部区域的路径。
    sections: str | None = None
    section_details: tuple[str, ...] = ()
    source_shape: tuple[int, int] | None = None
    #: 可原样查看的编码表，保留从分类汇总切回原始数据的整表范围。
    source_region: str | None = None
    #: 独立时钟的通道。每对都是原表里的横轴和原值列，归一化副本仍可手动点选。
    trace_pairs: tuple[tuple[str, str], ...] = ()
    #: 只在各套曲线的横轴上写 x1、x2…，各自后面的空表头是本套响应。元组顺序为横轴、响应列。
    numbered_axes: tuple[tuple[str, ...], ...] = ()
    stat_rows: tuple[tuple[str, int], ...] = ()
    #: 读的是工作表里的哪一块（ADR 0247 P1，`"B5:F11"`）：整张表读不成、表里只有这一块是数据时才有；其余（常态）None，脚本逐字不变
    region: str | None = None
    #: 这张表是按哪种读法读出来的：`"xlsx"` = 工作簿（含「后缀不是 .xlsx、内容是工作簿」的文件）；文本表是 None。生成的脚本据它挑读表那一句
    #: （后缀不再是唯一依据）；不进 `to_dict`（对外响应逐字不变）。
    kind: str | None = None
    #: 大表读法的一部分：整列判定（`ColumnTagger.tags()`：`{列下标: 真 = 整列带 % / 假 = 小数逗号}`）。小表是读完整份再判（`tag_columns`），大表先预扫一遍定下它、
    #: 再按它逐行读；脚本照抄。空 = 没有这样的列（读法不变）
    col_tags: dict = field(default_factory=dict)
    #: 文本表格实际用的编码（`TEXT_ENCODINGS`；父进程定下、脚本照抄 codec 名，不自己探测）；XLSX / v1 是 None
    encoding: str | None = None
    #: 合画（几份列名相同的表拼成一张）时与 `rows` 逐项对应的「这一行来自哪一份」（该份的分组值）；单份 = 空。`row_numbers` 是各份自己的文件行号
    row_sources: list[str] = field(default_factory=list)
    #: 写这张表的一方（「让 AI 整理数据」的 `finish(plot.error)`）说明的「误差列 → 它修饰的测量列」；有就以它为准，不再凭名字猜。
    #: 只是读表之外给的事实，读文件得不到；不进 `to_dict`。空 = 只按名字认
    stated_errors: tuple[tuple[str, str], ...] = ()
    #: 大表（超过 `SMALL_BYTES` / `SMALL_ROWS` 的文本表格）才有：这时 `rows` 是空的（行数据不进内存），行数在 `row_count`，
    #: 精确的整表统计与前几行预览在这里。**`large is not None` 的摘要上凡是要「逐行取值」的规则都得有流式的答案或拒绝**
    #: （`ai_data_recipe` 的大表资格：只放行有流式答案的画法）；绝不把「没有行」当成「规则判过了」。
    large: LargeInfo | None = None
    #: 自动读整表时，原始样本旁有已确认的统计附表。只用于判断是否提供另一种读法，不进 to_dict、脚本或模型。
    group_report: bool = False
    #: 逐行核实了各通道及合计后增加的观测顺序。第一列是从 1 开始的序号，不对应原文件列。
    indexed_traces: bool = False
    #: 经原值核对，首列的文字是一个对照水平。只允许比较图作为标签用，不改原表类型和数值读法。
    reference_axis: str | None = None

    def preview(self, limit: int) -> tuple[list[tuple[int, list[str]]], bool]:
        """前 `limit` 行（文件行号, 单元格）与「后面还有」：小表取 `rows`，大表取扫描时留下的前几行。"""
        if self.large is not None:
            got = list(zip(self.large.preview_numbers, self.large.preview))
            return got[:limit], self.large.rows > limit
        return [(self.row_number(i), r) for i, r in enumerate(self.rows[:limit])], len(
            self.rows
        ) > limit

    def row_source(self, i: int) -> str | None:
        return self.row_sources[i] if i < len(self.row_sources) else None

    def row_number(self, i: int) -> int:
        return self.row_numbers[i] if i < len(self.row_numbers) else i + 2

    def to_dict(self) -> dict:
        """给前端 / 历史库 / 模型看的那份：**不带行数据**，只带列名、类型与计数（`privacy_policy`）。"""
        out = {
            "file": self.path_name,
            "sha256": self.sha256,
            "size": self.size,
            "columns": list(self.columns),
            "rows": self.row_count if self.row_count is not None else len(self.rows),
            "per_column": {c: s.to_dict() for c, s in self.per_column.items()},
            "sheet": self.sheet,
            "layout": self.layout,
            "groups": dict(self.groups),
            "id_like": list(self.id_like),
            "repeats": self.repeats,
        }
        if self.header_line is not None:  # 只有 v2 的文本表格才有；v1 / XLSX 的输出逐字不变
            out["header_row"] = self.header_line
        return out


#: 表格文件后缀（小写）：CSV / TSV 同一条解析，XLSX 经 `xlsxread`；旧 Excel 格式明确拒绝
CSV_SUFFIXES = (".csv",)
TSV_SUFFIXES = (".tsv", ".tab")
#: 纯文本的数据导出（仪器 / 数值软件常见）：分隔符与表头行靠嗅探（`read_text_table`）；`.dat` 是二进制时归「读不了」
TEXT_SUFFIXES = (".txt", ".dat", ".asc", ".prn", ".xy")
#: GROMACS / Grace 的 `.xvg`：`#` 注释、`@` 指令、空白分隔的数值列；没有表头行，列名在指令里（`xvg_text` 把它改写成带表头行的制表符文本再走同一条读表流水）
XVG_SUFFIXES = (".xvg",)
#: JSON Lines（每行一个扁平对象）：`jsonl_text` 把它改写成带表头行的 CSV 文本再走同一条读表流水（与 `.xvg` 同一个办法）
JSONL_SUFFIXES = (".jsonl", ".ndjson")
#: `.xlsm` = 带宏的工作簿：表格数据与 `.xlsx` 同一种格式，读单元格不碰宏（见 `xlsxread` 模块说明）
XLSX_SUFFIXES = (".xlsx", ".xlsm")
TABLE_SUFFIXES = (
    CSV_SUFFIXES + TSV_SUFFIXES + TEXT_SUFFIXES + XVG_SUFFIXES + JSONL_SUFFIXES + XLSX_SUFFIXES
)
LEGACY_EXCEL_SUFFIXES = xlsxread.LEGACY_SUFFIXES


def _from_xlsx_error(exc: xlsxread.XlsxError) -> DataSourceError:
    return DataSourceError(exc.code, str(exc).partition(": ")[2])


# --------------------------------------------------------------------------- 文本表格（v2）：嗅探 + 按读法解析
# 两层，各一份实现：
#   * 运行时函数（`delimited_records` / `resolve_header` / `table_from_text`）：给定**读法**（分隔符 + 表头物理行号）把文本
#     解析成表。父进程算摘要 / 期望指纹与生成的脚本（`read_delimited`）调用的是同一份源码（`inspect.getsource` 内嵌）；
#   * 嗅探（`_detect` / `read_text_table`）：只在父进程，从文件内容定出读法。脚本里**不嗅探**，读法以字面量写进脚本。
# 读法 = `(delimiter, header_row)`：`delimiter` 是 `,` / `\t` / `;` / `ws`（连续空白）；`header_row` 是 1 起的**物理行号**
# （与预览里给用户看的行号同一口径；带引号的跨行字段只占一条记录，行号仍按物理行）。
def ws_cells(line):
    """按连续空白切一行；成对双引号括住的一格不拆开，引号去掉（R 的 `write.table` 默认给文字和列名加引号）。没配对的引号（`5"`）照原样。**运行时函数**。"""
    if '"' not in line:
        return line.split()
    found = re.findall(r'(?<!\S)"([^"]*)"(?!\S)|(\S+)', line)
    return [bare or quoted.strip() for quoted, bare in found]


def iter_records(lines, delimiter):
    """行迭代器（文件对象以 `newline=""` 打开，或 `io.StringIO(text, newline="")`）→ 逐条产出 `(起始物理行号, 单元格列表, 原行文字 | None)`；
    全空记录（空行、只有分隔符的行）丢掉。`ws` = 每行按连续空白切（原行文字给 `resolve_header` 用）；其余按 `csv` 规则（原行文字是 None）。
    **流式**：不把整份文本留在内存里。**运行时函数**（生成的脚本里也是它）。"""
    if delimiter == "ws":
        for n, line in enumerate(lines, start=1):
            cells = ws_cells(line)
            if any(cells):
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
        out = ws_cells(t)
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


def header_cells(rows, depth):
    """表头各层的原文（去首尾空白与行尾空格子）：脚本重读时逐格核对用。"""
    out = []
    for r in rows[:depth]:
        cells = [c.strip() for c in r]
        while cells and not cells[-1]:
            cells.pop()
        out.append(tuple(cells))
    return tuple(out)


def layered_table(rows, depth, names, drop, heads=None):
    """XLSX 表头有两三层（上一层是组名、下一层是各列）时的读法（ADR 0246）：`rows` 的前 `depth` 条是表头，不读；列名用父进程定下的 `names`；
    `drop` 里的列（0 起的下标）是整列为空的分隔列，删掉。→ `(表头, 数据行)`。**运行时函数**：父进程与生成的脚本读的是同一张表——
    怎么拼名字只在父进程判一次（`xlsx_layers`），脚本照抄结果、不再判。百分数格也在这里定：单位可能写在表头的任何一层
    （`name` 行下面的 `unit` 行），列名里不一定有，所以证据取列名加上这一列在各层表头里原来写的字。"""
    if heads is not None and header_cells(rows, depth) != tuple(map(tuple, heads)):
        raise ValueError("data_header_invalid")  # 列名、单位或通道换了位置，旧名字不能接着用
    width = max((len(r) for r in rows), default=0)
    keep = [j for j in range(width) if j not in drop]
    body = [[r[j] if j < len(r) else "" for j in keep] for r in rows[depth:]]
    said = [
        " ".join([name, *(r[j] for r in rows[:depth] if j < len(r))])
        for name, j in zip(names, keep)
    ]
    return list(names), settle_percent_scale(body, said)


def invalid_log_axis(header, rows, xs, ys, scales):
    """逐对检查实际用对数刻度的列。存下的脚本换过数据也不能悄悄裁掉非正值。"""
    for x, y, scale in zip(xs, ys, scales, strict=True):
        for axis, name in (("x", x), ("y", y)):
            if scale not in ("log_" + axis, "log_xy"):
                continue
            index = header.index(name)
            for row in rows:
                kind, v = parse_cell(row[index])
                if kind == "numeric" and v <= 0:
                    return axis
    return None


def bin_error_names(x, upper):
    """正偏差列以空格及加号结尾。按同一规则核对并向界面返回原始列名。"""
    return (x + " LOW", x + " HIGH"), upper.removesuffix(" +") + " -"


def bin_error_columns(header):
    """中心、同名上下边界、一个测量和成对的偏差。只认明示的绝对误差，正负号属于同一来源。"""
    if len(header) < 6 or len(header) % 2 or len(set(header)) != len(header):
        return ()
    x, low, high, y = header[:4]
    if not x or not y or (low, high) != bin_error_names(x, header[4])[0]:
        return ()
    return signed_error_sources(header[4:])


def signed_error_sources(columns):
    """各来源只准出现一次，正负列相邻同名，不能把百分数当绝对值。"""
    if not columns or len(columns) % 2:
        return ()
    sources = []
    seen = set()
    for upper, lower in zip(columns[::2], columns[1::2]):
        stem = upper.removesuffix(" +")
        if (
            upper != stem + " +"
            or lower != stem + " -"
            or not re.fullmatch(
                r"(?:stat(?:istical)?|sys(?:t(?:ematic)?)?)(?:,\s*[^,%％\r\n]+)?", stem, re.I
            )
            or stem.casefold() in seen
            or re.search(r"\b(?:relative|percent|fractional)\b", stem, re.I)
        ):
            return ()
        seen.add(stem.casefold())
        sources.append(stem)
    return tuple(sources)


def qualified_sources(header):
    """同一实验条件下各带一行读数，类别名中带有共同的条件、数值及单位。"""
    if len(header) < 5 or len(set(header)) != len(header):
        return ()
    name, sep, level = header[0].partition(f" ({header[1]} = ")
    if not sep or not level.endswith(")") or parse_cell(level[:-1])[0] != "numeric":
        return ()
    if name.casefold() not in ("re", "reaction", "channel", "condition", "series"):
        return ()
    return signed_error_sources(header[3:])


def qualified_error_geometry(header, rows, x, y, upper, categories=None):
    """每个类别只有一个测量，中心、两个方向的绝对偏差与文件中的类别同序。"""
    if (
        not rows
        or len(rows[0]) != len(header)
        or not qualified_sources(header)
        or upper not in header[3::2]
        or (x, y) != (header[0], header[2])
    ):
        raise ValueError("invalid qualified measurements")
    fixed = rows[0][1]
    if not x.endswith(f" ({header[1]} = {fixed})"):
        raise ValueError("measurement condition changed")
    column = header.index(upper)
    names, centers, down, up = [], [], [], []
    for row in rows:
        if len(row) != len(header) or not row[0] or row[1] != fixed:
            raise ValueError("inconsistent measurement conditions")
        values = []
        for j in (2, column, column + 1):
            kind, v = parse_cell(row[j])
            if kind != "numeric" or not math.isfinite(v):
                raise ValueError("missing measurement or uncertainty")
            values.append(v)
        center, plus, minus = values
        if not (
            minus <= 0 <= plus and math.isfinite(center + plus) and math.isfinite(center + minus)
        ):
            raise ValueError("invalid signed uncertainties")
        names.append(row[0])
        centers.append(center)
        down.append(-minus)
        up.append(plus)
    if len(set(names)) != len(names) or (categories is not None and names != list(categories)):
        raise ValueError("measurement categories changed")
    return list(range(len(rows))), centers, [down, up]


def qualified_records(text, header_row, header, pairs):
    """逐段读取「#: 条件,名称」+ 相同列名 + 一行观测。限定项各自属于紧随其后的表段。"""
    if (
        not header_row
        or header_row < 2
        or len(pairs) % 2 != 1
        or not 4 <= len(header) < MAX_COLUMNS
        or not signed_error_sources(header[2:])
        or any(h != header for _, h in pairs[1::2])
    ):
        return None
    lines = list(
        io.StringIO(text, newline="")
    )  # 同 iter_records 的物理行，单元格里的 Unicode 行分隔符不计
    rows, numbers = [], []
    names = None
    previous = None
    for i in range(0, len(pairs), 2):
        line, values = pairs[i]
        start = header_row if not i else pairs[i - 1][0]
        if line != start + 1 or line > len(lines) or len(values) != len(header):
            return None
        if previous is not None and (
            start <= previous + 1 or any(s.strip() for s in lines[previous : start - 2])
        ):
            return None
        comment = lines[start - 2].strip()
        if not comment.startswith("#:"):
            return None
        try:
            qualifier = next(csv.reader([comment[2:]], strict=True))
        except csv.Error:
            return None
        if len(qualifier) != 2:
            return None
        key, label = (v.strip() for v in qualifier)
        if (
            not label
            or len(label) > 180
            or not label.isprintable()
            or parse_cell(label)[0] in ("numeric", "nan")
        ):
            return None
        columns = [f"{key} ({header[0]} = {values[0]})", *header]
        if names is not None and columns != names:
            return None
        names = columns
        rows.append([label, *values])
        numbers.append(line)
        previous = line
    try:
        for upper in names[3::2]:
            qualified_error_geometry(names, rows, names[0], names[2], upper)
    except ValueError:
        return None
    return names, rows, numbers


def bin_error_geometry(header, rows, x, y, upper):
    """父进程与脚本共用。两端是横轴位置，两个偏差都是带符号的纵向距离，均不可再取绝对值或相加。"""
    sources = bin_error_columns(header)
    if not sources or (x, y) != (header[0], header[3]) or upper not in header[4::2]:
        raise ValueError("bin columns changed")
    if not rows:
        raise ValueError("empty bins")
    j = header.index(upper)
    xs, ys, left, right, down, up = [], [], [], [], [], []
    previous = None
    for row in rows:
        if len(row) != len(header):
            raise ValueError("incomplete bin")
        cells = []
        for i in (0, 1, 2, 3, j, j + 1):
            kind, value = parse_cell(row[i])
            if kind != "numeric" or not math.isfinite(value):
                raise ValueError("missing bin value")
            cells.append(value)
        center, low, high, level, plus, minus = cells
        if not (
            low < center < high
            and (previous is None or low >= previous)
            and minus <= 0 <= plus
            and all(
                math.isfinite(v) for v in (center - low, high - center, level + plus, level + minus)
            )
        ):
            raise ValueError("invalid bin limits or error signs")
        previous = high
        xs.append(center)
        ys.append(level)
        left.append(center - low)
        right.append(high - center)
        down.append(-minus)
        up.append(plus)
    return xs, ys, (left, right), (down, up)


def interval_cell_patterns():
    """识别带区间的列名和「估计值 (下限, 上限)」单元格。读表和诊断用同一套写法。**运行时函数**。"""
    num = r"([-+−]?(?:\d+(?:\.\d+)?|\.\d+)(?:[eE][-+]?\d+)?)"
    cell = re.compile(num + r"\s*[(\[（]\s*" + num + r"\s*[,;，；]\s*" + num + r"\s*[)\]）]")
    marked = re.compile(r"(?<![A-Za-z])CI(?![A-Za-z])|confidence|credible|置信", re.I)
    return marked, cell


def split_interval_cells(header, rows):
    """`估计值 (下限, 上限)` 写在一格里的列拆成三列（ADR 0247 修订 2026-12-24）：列名写明置信区间（`CI` / `confidence` / `credible` / `置信`）、
    且**每个**非空格都是这个写法（至少两格）才拆；有一格不是（`OR: 0.9 (0.8, 1.0)`、`NA`）整列照旧，一格都不丢。新列名是原名去掉括号里的
    置信区间说明后加 `estimate` / `CI low` / `CI high`（中文列名加 `估计值` / `置信下限` / `置信上限`），`interval_columns` 认得；与别的列撞名就不拆。
    三格里的数只是原文切开，不换算、不核对上下限（那是画森林图时的判据）。→ `(表头, 数据行)`。**运行时函数**：父进程与生成的脚本拆出的是同一张表。"""
    marked, cell = interval_cell_patterns()
    out = [str(h).strip() for h in header]
    j = 0
    while j < len(out):
        name = out[j]
        found = []
        if marked.search(name):
            for r in rows:
                t = r[j].strip() if j < len(r) else ""
                found.append(cell.fullmatch(t) if t else "")
        if sum(1 for m in found if m) < 2 or any(m is None for m in found):
            j += 1
            continue
        base = re.sub(r"\s*[(\[（][^()\[\]（）]*[)\]）]\s*$", "", name)
        if base == name or marked.search(base):
            base = name
        level = re.search(r"\d+(?:\.\d+)?\s*%", name)
        level = level.group() + " " if level and base != name else ""
        if re.search(r"[\u4e00-\u9fff]", name):
            words = ("估计值", level + "置信下限", level + "置信上限")
        else:
            words = ("estimate", level + "CI low", level + "CI high")
        names = [base + " " + w for w in words]
        if base != name and marked.fullmatch(base.strip()):
            names = list(words)
        if set(names) & set(out):
            j += 1
            continue
        split = []
        for r, m in zip(rows, found):
            parts = [v.replace("\u2212", "-") for v in m.groups()] if m else ["", "", ""]
            split.append([*r[:j], *parts, *r[j + 1 :]])
        rows = split
        out = out[:j] + names + out[j + 1 :]
        j += 3
    return out, rows


def fill_groups(table, cols, blank=()):
    """`(表头, 数据行)` → 同样的一对：`cols` 这几列的空格子接上面那一格（组名只写在每组第一行）。**运行时函数**：该不该补只在父进程判一次
    （`_groups_once`），脚本照抄结果。`blank` 是不许补的数据行（下标）：表里有合并单元格、这几行在范围之外。只改读进来的表，不碰用户的文件。"""
    header, rows = table[:2]
    out = [list(r) for r in rows]
    skip = set(blank)  # 脚本里写成元组；大表里几乎每行都可能在内，逐行查元组是平方时间
    for j in cols:
        last = ""
        for i, r in enumerate(out):
            if i in skip:
                continue
            last = r[j] = r[j] if r[j].strip() else last
    return header, out


def text_grid(text, delimiter):
    """分隔符切开的整份文本 → `(行号, 格子)`，与工作表读出来的同一个形状：全空行丢掉、行号是起始物理行号、短的行右边补空格子
    （ADR 0247 修订 2026-12-24）。**运行时函数**：父进程按它认表头与分块，脚本照抄范围。"""
    records = delimited_records(text, delimiter)
    width = max((len(r) for _, r in records), default=0)
    if delimiter == ";":
        records = [(n, [SemicolonCell(c) if "," in c else c for c in r]) for n, r in records]
    return [n for n, _ in records], [r + [""] * (width - len(r)) for _, r in records]


def region_cells(numbers, cells, region):
    """工作表里的一块（ADR 0247 P1）：`region` 是 `"B5:F11"` 这样的范围（含两端）→ `(行号, 格子)`，只留这几行这几列。**运行时函数**：
    父进程认块、脚本照抄范围；两边裁的是同一块。"""
    m = re.fullmatch(r"([A-Z]{1,3})(\d{1,7}):([A-Z]{1,3})(\d{1,7})", region)
    if m is None:
        raise ValueError("region")

    c0, r0, c1, r1 = _region_column(m[1]), int(m[2]), _region_column(m[3]), int(m[4])
    keep = [(n, r) for n, r in zip(numbers, cells) if r0 <= n <= r1]
    return [n for n, _ in keep], [
        [r[j] if j < len(r) else "" for j in range(c0, c1 + 1)] for _, r in keep
    ]


#: 调用方指定的范围（ADR 0249 第 3 期，外部 agent 看过结构后点名一块）：`"B7:F40"`，列 ≤3 个字母、行 1 起
_REGION_RE = re.compile(r"([A-Z]{1,3})([1-9][0-9]{0,6}):([A-Z]{1,3})([1-9][0-9]{0,6})")


def region_bounds(region: object) -> tuple[int, int, int, int] | None:
    """`"B7:F40"` → `(首列下标, 首行, 末列下标, 末行)`（列 0 起、行 1 起）；写法不对、左上不在右下的左上方 = None。"""
    m = _REGION_RE.fullmatch(region) if isinstance(region, str) else None
    if m is None:
        return None
    c0, r0, c1, r1 = _region_column(m[1]), int(m[2]), _region_column(m[3]), int(m[4])
    return (c0, r0, c1, r1) if c0 <= c1 and r0 <= r1 else None


def _region_column(letters: str) -> int:
    """Excel 列号 → 0 起的下标（`A` → 0、`AB` → 27）。"""
    n = 0
    for ch in letters:
        n = n * 26 + ord(ch) - 64
    return n - 1


def col_letter(j: int) -> str:
    """0 起的列下标 → Excel 列号（`0` → `A`、`27` → `AB`）。"""
    out = ""
    j += 1
    while j:
        j, r = divmod(j - 1, 26)
        out = chr(65 + r) + out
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


def tag_columns(header, rows, delimiter):
    """整份读的文本表里「整列写法一致」才认的两种数值（判据见 `ColumnTagger`）：整列符合的每格换成 `NumberCell`，别的列原样；返回新的行列表
    （没有符合的列时就是传进来的那个）。只改内存里的副本，不碰文件。大表（流式）由 `read_text_table` 先预扫一遍定出同一个 `tags`、读表时按它逐行 `apply_tags`。**运行时函数**。"""
    tagger = ColumnTagger(len(header), delimiter)
    for r in rows:
        tagger.feed(r)
    tags = tagger.tags()
    return [apply_tags(r, tags) for r in rows] if tags else rows


def _percent_tagged_columns(rows) -> set[int]:
    return {
        j
        for row in rows
        for j, cell in enumerate(row)
        if isinstance(cell, NumberCell) and cell.rstrip().endswith("%")
    }


def percent_mixed_columns(rows, *, percent_cols=None) -> list[int]:
    """同一列里既有明确的百分数点、又有普通数的列下标。空、缺失与文字不充当数值证据。运行时函数。"""
    if percent_cols is None:
        percent_cols = _percent_tagged_columns(rows)
    return sorted(
        j
        for j in percent_cols
        if any(
            j < len(row)
            and parse_cell(row[j])[0] == "numeric"
            and not (isinstance(row[j], NumberCell) and row[j].rstrip().endswith("%"))
            for row in rows
        )
    )


def percent_scale_mismatch(rows) -> bool:
    """合画用：拼好的表里有没有「百分数点与普通数混在同一列」。运行时函数。"""
    return bool(percent_mixed_columns(rows))


def percent_named(text) -> bool:
    """列名 / 单位里写明这是百分数吗（`Coverage (%)`、`yield_pct`、`百分比`）；`95% CI`（数字后面的 %）、percentile、百分位不算。运行时函数。"""
    return bool(
        re.search(
            r"(?<![0-9])(?<![0-9]\s)[%％]|percent(?!ile)|(?<![a-z])pct(?![a-z])|百分(?!位)",
            text,
            re.I,
        )
    )


def settle_percent_scale(rows, names=()):
    """同一张表的百分比列允许普通零（两种尺度下都为零）；还有普通非零数则整列退回存储原值。
    `names` 是各列的列名与单位：写明了是百分数的列不能退回（12% 会变成「0.12 %」），没设格式的那几格标成 `UnscaledCell`，由用户定。
    没有真正百分比格子的列不猜比例。就地改并返回 `rows`，父进程与导出脚本共用。"""
    from decimal import Decimal, DecimalException

    percent_cols = _percent_tagged_columns(rows)
    for row in rows:
        for j in percent_cols:
            if j >= len(row) or isinstance(row[j], NumberCell):
                continue
            cell = row[j]
            if parse_cell(cell) != ("numeric", 0):
                continue
            try:
                if Decimal(str(cell).strip()).is_zero():  # 浮点下溢不等于原始数值为零
                    row[j] = NumberCell(f"{cell.strip()}%", float(cell))
                    row[j].raw = cell
            except (DecimalException, ValueError):
                continue

    for j in percent_mixed_columns(rows, percent_cols=percent_cols):
        if j < len(names) and percent_named(names[j]):
            for row in rows:
                if j < len(row) and not isinstance(row[j], NumberCell):
                    if parse_cell(row[j])[0] == "numeric":
                        row[j] = UnscaledCell(row[j].strip())
            continue
        for row in rows:
            if j < len(row) and isinstance(row[j], NumberCell) and row[j].rstrip().endswith("%"):
                row[j] = getattr(row[j], "raw", row[j])
    return rows


def table_from_text(text, delimiter, header_row=None, units_row=False, no_header=False):
    """`(表头, 数据行, 数据行的物理行号)`：`iter_table` 的整份文本版（同一份读法，见它的文档），多一步整列判定 `tag_columns`（整列带 `%` / 整列小数逗号）。**运行时函数**。"""
    header, body = iter_table(
        io.StringIO(text, newline=""), delimiter, header_row, units_row, no_header
    )
    pairs = list(body)
    if delimiter == "," and header_row and not units_row and not no_header:
        if measured := qualified_records(text, header_row, header, pairs):
            return measured
    return header, tag_columns(header, [c for _, c in pairs], delimiter), [n for n, _ in pairs]


# --- 嗅探（只在父进程）
#: 嗅探只看开头这么多字符（再往后只会让同一个读法重复得到验证）；整份文件仍按 `MAX_BYTES` / `MAX_ROWS` 限制读
SNIFF_CHARS = 256 * 1024
#: 嗅探候选的优先顺序（得分相同时靠前的赢）
_SNIFF_ORDER = ("\t", ";", ",", "ws")
#: 没认准时给前端的原文预览：默认前 30 行，猜的表头更靠后就多给到它后 5 行；最多 100 行、每行最多 200 字符
PREVIEW_LINES = 30
PREVIEW_MAX_LINES = 100
PREVIEW_CHARS = 200
#: 界面 / 接口里的分隔符名字（`,` 等字符本身不外露）
DELIMITER_NAMES = {",": "comma", "\t": "tab", ";": "semicolon", "ws": "space"}
_UNITS_CELL = re.compile(r"^[\[(（【].*[\])）】]$")
_DECIMAL_COMMA = re.compile(r"[-+]?\d+,\d+")


def _is_hash(cells) -> bool:
    return cells[0].lstrip().startswith("#")


def _numlike(cell: str) -> bool:
    """嗅探用的「像数」：数、NaN，或欧式小数（`1,5`）——后者只用于挑分隔符，读表时仍是文字。"""
    t = cell.strip()
    return parse_cell(t)[0] in ("numeric", "nan") or bool(_DECIMAL_COMMA.fullmatch(t))


#: 仪器导出的单位行里常见、但不属于 `UNITS`（`UNITS` 管列名后缀的显示，加了会改变列名的写法）的写法：只用来认「这一行是单位行」
_UNITS_ROW_EXTRA = frozenset(
    {"a.u.", "a.u", "au", "arb.u.", "arb.", "cps", "counts", "%", "deg", "rad"}
)


#: 单位行里一格的拆法：`mg/mL`、`mol·L-1`、`W m-2`、`cm⁻¹`、`1/cm`——按这些符号切开，去掉每一节末尾的幂次，逐节都得是认得的单位记号
_UNIT_JOIN = re.compile(r"[/·*.\s]+")
_UNIT_EXP = re.compile(r"\^?[-−⁻+]?[0-9⁰¹²³⁴⁵⁶⁷⁸⁹]+$")
_UNIT_ROW_TOKENS = (
    frozenset(UNITS)
    | _UNIT_TOKENS_EXTRA
    | {"Å", "°C", "℃", "°F", "°", "Ω", "kΩ", "MΩ", "pM", "fM", "pA", "nA", "pm", "wt%", "mmol", "umol", "nmol", "GPa", "mPa", "mbar", "atm", "Torr", "mN", "cal", "kcal", "meV", "keV", "MeV", "Oe", "G", "ppm", "ppb", "cP", "mS", "OD"}
) - {"per", "pct", "percent", "px"}  # fmt: skip


def _unit_cell(cell: str) -> bool:
    """单位行里的一格是不是裸写的单位（只给「这一行是不是单位行」用，不改列名后缀的闭集 `UNITS`）。"""
    if cell in UNITS or cell.lower() in _UNITS_ROW_EXTRA:
        return True
    text = cell.replace("µ", "u").replace("μ", "u")
    text = text[2:] if text.startswith("1/") else text
    parts = [_UNIT_EXP.sub("", p) for p in _UNIT_JOIN.split(text)]
    return bool(parts) and all(p in _UNIT_ROW_TOKENS for p in parts)


def _units_like(cells) -> bool:
    cells = [c.strip() for c in cells if c.strip()]
    return bool(cells) and all(_UNITS_CELL.match(c) or _unit_cell(c) for c in cells)


def _block(records):
    """数据块：`(列数 W, 块内记录, 非注释行数)` 或 None。W = 非 `#` 记录里最常见的列数（≥ 2；并列取更宽的）；块 = 文件末尾连续
    列数为 W 的那一段（列数不同的 `#` 行当注释跳过）。块里至少要有 2 条记录（表头 + 一行数据）。"""
    plain = [r for r in records if not _is_hash(r[1])]
    pool = [r for r in (plain or records) if len(r[1]) >= 2]
    if not pool:
        return None
    counts: dict[int, int] = {}
    for _, c in pool:
        counts[len(c)] = counts.get(len(c), 0) + 1
    width = max(counts, key=lambda w: (counts[w], w))
    kept = [r for r in records if not _is_hash(r[1]) or len(r[1]) == width]
    start = len(kept)
    while start > 0 and len(kept[start - 1][1]) == width:
        start -= 1
    block = kept[start:]
    return (width, block, len(plain)) if len(block) >= 2 else None


def _numeric_columns(block, width) -> list[int]:
    """数值列：块里（不含第一条与 `#` 行）该列非空格子 ≥ 50% 像数。"""
    tail = [r for r in block[1:] if not _is_hash(r[1])][-50:]
    out = []
    for j in range(width):
        vals = [r[1][j].strip() for r in tail if r[1][j].strip()]
        if vals and sum(_numlike(v) for v in vals) >= 0.5 * len(vals):
            out.append(j)
    return out


def _name_like(cells) -> bool:
    return (
        all(c.strip() for c in cells)
        and not any(_numlike(c) for c in cells)
        and not _units_like(cells)
    )


@dataclass(frozen=True)
class TextLayout:
    """嗅探结果：读法 + 把握。`sure` 假 = 表头行是猜的（`header_line` 是猜的那一行）。"""

    delimiter: str
    header_line: int
    sure: bool
    #: 表头行后面紧跟一行单位（`nm  a.u.`）、再往后才是数据：读表时把这一行切掉（不是数据，也不是第二个表头）
    units: bool = False
    #: 那一行单位的单元格原文（`units` 为假时空）
    unit_cells: tuple[str, ...] = ()
    #: 这张表没有表头行（第一条记录整行都是数值、下面也是数值）：`header_line` 是第一条数据的物理行号，列名叫 `col1`…；读表时第一条记录算数据
    no_header: bool = False


@dataclass(frozen=True)
class RaggedLayout:
    """像一张表、但有行的列数对不上：**不当成别的表读**（不丢表头和前面的观测），报 `data_ragged`。`line` 是猜的表头行（用户可点另一行覆盖）。"""

    delimiter: str
    line: int


def _ragged_hint(sample: str) -> RaggedLayout | None:
    """所有候选的数据块都认不出来时（例如最后一行列数不符，尾部连续等宽的那一段不存在）：看有没有「至少 3 条等宽记录且有数值列」的分隔符，
    有就是畸形的表而不是散文。"""
    best = None
    for pref, d in enumerate(_SNIFF_ORDER):
        recs = [r for r in delimited_records(sample, d) if not _is_hash(r[1])]
        counts: dict[int, int] = {}
        for _, c in recs:
            if len(c) >= 2:
                counts[len(c)] = counts.get(len(c), 0) + 1
        if not counts:
            continue
        width = max(counts, key=lambda w: (counts[w], w))
        same = [r for r in recs if len(r[1]) == width]
        if len(same) < 3 or not _numeric_columns(same, width):
            continue
        key = (len(same), -pref)
        if best is None or key > best[0]:
            best = (key, RaggedLayout(d, same[0][0]))
    return best[1] if best else None


def _headerless(block) -> bool:
    """块的第一条记录**每一格都是数值**（`parse_cell` 判 `numeric`，空格 / NaN / 文字都不算）、而且紧随其后的记录（最多 50 条非 `#` 行，至少 1 条）里每个非空格子也是
    数值 → 这张表没有表头行：第一行是数据（`10.00  116` 这种两列纯数字的仪器导出）。**只看整行**：表头本来就是数字、第一列却是文字的宽表（`year,2019,2020`）
    第一格是文字，不算；数字表头压在整张纯数字的表上（`2019 2020 2021` 下面全是数）分不开，按没有表头读（嗅探仍标「猜的」，`unsure`）。"""
    rows = [r for _n, r in block if not _is_hash(r)]
    if len(rows) < 2 or any(parse_cell(c)[0] != "numeric" for c in rows[0]):
        return False
    return all(parse_cell(c)[0] in ("numeric", "nan") for r in rows[1:51] for c in r if c.strip())


def _header_end(block, numeric) -> int:
    """块里第一条「有数值列的格子是数」的记录的下标 = 它之前有几条记录是表头候选（0 条：没有候选，表头在块外或没有表头）；没有数值列时按 1（只有第一条）。"""
    if not numeric:
        return 1
    return next(
        (i for i, (_n, r) in enumerate(block) if any(_numlike(r[j]) for j in numeric)),
        0,
    )


def _pick_header(d: str, block, width: int, k: int) -> TextLayout:
    """块里前 `k`（≥ 1）条记录是表头候选：挑哪一条是列名。**文本表（`_detect`）与 XLSX（`xlsx_header_guess`）共用这一个判据**。"""
    cands = [r for r in block[:k] if not _is_hash(r[1])] or block[:k]  # 与表头同列数的 `#` 行是注释
    # 默认取第一条像名字的（老读法）。例外：候选里有**单位行**（`nm  a.u.`）时，列名是紧挨在它前面的那一行——更前面同列数的说明行
    # （`operator: lab`）也「像名字」，不能因它排在前面被选中。没有单位行时不往后挪：`group,value` 后面紧跟一条夹着文字标记的观测
    # （`control,<0.1`）也「像名字」，那是数据不是表头。
    u = next((i for i, r in enumerate(cands) if _is_units_row(r[1], width)), None)
    if u is not None and u >= 1 and _name_like(cands[u - 1][1]):
        pick = cands[u - 1]
    else:
        pick = next((r for r in cands if _name_like(r[1])), cands[0])
    units = _units_follow(block, pick, k, width)
    # 把握：候选只有一条；或候选正好是「列名行 + 单位行」两条（`time,temperature` / `s,K`）——单位行是形状上能验证的，不算第二个表头候选。
    # 单位行前面还有别的候选（说明行）时仍是猜的。
    sure = len(cands) == 1 or (units and k == 2 and pick is cands[0])
    return TextLayout(
        d, pick[0], sure, units, tuple(block[k - 1][1]) if units else ()
    )  # 单位行就是第一条数据之前的最后一条（`_units_follow`）


def xlsx_header_guess(table: list[list[str]], numbers: list[int]) -> int | None:
    """XLSX 的表头行是哪一行（工作表行号）——**只在第一条非空行读不成表头时**才问（`_summarize_book`）：开头有标题行（`酶标仪导出 2026-11-20`）、
    列名在后面几行。判据与文本表是同一个（`_block` / `_numeric_columns` / `_header_end` / `_pick_header`；XLSX 的每一行已经是切好的格子，所以没有分隔符那一层）。
    给不出（没有成块的数据、没有候选、猜的就是第一行）= None，调用方照旧报原来的错。列名行后面紧跟的单位行由 `_summarize_book` 切（`_units_below`）。"""
    recs = [(n, list(r)) for n, r in zip(numbers, table) if any(c.strip() for c in r)]
    blk = _block(recs)
    if blk is None:
        return None
    width, block, _plain = blk
    k = _header_end(block, _numeric_columns(block, width))
    if k < 1:
        return None
    layout = _pick_header("xlsx", block, width, k)
    return None if layout.header_line == recs[0][0] else layout.header_line


#: 实验条件行里的一格「名称=取值」（`V=150mL`、`T=20℃`、`pH=7`、`C氧化剂=0.3mM`）
_CONDITION_CELL = re.compile(r"[^=＝<>≤≥!]{1,24}[=＝]\s*[^=＝]{1,24}")


def _condition_row(cells) -> bool:
    """这一行是不是实验条件行：至少两格是「名称=取值」，且超过非空格的一半（可夹个别数或词）。"""
    filled = [c.strip() for c in cells if c.strip()]
    hits = sum(1 for c in filled if _CONDITION_CELL.fullmatch(c))
    return hits >= 2 and hits * 2 > len(filled)


def xlsx_condition_header(table: list[list[str]], numbers: list[int]) -> tuple[int, bool] | None:
    """表头上方是实验条件行（ADR 0247 修订 2026-12-24）：→ `(列名行的工作表行号, 下面是否还有另一张表)`；认不准 = None（照原来的读法）。

    证据三样缺一不可：条件行（`_condition_row`）上面只有标题 / 日期（整行一格）或别的条件行；紧跟着的一行是列名（至少两格、没有数、没有 `=` 写法）；
    列名下面（单位行之后）那一行至少一半的格子是数。条件行的格子与列名**一列对一列**时（每列各写自己的条件）不算：那可能是两层表头，照原来的读法。
    「另一张表」= 下面又出现条件行、与列名逐格相同的行，或空行之后另起的一行列名。"""
    # 先只看开头那几行有没有条件行：绝大多数表没有，不为它们另抄一份整表
    for r in table:
        if _condition_row(r):
            break
        if sum(1 for c in r if c.strip()) > 1:
            return None
    else:
        return None
    recs = [
        (n, [c.strip() for c in r]) for n, r in zip(numbers, table) if any(c.strip() for c in r)
    ]
    i = 0
    while i < len(recs) and (_condition_row(recs[i][1]) or sum(1 for c in recs[i][1] if c) <= 1):
        i += 1
    if i == 0 or i + 1 >= len(recs) or not _condition_row(recs[i - 1][1]):
        return None

    def names_only(cells) -> bool:
        filled = [c for c in cells if c]
        return len(filled) >= 2 and not any(
            _numlike(c) or _CONDITION_CELL.fullmatch(c) for c in filled
        )

    header = recs[i][1]
    if not names_only(header):
        return None
    if {j for j, c in enumerate(recs[i - 1][1]) if c} == {j for j, c in enumerate(header) if c}:
        return None
    body = i + 2 if _units_below([r for _n, r in recs[i:]]) else i + 1
    if body >= len(recs):
        return None
    cols = [j for j, c in enumerate(header) if c]
    first = [recs[body][1][j] for j in cols if j < len(recs[body][1]) and recs[body][1][j]]
    nums = sum(1 for c in first if _numlike(c))
    if not nums or nums * 2 < len(first):
        return None

    def key(c: str) -> str:
        return "".join(unicodedata.normalize("NFKC", c).split()).casefold()

    want = [key(c) for c in header]
    for k in range(body + 1, len(recs)):
        n, r = recs[k]
        same = sum(1 for j in cols if j < len(r) and r[j] and key(r[j]) == want[j])
        fresh = (
            n - recs[k - 1][0] > 1
            and names_only(r)
            and k + 1 < len(recs)
            and any(_numlike(c) for c in recs[k + 1][1] if c)
        )
        if _condition_row(r) or same >= 2 or fresh:
            return recs[i][0], True
    return recs[i][0], False


def _numbered_axes(table, col0):
    """一行只写 x1、x2…，每个 x 后面至少一个空表头。每段都是完整的数值对，分隔符不能代替横坐标。"""
    if len(table) < 9 or not 4 <= len(table[0]) <= 28:
        return ()
    labels = [v.strip() for v in table[0]]
    starts = [i for i, c in enumerate(labels) if c]
    if not 2 <= len(starts) <= 4 or starts[0] != 0:
        return ()
    axes = []
    for k, (i, end) in enumerate(zip(starts, [*starts[1:], len(labels)]), 1):
        if labels[i].lower() != f"x{k}" or not 2 <= end - i <= 7:
            return ()
        xs = set()
        for row in table[1:]:
            if len(row) != len(labels):
                return ()
            part = row[i:end]
            if part[0].strip() in ("", "--", "—") and not any(v.strip() for v in part[1:]):
                continue
            parsed = [parse_cell(v) for v in part]
            if any(tag != "numeric" for tag, _ in parsed):
                return ()
            xs.add(parsed[0][1])
        if len(xs) < 8:
            return ()
        # 用实际列序命名，没有物理量或单位就不猜。
        axes.append((labels[i], *(f"col{col0 + j + 1}" for j in range(i + 1, end))))
    return tuple(axes)


def _channel_names(table, col0):
    """三行表头的多通道布局与数值关系（不看单位写法）→ 各列的合成名字；认不出 = None。脚本重读时也走它。"""
    if len(table) < 11 or not 6 <= len(table[0]) <= 18 or len(table[0]) % 3:
        return None
    labels, units, channels = ([v.strip() for v in row] for row in table[:3])
    if not len(labels) == len(units) == len(channels) or labels[0].casefold() not in (
        "time",
        "时间",
        "时刻",
    ):
        return None
    if not labels[1] or labels[0] == labels[1]:
        return None
    if not all(channels) or len(set(channels[::3])) != len(labels) // 3:
        return None
    names = []
    for j in range(0, len(labels), 3):
        if (
            labels[j : j + 2] != labels[:2]
            or units[j : j + 2] != units[:2]
            or channels[j : j + 3] != [channels[j]] * 3
            or not labels[j + 2]
            or (
                labels[j + 2] != labels[1]
                and not re.fullmatch(r"normali[sz]ed\d*|归一化\d*", labels[j + 2], re.I)
            )
        ):
            return None
        # 仪器导出的波形时刻可能有舍入。同一时刻测到的点全部保留，绝不据此平均。
        values = []
        for row in table[3:]:
            if len(row) != len(labels):
                return None
            cells = row[j : j + 3]
            if not any(v.strip() for v in cells):
                continue
            parsed = [parse_cell(v) for v in cells]
            if any(tag != "numeric" for tag, v in parsed):
                return None
            values.append(tuple(v for tag, v in parsed))
        if (
            len(values) < 8
            or any(b[0] < a[0] for a, b in zip(values, values[1:]))
            or values[0][0] == values[-1][0]
        ):
            return None
        lo, hi = min(v[1] for v in values), max(v[1] for v in values)
        if (
            hi == lo
            or not math.isfinite(hi - lo)
            or any(
                # 容许导出结果保留 5 位小数时的舍入和浮点末位误差。
                not math.isclose(z, (v - lo) / (hi - lo), rel_tol=1e-12, abs_tol=0.5e-5)
                for _, v, z in values
            )
        ):
            return None
        names.extend(f"{channels[j]} · {h}" for h in labels[j : j + 3])
        if labels[j + 2] == labels[1]:
            names[-1] += f" ({col_letter(col0 + j + 2)})"
    return tuple(names) if len(names) == len(set(names)) else None


def _timed_channels(table, numbers, col0):
    """同一量的多套时间序列，三行表头依次写量名、单位和通道名。三列一套的第三列必须逐格等于本通道归一化的读数。"""
    names = _channel_names(table, col0)
    if names is None:
        return None
    units = [v.strip() for v in table[1]]
    if not all(map(_unit_cell, units[:2])):
        return None
    return (
        (numbers[0], 3, names, ()),
        unit_row_map(names, units),
        tuple(zip(names[0::3], names[1::3])),
    )


def checked_described(table, names, kind, col0):
    """多通道 / 编号横轴的表在脚本里按同一识别再认一遍。认不出、或认出的名字与生成时不同就停下。"""
    if kind == "channels":
        again = _channel_names(table, col0) or ()
    else:
        again = tuple(c for block in _numbered_axes(table, col0) for c in block)
    if tuple(again) != tuple(names):
        raise ValueError("data_header_invalid")


def xlsx_name_unit_header(table: list[list[str]], numbers: list[int], col0: int = 0):
    """第一列依次写 `variable`（可无）、`name`、`unit` 的表头（ADR 0247 修订 2026-12-24）：`name` 那一行是列名、`unit` 那一行是单位。
    → `(第一行行号, 层数, 列名, 删掉的列下标, 单位格)`（前四项与 `xlsx_layers` 同一形状，读表仍走运行时的 `layered_table`）；认不准 = None。

    证据：这几个标签之上只有整行一格的标题；数据行的第一列全空（标签列因此整列删掉）；有数据的列都有名字；单位格不是数；至少一列下面多半是数。
    重名的列（两个 `Phase`）按 `_unique_names` 另起名字。"""
    head = itertools.islice((r for r in table if any(c.strip() for c in r)), LEAD_MAX_LINES)
    if not any(r[0].strip().casefold() in ("name", "names") for r in head):
        return None
    recs = [(n, list(r)) for n, r in zip(numbers, table) if any(c.strip() for c in r)]
    labels = [r[0].strip().casefold() if r else "" for _n, r in recs]
    i = next((k for k, v in enumerate(labels) if v in ("name", "names")), None)
    if i is None or i + 2 >= len(recs) or labels[i + 1] not in ("unit", "units"):
        return None
    start = i - 1 if i and labels[i - 1] in ("variable", "variables") else i
    if any(sum(1 for c in r if c.strip()) > 1 for _n, r in recs[:start]):
        return None
    body = [r for _n, r in recs[i + 2 :]]
    if any(labels[i + 2 :]):
        return None
    width = max(len(r) for _n, r in recs[start:])
    name_row, unit_row = (r + [""] * (width - len(r)) for _n, r in recs[i : i + 2])
    filled = [[v for r in body if j < len(r) and (v := r[j].strip())] for j in range(width)]
    keep = [j for j in range(1, width) if name_row[j].strip() or filled[j]]
    if len(keep) < 2 or any(not name_row[j].strip() for j in keep):
        return None
    if any(_numlike(unit_row[j].strip()) for j in keep if unit_row[j].strip()):
        return None
    if not any(v and sum(map(_numlike, v)) * 2 >= len(v) for v in (filled[j] for j in keep)):
        return None
    names = _unique_names([name_row[j].strip() for j in keep], keep, col0)
    if names is None:
        return None
    drop = tuple(j for j in range(width) if j not in keep)
    return (
        recs[start][0],
        i + 2 - start,
        tuple(names),
        drop,
        tuple(unit_row[j].strip() for j in keep),
    )


#: 表头最多几层（ADR 0246）
LAYERS_MAX = 3
#: 几层表头拼列名的分隔（维护者 2026-12-17 定：`Sham · 1`）
LAYER_SEP = " · "

#: 各组长度不等留下的空格是占位，并非共同横轴上的缺测。配方校验与生成脚本共用这一份口径。
GROUP_SECTIONS = ("rows", "panels", "factors", "biological", "replicates")


def _counter_row(cells, below) -> bool:
    """组名下面那一行是不是各组的重复编号：有字的格子全是正整数、从 1 起逐个 +1、至少重新从 1 数过一次（`1 2 3 1 2 3`），且下一行（数据）在
    这一行空着的某一列里是数（横轴那一列：编号行在那里空着）。只看形状，不看列名。"""
    vals = [c.strip() for c in cells if c.strip()]
    if len(vals) < 2 or not all(v.isdigit() for v in vals):
        return False
    nums = [int(v) for v in vals]
    steps_ok = nums[0] == 1 and all(b in (a + 1, 1) for a, b in zip(nums, nums[1:]))
    gap = any(not c.strip() and _numlike(d) for c, d in zip(cells, below))
    return steps_ok and nums.count(1) >= 2 and gap


def _level_row(above, cells, body) -> str:
    """组名下面那一行是不是各组共用的水平（`KPWT | | | PBS | |` 下面 `24 48 72 24 48 72`）→ `header` / `data` / `unsure`。
    形状：每个组名管着从它起到下一个组名前的几格，至少两组、每组至少两格，各组写的是**同一串**从小到大的数；组名左边空着。形状不对 = `data`。
    形状对也可能是两组碰巧相同的首轮观测，再由 `ai_data_levels.judge` 看证据。`body` 是它下面的各行。"""
    at = [j for j, c in enumerate(above) if c.strip()]
    if len(at) < 2 or any(c.strip() for c in cells[: at[0]]):
        return "data"
    runs = set()
    for a, b in zip(at, [*at[1:], len(cells)]):
        vals = [c.strip() for c in cells[a:b]]
        while vals and not vals[-1]:
            vals.pop()
        nums = [parse_cell(v)[1] for v in vals]
        if len(nums) < 2 or not all(isinstance(x, (int, float)) for x in nums):
            return "data"
        if any(y <= x for x, y in zip(nums, nums[1:])):
            return "data"
        runs.add(tuple(nums))
    if len(runs) != 1:
        return "data"
    below = [parse_cell(c.strip()) for row in body for c in row[at[0] :] if c.strip()]
    nums = [v for k, v in below if k == "numeric" and v is not None]
    return levels_mod.judge([above[j] for j in at], runs.pop(), nums)


def _apart(spans) -> bool:
    """并排的几段（`[(列数, 末行), …]`）是不是互不相干的几张表：有一段不止一列、且各段止于不同的行。只有一列的段长短不一是各组样本数不同，
    算同一张表。`_side_by_side` 与 `xlsx_blocks` 共用这一条。"""
    return any(w > 1 for w, _e in spans) and len({e for _w, e in spans}) > 1


def _loose_samples(body, cols) -> bool:
    """挨着的几列是不是各自独立的样本（每列一组、长短不一）：全是数、止于不同的行、没有一列是排好序的（那可能是横轴，整段就是一张有行对应的表）。
    是 = 每列各算一段，与隔着空列的单列组同样对待。"""
    vals = [[(i, v) for i, (_n, r) in enumerate(body) if (v := r[j].strip())] for j in cols]
    if len(cols) < 2 or any(len(c) < BLOCK_MIN_NUMBERS for c in vals):
        return False
    if len({c[-1][0] for c in vals}) < 2 or not all(_numlike(v) for c in vals for _i, v in c):
        return False
    for c in vals:
        nums = [parse_cell(v)[1] for _i, v in c]
        if any(not isinstance(x, (int, float)) for x in nums):
            return False
        if nums in (sorted(nums), sorted(nums, reverse=True)):
            return False
    return True


def _side_by_side(body, width, drop) -> bool:
    """分隔列两边是不是**并排的几张表**（ADR 0246 第 3 条，跟进再做）：分隔列把列切成几段，有一段不止一列、且各段的数据止于不同的行。
    这时删掉分隔列会把不相干的几块拼成一张表——不读（仍报原来的错）。只有一列的段长短不一是各组样本数不同（`WT |（空）| KO`），照读。"""
    segs: list[list[int]] = [[]]
    for j in range(width):
        if j in drop:
            if segs[-1]:
                segs.append([])
        else:
            segs[-1].append(j)
    segs = [g for g in segs if g]
    if len(segs) < 2:
        return False
    segs = [one for g in segs for one in ([[j] for j in g] if _loose_samples(body, g) else [g])]
    return _apart(
        [
            (
                len(g),
                max(
                    (i for i, (_n, r) in enumerate(body) if any(r[j].strip() for j in g)),
                    default=-1,
                ),
            )
            for g in segs
        ]
    )


#: 一块算「数据」：有一列至少这么多个数、且数占这一列有字格子的这么多（标题、统计结论、说明块不算）
BLOCK_MIN_NUMBERS = 3
BLOCK_NUMBER_SHARE = 0.6


#: 没有自己列名的一段至少这么多行，才接回上面那张表（没标名的均值 / SD / SEM / n 最多四行，不能并进数据）
REJOIN_MIN_ROWS = 5


def _rejoin(boxes, rows):
    """空行切开的一段接回它上面那张表（ADR 0247 修订 2026-12-24）：这一段第一行就有数（没有自己的列名）、列都落在上面那块之内、两块之间没有别的块，并且
    上面那块是紧挨着空一行的列名（最后一行在这一段的每一列都有字、没有数），或同一列上下都是数、这一段够长（`REJOIN_MIN_ROWS`），而且
    只隔一行空行、各列都有（或起点就在上面那块的行范围里：各组样本长短不一）。这一段第一行像另一张表的列名（`_own_header`）的也不接。别的一律不接。"""

    def cell(n, j):
        r = rows.get(n)
        return r[j].strip() if r is not None and j < len(r) else ""

    def column(b, j):
        return [v for n in range(b[0], b[2] + 1) if (v := cell(n, j))]

    def numeric(vals):
        return bool(vals) and sum(1 for v in vals if _numlike(v)) >= BLOCK_NUMBER_SHARE * len(vals)

    def headless(b):
        return any(_numlike(cell(b[0], j)) for j in range(b[1], b[3] + 1))

    def own_header(up, b):
        # 列名里也可以有数（`sample | 0.5 | 2.5`）：这一行有上面数据里没出现过的字（或文字列空着），或与上面的列名行一模一样 = 另一张表的列名
        cols = range(up[1], up[3] + 1)
        first = [cell(b[0], j) for j in cols]
        if first == [cell(up[0], j) for j in cols]:
            return True
        for j, v in zip(cols, first):
            if _numlike(v):
                continue
            seen = column([up[0] + 1, up[1], up[2], up[3]], j)
            if (v and v not in seen) or (not v and seen and not numeric(seen)):
                return True
        return False

    def continues(up, b):
        cols = [j for j in range(b[1], b[3] + 1) if column(b, j)]
        if b[0] - up[2] == 2 and all((v := cell(up[2], j)) and not _numlike(v) for j in cols):
            return True
        if b[2] - b[0] + 1 < REJOIN_MIN_ROWS or own_header(up, b):
            return False
        # 起点还在上面那块的行范围里（各组样本长短不一），或只隔一行空行、上面有数的每一列它都有；隔得远、只占其中几列的是另一份数据
        if b[0] > up[2] and (
            b[0] - up[2] != 2
            or any(column(up, j) and j not in cols for j in range(up[1], up[3] + 1))
        ):
            return False
        pairs = [(numeric(column(up, j)), numeric(column(b, j))) for j in cols if column(up, j)]
        return (
            len(pairs) == len(cols) and any(x for x, _y in pairs) and all(x == y for x, y in pairs)
        )

    out: list[list[int]] = []
    tops: list[list[int]] = []  # 每块原来的样子：接过之后，列名仍看原来那块的最后一行
    for b in boxes:
        if headless(b):
            over = [
                i for i, up in enumerate(out) if up[0] < b[0] and up[1] <= b[3] and b[1] <= up[3]
            ]
            near = max(over, key=lambda i: out[i][0], default=None)
            if near is not None:
                up, top = out[near], tops[near]
                inside = up[1] <= b[1] and b[3] <= up[3]
                if inside and (continues(top, b) or continues(up, b)):
                    up[2] = max(up[2], b[2])
                    continue
        out.append(list(b))
        tops.append(list(b))
    return out


class LineNumbers(list):
    """文本表每条记录的起始物理行号，另记 `order`（第几条记录，空行也算一条）：格子里有换行时一条记录占几行物理行，行号会跳——
    判「上下相连」要看记录，不看物理行号。"""

    def __init__(self, numbers, order):
        super().__init__(numbers)
        self.order = order


#: 写在数值列里的「没测到 / 低于检出限」：重复出现也不是列名
_VALUE_MARKS = frozenset({"nd", "n.d.", "n/d", "bdl", "lod", "-", "—", "–", "/"})
#: 带单位的列名（`时间（min)`、`Depth (µm)`）：字母 / 汉字开头、以括号收尾
_WITH_UNIT = re.compile(r"^[^\W\d_][^（(\[【]*[（(\[【][^）)\]】]*[）)\]】]$")


def _label_layers(table, numbers, merges, start: int, depth: int) -> bool:
    """表头第 2 层起是不是真的列名（而不是第一条观测：`Control | <0.1`）。每一层要有一样证据：上一层有横向合并的组名、上一层空着而这一层有字、
    这一层有重复的名字（`Depth (µm) | Depth (µm)`），或下面是数的某一列在这一层写着带单位的名字。只凭「它下面才开始有数」不算。"""
    head = [(n, r) for n, r in zip(numbers, table) if n >= start and any(c.strip() for c in r)][
        :depth
    ]
    body = [r for n, r in zip(numbers, table) if n > head[-1][0] and any(c.strip() for c in r)]

    def over_numbers(j):
        vals = [v for r in body if j < len(r) and (v := r[j].strip())]
        return bool(vals) and sum(map(_numlike, vals)) >= BLOCK_NUMBER_SHARE * len(vals)

    for (above_n, above), (_n, row) in zip(head, head[1:]):
        if any(n == above_n and c2 > c1 for n, c1, c2 in merges):
            continue
        if any(c.strip() and (j >= len(above) or not above[j].strip()) for j, c in enumerate(row)):
            continue
        names = [
            v
            for c in row
            if (v := c.strip()) and v[0] not in "<>≤≥~" and v.casefold() not in _VALUE_MARKS
        ]
        unit = any(
            _WITH_UNIT.match(v := c.strip())
            and v.casefold() not in _VALUE_MARKS
            and over_numbers(j)
            for j, c in enumerate(row)
        )
        if len(set(names)) == len(names) and not unit:
            return False
    return True


def xlsx_blocks(table, numbers, merges=()):
    """工作表里有几块（ADR 0247 P1）：有字的格子（横向合并的整段都算）上下左右相连的成一块；同一行起头、并排、按 `_apart` 不算两张表的几块
    （夹着空列的几组、样本数不同的单列组）并成一块。→ `[(首行, 首列, 末行, 末列, 是不是数据), …]`（行是工作表行号、列 0 起）。只看形状。"""
    order = getattr(numbers, "order", None)
    if order is not None:
        line = dict(zip(order, numbers))
        return [(line[a], b, line[c], d, e) for a, b, c, d, e in xlsx_blocks(table, order)]
    width = max((len(r) for r in table), default=0)
    spans: dict[int, list[tuple[int, int]]] = {}
    for row, c1, c2 in merges:
        spans.setdefault(row, []).append((c1, c2))
    parent: list[int] = []

    def find(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    runs: list[tuple[int, int, int]] = []  # (行号, 首列, 末列)
    prev: list[int] = []
    prev_n = None
    for n, r in zip(numbers, table):
        occ = [j < len(r) and bool(r[j].strip()) for j in range(width)]
        for c1, c2 in spans.get(n, ()):
            if c1 < width and occ[c1]:
                for j in range(c1, min(c2, width - 1) + 1):
                    occ[j] = True
        here: list[int] = []
        j = 0
        while j < width:
            if not occ[j]:
                j += 1
                continue
            k = j
            while k + 1 < width and occ[k + 1]:
                k += 1
            idx = len(runs)
            runs.append((n, j, k))
            parent.append(idx)
            if prev_n is not None and prev_n == n - 1:
                for p in prev:
                    _pn, pj, pk = runs[p]
                    if pj <= k and j <= pk:
                        parent[find(idx)] = find(p)
            here.append(idx)
            j = k + 1
        prev, prev_n = here, n
    boxes: dict[int, list[int]] = {}
    for i, (n, j, k) in enumerate(runs):
        b = boxes.setdefault(find(i), [n, j, n, k])
        b[0], b[1], b[2], b[3] = min(b[0], n), min(b[1], j), max(b[2], n), max(b[3], k)
    comps = sorted(boxes.values(), key=lambda b: (b[0], b[1]))
    merged: list[list[int]] = []
    for b in comps:
        last = merged[-1] if merged else None
        if (
            last is not None
            and last[0] == b[0]
            and b[1] > last[3]
            and not _apart([(last[3] - last[1] + 1, last[2]), (b[3] - b[1] + 1, b[2])])
        ):
            last[2], last[3] = max(last[2], b[2]), b[3]
        else:
            merged.append(list(b))
    rows = dict(zip(numbers, table))
    merged = _rejoin(merged, rows)
    out = []
    for r0, c0, r1, c1 in merged:
        data = False
        for j in range(c0, c1 + 1):
            vals = [
                rows[n][j].strip()
                for n in range(r0, r1 + 1)
                if n in rows and j < len(rows[n]) and rows[n][j].strip()
            ]
            nums = sum(1 for v in vals if _numlike(v))
            if nums >= BLOCK_MIN_NUMBERS and nums >= BLOCK_NUMBER_SHARE * len(vals):
                data = True
                break
        out.append((r0, c0, r1, c1, data))
    return out


def _probability(cell):
    kind, value = parse_cell(cell)
    return kind == "numeric" and 0 <= value <= 1


def _stat_appendix(data, rows):
    """整张表读不成时，第二块里的数字确实是统计报告吗？只认与主表列对齐的汇总，或另带检验表头的多重比较。"""
    if len(data) != 2:
        return None
    main, extra = sorted(data)
    first, left, last, right, _ = main
    top, start, end, stop, _ = extra
    if top > last and left == start + 1 and right == stop:
        body = [r[start : stop + 1] for n, r in rows.items() if first < n <= end]
        if any(len(r) != stop - start + 1 for r in body):
            return None
        summary = _stat_rows(body)
        expected = frozenset(range(len(body) - (end - top + 1), len(body)))
        if summary == (0, expected) and all(
            all(parse_cell(c)[0] == "numeric" for c in body[i][1:]) for i in expected
        ):
            return extra
    if start <= right or top > last:
        return None
    # 空白行可能把报告的列名分到单独一块，按实际所在列核实。
    report = [
        r[start : stop + 1]
        for n, r in rows.items()
        if first <= n <= end and any(c.strip() for c in r[start : stop + 1])
    ]
    if not report:
        return None
    header = [" ".join(c.lower().split()) for c in report[0]]
    if not header[0].endswith("multiple comparisons test") or header.count("adjusted p value") != 1:
        return None
    j = header.index("adjusted p value")
    tests = [r for r in report[1:] if any(c.strip() for c in r[1:])]
    if len(tests) >= 2 and all(len(r) > j and r[0].strip() and _probability(r[j]) for r in tests):
        return extra
    return None


_PAIR_LABEL = re.compile(r"([A-Z])\s*vs\.?\s*([A-Z])")


def _mirrored_tables(table, numbers, merges):
    """有合并组头的比较表，下方逐项转置重列。只有所有附表逐格复现全部指标才只读主表。
    三种名字（行、组、指标）都要齐全。任一额外数字、缺格或改值都保留原来的读法。
    """
    if len(merges) < 2 or len(table) < 10 or len(table) > 3 * MAX_COLUMNS:
        return None
    blocks = xlsx_blocks(table, numbers, merges)
    if len(blocks) < 3 or not all(b[4] for b in blocks):
        return None
    top, left, end, right, _ = blocks[0]
    width = len(blocks) - 1
    if any(b[0] <= end for b in blocks[1:]) or (right - left) % width:
        return None
    count = (right - left) // width
    if count < 2:
        return None
    rows = dict(zip(numbers, table))

    def rect(block):
        a, i, b, j, _ = block
        return [[c.strip() for c in rows[n][i : j + 1]] for n in rows if a <= n <= b]

    def untitled(part):
        if not part:
            return []
        first = [v for v in part[0] if v]
        return part[1:] if len(first) == 1 and not _numlike(first[0]) else part

    primary = rect(blocks[0])
    body = untitled(primary)
    if len(body) < 5 or any(len(r) != right - left + 1 for r in body):
        return None
    header = top + len(primary) - len(body)
    groups = body[0][1::width]
    metrics = body[1][1 : 1 + width]
    labels = [r[0] for r in body[2:]]
    if any(not all(names) or len(set(names)) != len(names) for names in (groups, metrics, labels)):
        return None
    if body[1][1:] != metrics * count or any(
        (header, j, j + width - 1) not in merges for j in range(left + 1, right + 1, width)
    ):
        return None
    if any(not _numlike(v) for r in body[2:] for v in r[1:]):
        return None
    expected = [
        [[g, *[row[1 + i * width + k] for row in body[2:]]] for i, g in enumerate(groups)]
        for k in range(width)
    ]
    for block in blocks[1:]:
        part = untitled(rect(block))
        if not part or part[0] != ["", *labels] or part[1:] not in expected:
            return None
        expected.remove(part[1:])
    return f"{col_letter(left)}{top}:{col_letter(right)}{end}", header


def _scan_footer(table, numbers, merges):
    """RAS 导出的扫描曲线。每对列都有完整的结束记录，不能把它们算成缺测或让它们阻止识别数值列。
    仅取原表中连续、完整的扫描区。各组角度的起点、步长甚至方向可以不同。
    """
    if len(table) < 7 or not any(c.strip() == "*RAS_DATA_END" for c in table[-1]):
        return None
    found = xlsx_layers(table, numbers, merges, start=numbers[0])
    if not found:
        return None
    _, depth, names, drop = found
    if depth != 2 or not conventions.named_pairs(names):
        return None
    if any(b != a + 1 for a, b in zip(numbers[depth - 1 :], numbers[depth:])):
        return None
    width = len(names) + len(drop)
    keep = [j for j in range(width) if j not in drop]
    for row, end in zip(table[-2:], ("*RAS_INT_END", "*RAS_DATA_END")):
        if [c.strip() for j, c in enumerate(row) if j not in drop] != [end, "--"] * (
            len(names) // 2
        ):
            return None
    for x, y in zip(keep[::2], keep[1::2]):
        prev = ascending = None
        for row in table[depth:-2]:
            if len(row) <= y or parse_cell(row[y])[0] != "numeric":
                return None
            kind, value = parse_cell(row[x])
            if kind != "numeric":
                return None
            if prev is not None:
                if value == prev or ascending not in (None, value > prev):
                    return None
                ascending = value > prev
            prev = value
    return f"A{numbers[0]}:{col_letter(width - 1)}{numbers[-3]}"


def _comparison_footer(table, numbers):
    """数值矩形末尾另附的列间比较，如 A vs B、A vs C。列字母必须有效，只能在同一列各写一个概率。"""
    if (
        len(table) < STAT_ROWS_LEFT + 3
        or not table[-1]
        or not _PAIR_LABEL.fullmatch(table[-1][0].strip())
    ):
        return None
    width = len(table[0])
    if (
        width < 3
        or not all(c.strip() and not _numlike(c) for c in table[0])
        or len(set(table[0])) != width
    ):
        return None
    pairs = set()
    result = None
    for row in reversed(table[1:]):
        match = _PAIR_LABEL.fullmatch(row[0].strip()) if row else None
        if not match:
            break
        pair = frozenset(map(_region_column, match.groups()))
        values = [(j, c) for j, c in enumerate(row) if j and c.strip()]
        if len(pair) != 2 or max(pair) >= width or pair in pairs or len(values) != 1:
            return None
        j, v = values[0]
        if result not in (None, j) or not _probability(v):
            return None
        result = j
        pairs.add(pair)
    count = len(table) - len(pairs)
    if len(pairs) < 2 or count <= STAT_ROWS_LEFT:
        return None
    if any(
        len(r) != width or not all(parse_cell(c)[0] == "numeric" for c in r) for r in table[1:count]
    ):
        return None
    return f"A{numbers[0]}:{col_letter(width - 1)}{numbers[count - 1]}"


def outside_region(numbers, table, region):
    """一块之外有字的格子在哪里（指纹）。只看位置：块外的统计值改了不要紧，多一行、多一张表要紧。"""
    m = re.fullmatch(r"([A-Z]{1,3})(\d{1,7}):([A-Z]{1,3})(\d{1,7})", region)
    assert m is not None
    c0, c1 = _region_column(m[1]), _region_column(m[3])
    r0, r1 = int(m[2]), int(m[4])
    cells = ";".join(
        f"{n},{j}"
        for n, row in zip(numbers, table)
        for j, c in enumerate(row)
        if c.strip() and not (r0 <= n <= r1 and c0 <= j <= c1)
    )
    return hashlib.sha256(cells.encode("ascii")).hexdigest()[:16]


def xlsx_region(table, numbers, merges=()) -> str | None:
    """整张工作表读不成时，是不是「只有一块是数据、旁边是标题 / 统计结论」：是 → 那一块的范围（`"B5:F11"`）；有几块数据（该问用户读哪块）、
    别的块里数不比字少（可能是表的一部分）、或那一块就是整张表 = None。"""
    found = _data_region(table, numbers, merges)
    return found[0] if found else None


def _data_region(table, numbers, merges) -> tuple[str, bool] | None:
    """唯一数据块的区域、是否同时确认了针对这些列的汇总或比较报告。只为整表自动识别保留这项证据。"""
    blocks = xlsx_blocks(table, numbers, merges)
    data = [b for b in blocks if b[4]]
    rows = dict(zip(numbers, table))
    appendix = _stat_appendix(data, rows)
    if appendix:
        data.remove(appendix)
    if len(data) != 1 or len(blocks) < 2:
        return None
    for b0, b1, b2, b3, is_data in blocks:
        if is_data:
            continue
        cells = [
            rows[n][j].strip()
            for n in range(b0, b2 + 1)
            if n in rows
            for j in range(b1, min(b3 + 1, len(rows[n])))
            if rows[n][j].strip()
        ]
        nums = sum(1 for c in cells if _numlike(c))
        if nums >= len(cells) - nums:
            return None  # 不是以字为主的标题 / 说明（空一行之后的几条观测、零散的数）：可能是表的一部分，不丢它、不猜（Codex #3096）
    r0, c0, r1, c1, _d = data[0]
    return f"{col_letter(c0)}{r0}:{col_letter(c1)}{r1}", appendix is not None


def clip_merges(merges, region: str):
    """横向合并（`(行号, 首列, 末列)`）裁到 `region` 里、列号改成从这一块的第一列数。"""
    m = re.fullmatch(r"([A-Z]{1,3})(\d{1,7}):([A-Z]{1,3})(\d{1,7})", region)
    assert m is not None
    c0, c1 = _region_column(m[1]), _region_column(m[3])
    r0, r1 = int(m[2]), int(m[4])
    return [
        (row, max(a, c0) - c0, min(b, c1) - c0)
        for row, a, b in merges
        if r0 <= row <= r1 and a <= c1 and b >= c0 and a >= c0
    ]


#: 重名列里「这是统计量」的名字（维护者 2026-12-17 Desk c-965b7b8135 定 a）：跟它左边的数值列叫（`Mean volume (µm3) · STD`）
_STAT_CJK = frozenset({"标准差", "标准误", "误差", "样本数"})


def _stat_name(name: str) -> bool:
    last = name.rsplit(LAYER_SEP, 1)[-1].strip()
    tokens = _name_tokens(last)
    return (
        len(tokens) == 1 and (tokens[0] in _ERROR_WORDS or tokens[0] == "n")
    ) or last in _STAT_CJK


def _unique_names(names, cols, col0=0):
    """几列同名时各起一个名字（ADR 0247 P1；维护者定 a）：紧跟在数值列后面的统计列（STD / SD / SEM / SE / n …）前面加上左边那一列的名字，
    `Mean volume (µm3) · STD`；其余重名列后面加原表列号，`Value (C)`。`cols` 是各名字在原表里的列下标（0 起，相对 `col0`）。还重名 = None。"""
    count: dict[str, int] = {}
    for nm in names:
        count[nm] = count.get(nm, 0) + 1
    out = list(names)
    # 先给不是统计列的重名列加列号，统计列再跟（改过名的）左边那一列叫：`mean (A) · sd`
    for i, nm in enumerate(names):
        if count[nm] > 1 and not _stat_name(nm):
            out[i] = f"{nm} ({col_letter(col0 + cols[i])})"
    for i, nm in enumerate(names):
        if count[nm] < 2 or not _stat_name(nm):
            continue
        k = i - 1
        while k >= 0 and cols[k + 1] - cols[k] == 1 and _stat_name(names[k]):
            k -= 1
        if k >= 0 and cols[k + 1] - cols[k] == 1:
            out[i] = f"{out[k]}{LAYER_SEP}{nm}"
        else:
            out[i] = f"{nm} ({col_letter(col0 + cols[i])})"
    return out if len(set(out)) == len(out) else None


#: 组名只写在每组第一行的表，最多几组
GROUPS_ONCE_MAX = 12


def _groups_once(body) -> bool:
    """是不是「第一列的组名只写在每组第一行、第二列是组里的时间 / 编号」（`WT | 0`、`（空） | 1`…，ADR 0247 修订 2026-12-24 第三版）。
    证据缺一样就不是：第一行就有组名；2–`GROUPS_ONCE_MAX` 组、名字各不相同、不是数；每组至少两行；第二列每行都有、同一组里不重复
    （整张表只有「组名 + 数值」两列时，第二列就是数值：全是数即可，可以重复）；组里没有均值 / SD 这类统计行。补错组名 = 数据归错组，比不补更糟。"""
    if not body or len(body[0]) < 2:
        return False
    pair = len(body[0]) == 2
    starts = [i for i, r in enumerate(body) if r[0].strip()]
    names = [body[i][0].strip() for i in starts]
    if not 2 <= len(names) <= GROUPS_ONCE_MAX or starts[0] != 0 or len(set(names)) < len(names):
        return False

    def summary(v):  # 均值 / SD / SEM / n 这类统计行混在组里：不是观测
        return _stat_name(v) or v in _MEAN_CJK or set(_name_tokens(v)) & _MEAN_WORDS

    if any(_numlike(v) or summary(v) for v in names):
        return False
    for a, b in zip(starts, [*starts[1:], len(body)]):
        inner = [r[1].strip() for r in body[a:b]]
        if len(inner) < 2 or not all(inner):
            return False
        if not all(map(_numlike, inner)) if pair else len(set(inner)) < len(inner):
            return False
        if any(summary(v) for v in inner):
            return False
    return True


def _outside_merges(rows, row_numbers, merges) -> tuple[int, ...]:
    """组名那一列（第 0 列）用了合并单元格时，空着又不在任何一处合并范围里的数据行（下标）。合并的边界写明了每组到哪一行为止，
    边界之外的空格是「不知道是哪一组」，不接上面的组名。这一列一处合并都没有 = 空（组名只写一次、下面留空的常见写法，照旧补）。
    `merges`：竖着的合并 `(起行, 止行, 列)`，行是工作表行号；`row_numbers` 含表头那一行。"""
    spans = [(a, b) for a, b, col in merges if col == 0]
    if not spans or not row_numbers or len(row_numbers) != len(rows) + 1:
        return ()
    spans = [(a, b) for a, b in spans if any(a <= n <= b for n in row_numbers[1:])]
    if not spans:
        return ()
    return tuple(
        i
        for i, (n, r) in enumerate(zip(row_numbers[1:], rows))
        if not r[0].strip() and not any(a <= n <= b for a, b in spans)
    )


#: 汇总行的名字：均值 / 中位数一类、离散度一类、样本量一类（GraphPad Prism「列统计」导出的写法也在内）
_STAT_CENTRE = re.compile(
    r"(?:geometric\s+)?(?:mean|average|avg|median)|平均值?|均值|均数|平均数|中位数", re.I
)
_STAT_OTHER = re.compile(
    r"n|s\.?d\.?|s\.?e\.?m?\.?|std\.?(?:ev\.?)?|std\.?\s*(?:deviation|dev\.?|error(?:\s+of\s+(?:the\s+)?mean)?)"
    r"|standard\s+(?:deviation|error(?:\s+of\s+(?:the\s+)?mean)?)|variance|(?:number|no\.?|#)\s+of\s+(?:values|samples|cells|animals)|count"
    r"|(?:lower|upper)\s+95%\s+ci(?:\s+of\s+(?:the\s+)?mean)?|95%\s+ci|min(?:imum)?|max(?:imum)?|range|(?:25|75)%\s+percentile"
    r"|coefficient\s+of\s+variation|cv|标准差|标准误差?|样本量|例数|最小值|最大值",
    re.I,
)
#: 汇总行最多几行；去掉之后至少还要剩几行观测
STAT_ROWS_MAX = 12
STAT_ROWS_LEFT = 3


def _stat_rows(body) -> tuple[int, frozenset[int]] | None:
    """观测上方或下方附着的汇总行（`Mean | 26.5 | 21.1`、`SEM | …`、`n | …`）→ `(写行名的列, 那几行的下标)`；否则 None。
    证据缺一样就不是：前两列里有一列，写了字的格子**全是**统计量的名字、互不重名、至少一个是均值或中位数，其余行这一格都空着；这几行连在一起，
    在最上面或最下面；剩下的观测至少 `STAT_ROWS_LEFT` 行。样品名里夹着一个 `SEM`、按组分段各附一份汇总的表都不算（后者去掉汇总行会把几段混成一组）。"""
    for j in range(min(2, len(body[0]) - 1) if body else 0):
        at = [i for i, r in enumerate(body) if r[j].strip()]
        if not 1 <= len(at) <= STAT_ROWS_MAX or len(body) - len(at) < STAT_ROWS_LEFT:
            continue
        names = [body[i][j].strip().rstrip(":：=").strip() for i in at]
        if len(set(names)) < len(names) or at[-1] - at[0] + 1 != len(at):
            continue
        if at[0] != 0 and at[-1] != len(body) - 1:
            continue
        if any(map(_STAT_CENTRE.fullmatch, names)) and all(
            _STAT_CENTRE.fullmatch(n) or _STAT_OTHER.fullmatch(n) for n in names
        ):
            return j, frozenset(at)
    return None


def _sheet_lines(recs) -> tuple[tuple[int, str], ...]:
    """给用户点的那几行：`((行号, 原文), …)`，格子用制表符隔开；行数与长度的上界同文本表的 `_preview`。"""
    return tuple(
        (n, _clip_line("\t".join(c.strip() for c in r).rstrip())) for n, r in recs[:PREVIEW_LINES]
    )


def xlsx_layers(table, numbers, merges=(), *, start=None, col0=0):
    """XLSX 的表头读不成（`data_header_invalid`）时才问（ADR 0246）：是不是「两三层表头」或「夹着整列为空的分隔列」。
    → `(第一层的工作表行号, 层数, 列名, 删掉的列下标)`；不是 = None，调用方照旧报原来的错。最前面两列都没有列名、
    组名只写在每组第一行（`_groups_once`）时，第二列叫 `col2`（组名由 `_summarize` 补）。

    * 表头层：第一条数据行（数值列里有数，`_header_end`）之前的记录。`start` 没给时先去掉开头只有一格有字的标题行（`Figure 4B`）；
      给了 = 表头从这一行起（出图 / 提交拿记下的行号重读时）。最多 `LAYERS_MAX` 层。
    * 组名下面那一行数字说不准是水平还是第一轮观测（`_level_row`）：没给 `start` 就抛 `LevelRowUnsure` 问用户；`start` 是组名行 = 它是观测，
      `start` 正是那一行 = 它是最下一层列名，表头仍从组名行起。
    * 分隔列：表头层与数据行在这一列全空 → 删掉。表头空、下面有数据的不删（仍读不成，不替用户猜名字）。
    * 组名铺满它横向合并的那几格（`merges`）；这一层没有任何合并信息时，上面几层的空格子接左边的组名——只在最下一层这一格与组名那一格都有名字时
      （`ANT1 |（空）` 下面是 `PBMC | Leukemia`）。遇到分隔列就断开。最下一层只按合并铺（`mean | std | … |（空）`：空着的那格不属于左边那一列）。
    * 列名 = 各层的名字（去空、去掉与上一层相同的）用 `LAYER_SEP` 连起来；第一列空着叫 `col1`（与 `fill_header` 同一个叫法），别处空着 = None。
      两层以上时，同名的列**相邻**成串（同一组、下一层空着：几次重复）→ 依次加 ` · 1`、` · 2`…；其余重名按 `_unique_names`（ADR 0247 P1）。
    * 只有一层、也没有分隔列、也没有重名 = None（那是原来的读法管的事）；只有一层时不编号——组名只有一层、下面直接是数据的表（每行是一组、重复横排）不在本期。"""
    recs = [
        (n, list(r))
        for n, r in zip(numbers, table)
        if any(c.strip() for c in r) and (start is None or n >= start)
    ]
    if len(recs) < 2:
        return None
    width = max(len(r) for _, r in recs)
    recs = [(n, r + [""] * (width - len(r))) for n, r in recs]
    pointed = None
    if start is not None:
        # 用户指的是组名下面那一行数字：表头从上一条（组名行）起
        full = [(n, list(r)) for n, r in zip(numbers, table) if any(c.strip() for c in r)]
        p = next((i for i, (n, _r) in enumerate(full) if n == start), 0)
        wide = max(len(r) for _, r in full)
        rest = [r + [""] * (wide - len(r)) for _, r in full[max(p - 1, 0) :]]
        if p and len(rest) > 2 and _level_row(rest[0], rest[1], rest[2:]) != "data":
            pointed, start = start, full[p - 1][0]
            recs, width = [(n, r + [""] * (wide - len(r))) for n, r in full[p - 1 :]], wide
    k = _header_end(recs, _numeric_columns(recs, width))
    if 1 <= k < len(recs) - 1:
        # 组名下面一行是各组的重复编号（`1 2 3 1 2 3`）或共用的水平（`24 48 72 24 48 72`）：它也是表头
        if _counter_row(recs[k][1], recs[k + 1][1]) or pointed == recs[k][0]:
            k += 1
        else:
            verdict = _level_row(recs[k - 1][1], recs[k][1], [r for _, r in recs[k + 1 :]])
            if verdict == "unsure" and start is None:
                raise LevelRowUnsure(recs[k][0], _sheet_lines(recs))
            if verdict == "header":
                k += 1
    if k < 1 or k >= len(recs):
        return None
    head = recs[:k]
    if start is None:
        while len(head) > 1 and sum(1 for c in head[0][1] if c.strip()) <= 1:
            head = head[1:]
    elif head[0][0] != start:
        return None
    if len(head) > LAYERS_MAX:
        return None
    drop = tuple(j for j in range(width) if not any(r[j].strip() for _, r in head + recs[k:]))
    # 只有一层表头、组名横向合并盖住几列（`(空) | Sham（B1:G1）| (空) | TAC（I1:N1）`，下面直接是数据：每行一组、重复横排，ADR 0247 P2）
    spread_one = len(head) == 1 and any(
        c2 > c1 and c1 < width and head[0][1][c1].strip()
        for row, c1, c2 in merges
        if row == head[0][0]
    )
    once = (
        width > 2
        and 0 not in drop
        and 1 not in drop
        and not any(r[j].strip() for _, r in head for j in (0, 1))
        and _groups_once([r for _, r in recs[k:]])
    )
    if len(head) == 1 and not drop and not spread_one and not once:
        cells = [c.strip() for c in head[0][1] if c.strip()]
        if len(set(cells)) == len(cells):
            return None  # 一层、没有分隔列、也没有写出来的重名：那是原来的读法管的事
    if _side_by_side(recs[k:], width, drop):
        return None
    layers = [[c.strip() for c in r] for _, r in head]
    written = list(layers[-1])  # 最下一层原本写着的名字（铺组名之前）：只有它们之间的重名才另起名字
    spans: dict[int, list[tuple[int, int]]] = {}
    for row, c1, c2 in merges:
        spans.setdefault(row, []).append((c1, c2))
    for (n, _r), cells in zip(head, layers):
        for c1, c2 in spans.get(n, ()):
            if c1 >= width or not cells[c1]:
                continue
            for j in range(c1 + 1, min(c2, width - 1) + 1):
                if j in drop:
                    break
                cells[j] = cells[j] or cells[c1]
    bottom = layers[-1]
    for (n, _r), cells in zip(head[:-1], layers[:-1]):
        if n in spans:
            continue  # 这一层写了合并范围：组到哪儿为止以它为准，不再往右接（Codex #3075）
        anchor = None
        for j in range(width):
            if j in drop:
                anchor = None
            elif cells[j]:
                anchor = j
            elif anchor is not None and bottom[j] and bottom[anchor]:
                cells[j] = cells[anchor]
            else:
                anchor = None
    names = []
    for j in range(width):
        if j in drop:
            continue
        parts: list[str] = []
        for cells in layers:
            if cells[j] and (not parts or parts[-1] != cells[j]):
                parts.append(cells[j])
        names.append(LAYER_SEP.join(parts))
    if names and not names[0]:
        names[0] = "col1"
    if once:
        names[1] = "col2"
    if not all(names):
        return None
    kept_cols = [j for j in range(width) if j not in drop]
    out: list[str] = []
    i = 0
    while i < len(names):
        j = i
        # 两层以上：同名相邻成串就是几次重复。只有一层时只认合并铺开的那几格（表头里没写字的格子），写出来的重名交给下面的 `_unique_names`
        while (
            j + 1 < len(names)
            and names[j + 1] == names[i]
            and (len(head) > 1 or (spread_one and not written[kept_cols[j + 1]]))
        ):
            j += 1
        out += [f"{names[i]}{LAYER_SEP}{m}" for m in range(1, j - i + 2)] if j > i else [names[i]]
        i = j + 1
    if len(set(out)) != len(out):
        kept = [j for j in range(width) if j not in drop]
        seen: dict[str, int] = {}
        for nm in out:
            seen[nm] = seen.get(nm, 0) + 1
        # 最下一层空着、但名字是这一列自己在上一层写的（`x (time)` 竖着合并两行）：也是写出来的重名
        own = [
            next((r[j].strip() for _n, r in reversed(head) if r[j].strip()), "")
            for j in range(width)
        ]
        if any(seen[nm] > 1 and not own[j] for nm, j in zip(out, kept)):
            return (
                None  # 重名来自铺开的组名（组名只有一层、下面直接是数据：每行一组的表），不在本期
            )
        # 同一批个体的多个指标各有一列时间。把来源列号放在最前面，保留最后一层的时间单位；
        # Time (s) (A) 中最后一个括号很容易被当成安培。两列即使逐格相等也分别保留。
        if len(head) > 1 and (panels := conventions.subject_panels(out)):
            for i, _quantity, _members in panels:
                if seen[out[i]] > 1:
                    out[i] = f"{col_letter(col0 + kept[i])}{LAYER_SEP}{out[i]}"
        uniq = _unique_names(out, kept, col0)
        if uniq is None:
            return None
        out = uniq
    return head[0][0], len(head), tuple(out), drop


def xlsx_candidate(table, numbers, merges=(), *, start=None):
    """其余读法全都不成时，列出几种表头读法、打分挑一种（`ai_data_candidates`）→ 与 `xlsx_layers` 同一个形状；说不准 = None，照旧报原来的错。
    `start`：拿记下的表头行号重读，只看从那一行起的读法。"""
    recs = [(n, r) for n, r in zip(numbers, table) if any(c.strip() for c in r)]
    at = {n: i for i, (n, _r) in enumerate(recs)}
    if start is not None and start not in at:
        return None
    spans: dict[int, list[tuple[int, int]]] = {}
    for row, c1, c2 in merges:
        if row in at:
            spans.setdefault(at[row], []).append((c1, c2))
    found = candidates_mod.candidates(
        [r for _n, r in recs],
        spans,
        _numlike,
        LAYER_SEP,
        start=None if start is None else at[start],
    )
    got = candidates_mod.best(found)
    return None if got is None else (recs[got.start][0], got.depth, got.names, got.drop)


def _units_below(rows: list[list[str]]) -> bool:
    """XLSX：`rows`（第一条就是列名行、没有全空行）的第二条是不是单位行。判据与文本表同一套（`_name_like` / `_is_units_row`）：列名行像名字、
    第二条整行都是裸写的单位（空着的格子不算）、写着单位的那几列、第三条里得是数（空着不算，至少一格是数）。
    没有第三条、单位落在文字列上（`M | （空）`：性别是 M、数值缺失的一行**数据**）= 说不准，不切。"""
    if len(rows) < 3 or not _is_units_row(rows[1], len(rows[1])):
        return False
    names = [c for c in rows[0] if c.strip()]
    below = [d for u, d in zip(rows[1], rows[2]) if u.strip() and d.strip()]
    return bool(names) and _name_like(names) and bool(below) and all(_numlike(d) for d in below)


def unit_row_map(header, cells) -> dict[str, str]:
    """单位行 → `DataSummary.col_units`：空格子没有单位；闭集里的写法换成显示写法（`degC` → `°C`），其余原样。"""
    return {h: UNITS.get(c.strip(), c.strip()) for h, c in zip(header, cells) if h and c.strip()}


def _detect(text: str, suffix: str) -> TextLayout | RaggedLayout | None:
    """从内容定读法；不是表（没有成列的数据）→ None；像表但有列数不符的行 → `RaggedLayout`。

    **畸形行规则**（表头定下之后，数据区里列数不符的行一律不收）：数据块是文件末尾连续等宽的一段；块**之前**若还有等宽的非注释记录，
    说明块不是整张表（中间 / 开头有一行畸形），报 `RaggedLayout` 而不是把后缀当成新表；块之前只有列数不同的说明行 = 仪器导出的说明行，正常。
    尾部：空行忽略、`#` 开头的行忽略（注释）；其它列数不符的尾行（footer 也一样）一律算畸形，不静默丢弃。

    * 候选分隔符：`.csv` / `.tsv` / `.tab` 先只试自己的（干净的老文件逐字不变），不成才试其它（分号 CSV）；其余后缀四种都试。
    * 打分：数据块的记录数大的赢；相同则「像数」的格子占比高的赢（欧式小数 `1,5` 也算像数，所以 `1,5;2,5` 判分号、`1,5 2,5` 判空白）；
      再相同按 制表 / 分号 / 逗号 / 空白。`.txt` / `.dat` / `.asc` 的块里必须有数值列——散文、清单不是表。
    * 表头：块里第一条「有数值列的格子是数」的记录之前的记录是表头候选（0 条：表头可能是块外紧挨着的 `#` 行或带空格的列名行；
      还没有 = 没有表头，猜第一行）。候选 1 条 = 认得准；≥ 2 条（标题 + 列名、列名 + 单位）= 猜第一条「像名字」的，没认准。"""
    primary = {".csv": ",", ".tsv": "\t", ".tab": "\t"}.get(suffix)
    sample = text
    if len(sample) > SNIFF_CHARS:
        cut = sample.rfind("\n", 0, SNIFF_CHARS)
        sample = sample[: cut if cut > 0 else SNIFF_CHARS]
    # `.csv` / `.tsv` / `.tab`：先只认自己的分隔符，且数据块要覆盖全部非注释行（干净的老文件）；有说明行 / 列数对不上就和别的分隔符
    # 一起比（自己的排在并列时的最前）。否则分号 CSV 里带逗号的数会被当成逗号分隔的表。
    stages = (
        [(primary,), (primary, *(d for d in _SNIFF_ORDER if d != primary))]
        if primary
        else [_SNIFF_ORDER]
    )
    for stage_no, stage in enumerate(stages):
        best = None
        for pref, d in enumerate(stage):
            recs = delimited_records(sample, d)
            blk = _block(recs)
            if blk is None:
                continue
            width, block, plain = blk
            if primary and stage_no == 0 and len(block) != plain:
                continue
            numeric = _numeric_columns(block, width)
            if (primary is None or stage_no == 1) and not numeric and d != primary:
                continue
            cells = [c.strip() for _, r in block[1:] for c in r if c.strip()]
            frac = sum(_numlike(c) for c in cells) / len(cells) if cells else 0.0
            key = (len(block), round(frac, 3), -pref)
            if best is None or key > best[0]:
                best = (key, d, width, block, numeric, recs)
        if best is None:
            continue
        _key, d, width, block, numeric, recs = best
        if any(r[0] < block[0][0] and not _is_hash(r[1]) and len(r[1]) == width for r in recs):
            first = next(r for r in recs if not _is_hash(r[1]) and len(r[1]) == width)
            return RaggedLayout(d, first[0])
        # 表头候选
        k = _header_end(block, numeric)
        if k >= 1:
            return _pick_header(d, block, width, k)
        first_line = block[0][0]
        prev = next((r for r in reversed(recs) if r[0] < first_line), None)
        if prev is not None:
            raw = re.split(r"\r\n|\r|\n", sample)[prev[0] - 1] if d == "ws" else ""
            hdr = resolve_header(prev[1], raw, d, width)
            if (_is_hash(prev[1]) or d == "ws") and len(hdr) == width and all(hdr):
                return TextLayout(d, prev[0], True)
        if _headerless(block):
            return TextLayout(d, first_line, False, no_header=True)
        return TextLayout(d, first_line, False)
    return _ragged_hint(sample)


def _is_units_row(cells, width: int) -> bool:
    """整行都是裸写的单位（`nm  a.u.`）：括号包着的（`(a) (b)`、`[mV] [s]`）既可能是单位也可能就是列名，仍交给用户在两行里点（`unsure`），不当单位行。"""
    return (
        len(cells) == width
        and _units_like(cells)
        and not any(_numlike(c) or _UNITS_CELL.match(c.strip()) for c in cells)
    )


def _units_follow(block, pick, k: int, width: int) -> bool:
    """`pick`（表头记录）的**下一条**记录是单位行，且它正好是第一条数据行（块里下标 `k`）之前的最后一条：`Wavelength  Intensity` / `nm  a.u.` / 数据。
    只认「整行都是单位写法、没有一格像数」的行（`_units_like`）；表头与数据之间还有别的记录、或下一条就是数据，都不是。"""
    i = next((n for n, r in enumerate(block) if r is pick), None)
    if i is None or i + 1 != k - 1:
        return False
    return _is_units_row(block[i + 1][1], width)


def _clip_line(t: str) -> str:
    """一行原文给人看：控制字符换空格（保留制表符），超长截断。表里的文字是不可信输入，只显示。"""
    t = re.sub(r"[\x00-\x08\x0b-\x1f\x7f]", " ", t)
    return t if len(t) <= PREVIEW_CHARS else t[: PREVIEW_CHARS - 1] + "…"


#: 表头行之前被跳过的说明行，最多给多少行
LEAD_MAX_LINES = 20


def _lead(lines: list[str], header_line: int) -> tuple[tuple[int, str], ...]:
    """表头行之前的原文行（说明行）：`((物理行号, 原文),…)`，空行不给，最多 `LEAD_MAX_LINES` 行，每行长度有上界。"""
    out = []
    for n in range(1, min(header_line, len(lines) + 1)):
        if lines[n - 1].strip():
            out.append((n, _clip_line(lines[n - 1])))
            if len(out) >= LEAD_MAX_LINES:
                break
    return tuple(out)


def _declared_axes(lead, delimiter):
    """编号的 x/y 本身没有量名。只读明确的两轴标签或一条 Y against X 标题，不采用其余说明。"""
    if delimiter not in (",", ";", "\t"):
        return ()
    fields = {}
    for _, text in lead:
        if not text.startswith("#") or text.endswith("…"):
            continue
        try:
            parts = next(csv.reader([text[1:]], delimiter=delimiter, strict=True))
        except csv.Error:
            continue
        if len(parts) < 2:
            continue
        field = parts[0].strip().lower().replace(" ", "")
        if field not in ("xlabel", "ylabel", "name", "title"):
            continue
        if field in fields or any(s.strip() for s in parts[2:]):
            return ()
        fields[field] = parts[1].strip()
    if "xlabel" in fields or "ylabel" in fields:
        x, y = fields.get("xlabel", ""), fields.get("ylabel", "")
    else:
        if len(fields) != 1:
            return ()
        title = next(iter(fields.values()))
        pair = re.split(r"\s+(?:against|vs\.?|versus)\s+", title, flags=re.I)
        if len(pair) != 2:
            return ()
        y = pair[0].rpartition(":")[2].strip()
        x = pair[1].partition(":")[0].strip()
        x = re.sub(r"\s+\((?:plotted|source) data\)$", "", x, flags=re.I)
        x = re.sub(r",\s*\w+\s*=\s*[-+.\d ]+$", "", x)
    for name in (x, y):
        if (
            not re.fullmatch(r"[\w ().^+\-*/,%°µ\[\]]{1,48}", name)
            or not any(c.isalpha() for c in name)
            or re.search(r"\b(?:and|or|vs|versus|against)\b", name, flags=re.I)
            or any(name.count(a) != name.count(b) for a, b in ("()", "[]"))
            or "," in re.sub(r"\([^()]*\)", "", name)
        ):
            return ()
    return x, y


def _titles(book, sheet, s: DataSummary) -> tuple[str, ...]:
    """工作簿里表头上方的文字（标题、说明）；点名了一块时只看这一块那几列，免得把旁边那张表的标题算进来。"""
    if s.header_line is None:
        return ()
    c0, _r0, c1, _r1 = region_bounds(s.region) if s.region else (0, 0, MAX_COLUMNS, 0)
    out = []
    for n, row in zip(getattr(book, "row_numbers", ()), book.read(book.resolve(sheet).index)):
        if n >= s.header_line or len(out) >= LEAD_MAX_LINES:
            break
        text = " ".join(c.strip() for c in row[c0 : c1 + 1] if c.strip())
        if text:
            out.append(_clip_line(text))
    return tuple(out)


def _preview(text: str, guess: int) -> tuple[tuple[int, str], ...]:
    """没认准时给用户点的那几行原文：`((物理行号, 原文),…)`。行数与每行长度都有上界；控制字符换成空格（表里的文字是不可信输入，只显示）。"""
    lines = re.split(r"\r\n|\r|\n", text, maxsplit=PREVIEW_MAX_LINES)[:PREVIEW_MAX_LINES]
    last = min(len(lines), max(PREVIEW_LINES, guess + 5))
    out = []
    for n in range(1, last + 1):
        out.append((n, _clip_line(lines[n - 1])))
    return tuple(out)


@dataclass(frozen=True)
class TextTable:
    """`read_text_table` 的结果。`status`：`ok`（认得准）/ `unsure`（能读成列但表头行是猜的）/ `unreadable`（读不了，`code` 是 `ERROR_CODES` 里的稳定码）。
    `preview` 只在 `unsure` 时有（原文行，有上界）；`summary` 在 `unreadable` 时为 None，`unsure` 且猜的表头读不出合格的表（空 / 重复列名）时也为 None。"""

    status: str
    code: str | None = None
    delimiter: str | None = None
    header_line: int | None = None
    columns: int | None = None
    rows: int | None = None
    preview: tuple[tuple[int, str], ...] = ()
    summary: DataSummary | None = None
    #: 表头行之前被跳过的说明行（`_lead`）；只给数据概览端点用，不进 `to_dict`（`/api/ai/data-files` 的响应不变）
    lead: tuple[tuple[int, str], ...] = ()
    #: 实际用的编码（`TEXT_ENCODINGS`）；解码之前就读不了的（太大 / 二进制 / 解不开）是 None
    encoding: str | None = None

    def to_dict(self) -> dict:
        out = {
            "status": self.status,
            "code": self.code,
            "delimiter": DELIMITER_NAMES.get(self.delimiter) if self.delimiter else None,
            "encoding": self.encoding,
            "header_row": self.header_line,
            "columns": self.columns,
            "rows": self.rows,
            "preview": [{"line": n, "text": t} for n, t in self.preview],
        }
        if self.summary is not None and self.summary.large is not None:
            out["large"] = True  # 大表（读它要几十秒）；小表的响应没有这一项
        return out


#: 文本表格认的编码（稳定名，给界面显示；不外露 Python 的 codec 名）。判定规则只有这一条、确定且可解释：
#: 先看 BOM（UTF-8 BOM / UTF-16 LE·BE），没有 BOM 就严格按 UTF-8 解，失败再严格按 GB18030 解（覆盖 GBK / GB2312），都失败 = 读不了。
#: 不探测、不打分、不引第三方库；**不加** Big5 / Shift-JIS / Latin-1 / Windows-1252：它们的字节大多也是合法的 GB18030，
#: 先后顺序只会把一种编码的文字悄悄解成另一种的乱码（Latin-1 更是什么字节都解得开），科研数据被静默读错比说「读不了」严重。
TEXT_ENCODINGS = ("utf-8", "utf-8-bom", "utf-16le", "utf-16be", "gb18030")
#: 生成的脚本里 `.decode(...)` 用的 codec 名；UTF-8 / UTF-8 BOM 不在表里（脚本沿用 `read_delimited` 的 `utf-8-sig`，逐字不变）
_SCRIPT_CODECS = {"utf-16le": "utf-16", "utf-16be": "utf-16", "gb18030": "gb18030"}


#: 大表脚本里总是显式写出 codec（读法的一部分）：编码名 → Python codec 名
_LARGE_CODECS = {
    "utf-8": "utf-8",
    "utf-8-bom": "utf-8-sig",
    "utf-16le": "utf-16",
    "utf-16be": "utf-16",
    "gb18030": "gb18030",
}


def large_codec(encoding: str | None) -> str:
    return _LARGE_CODECS.get(encoding or "", "utf-8")


def script_codec(encoding: str | None) -> str | None:
    """脚本必须显式写出的 codec 名；`None` = 用 `read_delimited`（UTF-8 / UTF-8 BOM，与此前生成的脚本逐字相同）。"""
    return _SCRIPT_CODECS.get(encoding or "")


def _plausible_cjk(text: str) -> bool:
    """GB18030 严格解码通过之后的合理性检查：映射到私用区 / 未分配码位的文字多半是别的编码（Big5 / Shift-JIS）被硬解，拒绝。"""
    return not any(
        unicodedata.category(ch) in ("Co", "Cn", "Cs") for ch in set(text) if ch > "\x7f"
    )


def decode_text(raw: bytes) -> tuple[str, str] | None:
    """`(文本, 编码名)`；认不出 = `None`（调用方报 `data_decode_error`）。父进程唯一的解码入口，生成的脚本用同一个 codec 名
    `bytes.decode` 同一份字节（`script_codec`），不经平台换行转换，读出的就是父进程读的那段文本。"""
    try:
        if raw.startswith(b"\xef\xbb\xbf"):
            return raw.decode("utf-8-sig"), "utf-8-bom"
        if raw.startswith(b"\xff\xfe\x00\x00") or raw.startswith(b"\x00\x00\xfe\xff"):
            return None  # UTF-32：不支持
        if raw.startswith(b"\xff\xfe"):
            return raw.decode("utf-16"), "utf-16le"
        if raw.startswith(b"\xfe\xff"):
            return raw.decode("utf-16"), "utf-16be"
    except UnicodeDecodeError:
        return None
    try:
        return raw.decode("utf-8"), "utf-8"
    except UnicodeDecodeError:
        pass
    try:
        text = raw.decode("gb18030")
    except UnicodeDecodeError:
        return None
    return (text, "gb18030") if _plausible_cjk(text) else None


def _unreadable(code: str) -> TextTable:
    return TextTable("unreadable", code=code)


def _read_small_text_table(
    path: str | Path, *, header_row: int | None = None, keep_rows: bool = True
) -> TextTable:
    """读一个文本表格（`.csv` / `.tsv` / `.tab` / `.txt` / `.dat` / `.asc`）：嗅探读法 → 按读法解析 → 受控摘要。**不抛异常**，读不了就是
    `status == "unreadable"`。`header_row`（1 起的物理行号）是调用方指定的「每列名字在第几行」，不给就用嗅探的。

    上限沿用 `MAX_BYTES` / `MAX_ROWS` / `MAX_COLUMNS`。只读：数据文件不被改写。后缀是 `.csv` / `.tsv` / `.tab` 而嗅探不出读法时，
    退回老读法（第一行是表头、按后缀分隔），错误码与 v1 逐字相同。"""
    p = Path(path)
    suffix = _effective_suffix(p)
    try:
        size = p.stat().st_size
        if size > SMALL_BYTES:
            return _unreadable("data_too_large")
        raw = p.read_bytes()
    except OSError:
        return _unreadable("data_unreadable")
    if b"\x00" in raw and not raw.startswith((b"\xff\xfe", b"\xfe\xff")):
        return _unreadable("data_binary")  # 有 BOM 的 UTF-16 本来就带 NUL 字节，解码后再查
    decoded = decode_text(raw)
    if decoded is None:
        return _unreadable("data_decode_error")
    text, encoding = decoded

    def _tt(*a, **kw):
        return TextTable(*a, encoding=encoding, **kw)

    if "\x00" in text:
        return _unreadable("data_binary")
    if _ctrl_heavy(text):
        return _unreadable("data_binary")  # 控制字符占 2% 以上：不是文本
    if not text.strip():
        return _unreadable("data_empty")
    if suffix in XVG_SUFFIXES:
        text = xvg_text(text)  # 脚本里调用的是同一个函数（见 `ai_data_template._reader_expr`）
    if suffix in JSONL_SUFFIXES:
        if encoding not in ("utf-8", "utf-8-bom"):
            return _unreadable(
                "data_decode_error"
            )  # JSON Lines 只认 UTF-8（可带 BOM）：脚本里写死 `utf-8-sig`
        try:
            text = jsonl_text(text, MAX_COLUMNS)  # 脚本里调用的是同一个函数
        except JsonlError as exc:
            return _unreadable(exc.code)
        header_row = None  # 表头永远是改写后的第 1 行：调用方指定的行号对它没有意义
    if text.count("\n") + text.count("\r") > 2 * SMALL_ROWS + 1000:
        return _unreadable("data_too_long")
    sha = hashlib.sha256(raw).hexdigest()
    try:
        layout = TextLayout(",", 1, True) if suffix in JSONL_SUFFIXES else _detect(text, suffix)
    except csv.Error:
        return _unreadable("data_malformed")
    if isinstance(layout, RaggedLayout):
        if header_row is None:
            return _tt(
                "unreadable",
                code="data_ragged",
                delimiter=layout.delimiter,
                header_line=layout.line,
                preview=_preview(text, layout.line),
            )  # 猜的表头行与原文预览一并给出：用户点对表头行后按它读（指定行之后的畸形行同样拒绝）
        layout = TextLayout(layout.delimiter, layout.line, True)
    if layout is None:
        if suffix not in CSV_SUFFIXES + TSV_SUFFIXES:
            return _unreadable("data_not_table")
        delim = "\t" if suffix in TSV_SUFFIXES else ","
        layout = TextLayout(delim, 0, True)  # 老读法：行号 0 = 「第一条非空记录」
    delim = layout.delimiter
    lines = re.split(r"\r\n|\r|\n", text)
    if header_row is not None and not 1 <= header_row <= len(lines):
        return _tt(
            "unreadable", code="data_header_row_invalid", preview=_preview(text, 1)
        )  # 指定的行不在文件里：原文照给，用户可以重新点一行
    if layout.header_line == 0 and header_row is None:
        # 老读法（嗅探不出）：错误码与 v1 一致，行号按记录序号（与 v1 一致）
        try:
            table = list(csv.reader(io.StringIO(text, newline=""), delimiter=delim))
        except csv.Error:
            return _unreadable("data_malformed")
        if table:  # 整列判定与脚本里的 `table_from_text` 同一个（`tag_columns`）
            table = [table[0], *tag_columns(table[0], table[1:], delim)]
        try:
            summ = _summarize(
                table,
                path_name=p.name,
                sha256=sha,
                size=size,
                keep_rows=keep_rows,
                row_numbers=list(range(1, len(table) + 1)),
                parse=parse_cell,
                delimiter=delim,
                header_line=1,
                encoding=encoding,
            )
        except DataSourceError as exc:
            return _unreadable(exc.code)
        return _tt(
            "ok", delimiter=delim, header_line=1, columns=len(summ.columns),
            rows=summ.row_count if summ.row_count is not None else len(summ.rows), summary=summ,
        )  # fmt: skip
    line = header_row if header_row is not None else layout.header_line
    # 读法里的 header_row：干净的老文件（首行表头、非空白分隔、没有 `#` 行）仍写 None，脚本与 v1 / 老版同一行；其余一律显式
    first_physical = next((i + 1 for i, ln in enumerate(lines) if ln.strip()), 1)
    script_header: int | None = line
    if delim != "ws" and line == first_physical and not re.search(r"(?m)^\s*#", text):
        script_header = None
    # 单位行只在读的就是嗅探认出的那一行表头时才切：用户另指一行（`header_rows`）= 他在说「读法由我定」，不替他猜单位行
    units = bool(layout.units and line == layout.header_line)
    # 没有表头行同理：只在读的就是嗅探认出的那一行时才成立（用户另指一行 = 读法由他定；摘要的 `header_line` 传回来重读时正是这一行，读出同一张表）
    no_header = bool(layout.no_header and line == layout.header_line)
    tail_data = False
    try:
        header, rows, row_lines = (
            table_from_text(text, delim, script_header, True)
            if units
            else table_from_text(text, delim, script_header, False, no_header)
        )
    except csv.Error:
        return _unreadable("data_malformed")
    except NamelessTailData:  # 表头末尾没有名字的列里有数据：与名字空的列一样是 `data_header_invalid`（下面 `_summarize` 前统一处理）
        header, rows, row_lines, tail_data = [], [], [], True
    if not header and not tail_data:
        if header_row is not None:
            return _tt(
                "unreadable", code="data_header_row_invalid", delimiter=delim,
                header_line=line, preview=_preview(text, line),
            )  # fmt: skip
        return _unreadable("data_empty")
    guessed = not layout.sure and header_row is None
    try:
        if tail_data:
            raise DataSourceError("data_header_invalid")
        summ = _summarize(
            [header, *rows],
            path_name=p.name,
            sha256=sha,
            size=size,
            keep_rows=keep_rows,
            row_numbers=[line, *row_lines],
            parse=parse_cell,
            delimiter=delim,
            header_row=script_header,
            header_line=line,
            encoding=encoding,
            units_row=units,
            unit_cells=layout.unit_cells if units else (),
            no_header=no_header,
        )
    except DataSourceError as exc:
        if guessed and exc.code == "data_header_invalid":
            return _tt(
                "unsure", delimiter=delim, header_line=line, columns=len(header),
                preview=_preview(text, line), lead=_lead(lines, line),
            )  # fmt: skip
        if (
            header_row is not None
        ):  # 用户指定的行读不成表（畸形行 / 列名空或重复…）：原文照给，用户可以再点一行
            return _tt(
                "unreadable", code=exc.code, delimiter=delim, header_line=line,
                preview=_preview(text, line),
            )  # fmt: skip
        return _unreadable(exc.code)
    if delim == "," and qualified_sources(summ.columns):
        columns, cells = derived_neutral("qualified", header, rows)
        summ = replace(summ, neutral_columns=columns, neutral_cells=cells)
    lead = _lead(lines, line)
    if (
        lead
        and len(summ.columns) >= 4
        and summ.columns[0].lower().startswith("x[")
        and not any(column_unit(c, summ) for c in summ.columns)
    ):
        summ = replace(summ, coordinate_labels=_declared_axes(lead, delim))
    return _tt(
        "unsure" if guessed else "ok",
        delimiter=delim,
        header_line=line,
        columns=len(summ.columns),
        rows=summ.row_count if summ.row_count is not None else len(summ.rows),
        preview=_preview(text, line) if guessed else (),
        summary=summ,
        lead=lead,
    )


# --------------------------------------------------------------------------- 大表（流式读）
#: 大表读法：一遍校验（sha256 / 编码 / 二进制 / 行数）+ 一遍解析统计，内存只与列数和有界的集合有关；嗅探、预览、说明行取开头这一段
LARGE_HEAD_BYTES = 1024 * 1024
_CHUNK_BYTES = 4 * 1024 * 1024
_CTRL_DELETE = {c: None for c in range(32) if chr(c) not in "\t\r\n\f"}
_LARGE_CACHE: dict = {}
_LARGE_CACHE_MAX = 6
_LARGE_LOCK = threading.Lock()


def _stream_check(p: Path) -> tuple[str, str, str, int] | str:
    """大表的一遍校验：`(sha256, 编码名, 打开用的 codec, 行结束符个数)`，或稳定错误码。判定规则与 `decode_text` / `_read_small_text_table` 的
    整份读逐条一致（BOM → UTF-8 BOM / UTF-16；否则严格 UTF-8，再严格 GB18030 + 合理性；NUL / 控制字符占 2% 以上 = 二进制；全空白 = 空），
    只是分块增量解码，不把整份文件读进内存。"""
    sha = hashlib.sha256()
    total = 2 * p.stat().st_size  # 两遍：sha256 / NUL，再增量解码；进度按两遍合计
    read = 0
    with p.open("rb") as fh:
        head = fh.read(4)
        fh.seek(0)
        nul = False
        for chunk in iter(lambda: fh.read(_CHUNK_BYTES), b""):
            sha.update(chunk)
            read += len(chunk)
            progress.tick("validate", read, total)
            if not nul and b"\x00" in chunk:
                nul = True
    digest = sha.hexdigest()
    if head.startswith((b"\xff\xfe\x00\x00", b"\x00\x00\xfe\xff")):
        return "data_decode_error"
    if head.startswith(b"\xef\xbb\xbf"):
        attempts = [("utf-8-sig", "utf-8-bom")]
    elif head.startswith((b"\xff\xfe", b"\xfe\xff")):
        attempts = [("utf-16", "utf-16le" if head.startswith(b"\xff\xfe") else "utf-16be")]
    else:
        if nul:
            return "data_binary"
        attempts = [("utf-8", "utf-8"), ("gb18030", "gb18030")]
    for codec, label in attempts:
        dec = codecs.getincrementaldecoder(codec)(errors="strict")
        chars = ctrl = lines = 0
        content = False
        exotic: set[str] = set()
        try:
            with p.open("rb") as fh:
                last = False
                while not last:
                    chunk = fh.read(_CHUNK_BYTES)
                    last = not chunk
                    read += len(chunk)
                    progress.tick("validate", min(read, total), total)
                    text = dec.decode(chunk, final=last)
                    if "\x00" in text:
                        return "data_binary"
                    chars += len(text)
                    ctrl += len(text) - len(text.translate(_CTRL_DELETE))
                    lines += text.count("\n") + text.count("\r")
                    content = content or (bool(text) and not text.isspace())
                    if codec == "gb18030":
                        exotic.update(ch for ch in set(text) if ch > "\x7f")
        except UnicodeDecodeError:
            continue
        if codec == "gb18030" and not _plausible_cjk("".join(exotic)):
            return "data_decode_error"
        if ctrl > max(8, chars // 50):
            return "data_binary"
        if not content:
            return "data_empty"
        return digest, label, codec, lines
    return "data_decode_error"


def _head_text(p: Path, codec: str) -> str:
    """文件开头一段（到最后一个换行为止）解码后的文字：嗅探 / 预览 / 说明行用。"""
    with p.open("rb") as fh:
        raw = fh.read(LARGE_HEAD_BYTES)
    text = codecs.getincrementaldecoder(codec)(errors="strict").decode(raw, final=False)
    cut = max(text.rfind("\n"), text.rfind("\r"))
    return text[: cut + 1] if cut > 0 and len(raw) >= LARGE_HEAD_BYTES else text


def _header_invalid_on_tail(body):
    """把流式读里 `cut_tail` 抛的 `NamelessTailData` 换成 `DataSourceError("data_header_invalid")`（逐行透传，其余原样）。"""
    try:
        yield from body
    except NamelessTailData:
        raise DataSourceError("data_header_invalid") from None


def _scan_summary(
    header_cells,
    body,
    *,
    path_name: str,
    sha256: str,
    size: int,
    parse,
    delimiter: str | None,
    header_row: int | None,
    header_line: int,
    encoding: str | None,
    units_row: bool,
    path: str | None = None,
    pos=None,
    no_header: bool = False,
    col_tags: dict | None = None,
) -> DataSummary:
    """大表的一遍扫描：`_summarize` 的流式版（同样的列统计、同样的错误码），行不进内存。结构线索用有界集合（`_Facts`）。
    除受控摘要外留下精确的整表统计（行数、每列有限数值的个数 / 最小 / 最大）与前 `LARGE_PREVIEW_ROWS` 行。"""
    header, body = _trim_tail(fill_header([h.strip() for h in header_cells]), body)
    if len(header) > MAX_COLUMNS:
        raise DataSourceError("data_too_wide", str(len(header)))
    if any(not h for h in header) or len(set(header)) != len(header):
        raise DataSourceError("data_header_invalid")
    ncols = len(header)
    per = {h: ColumnSummary(h) for h in header}
    cols = [per[h] for h in header]
    levels = {h: set() for h in header}
    lvls = [levels[h] for h in header]
    stats = {h: ColStat() for h in header}
    sts = [stats[h] for h in header]
    dvals: list[set] = [set() for _ in header]
    id_cols = [j for j, h in enumerate(header) if _id_name(h)]
    id_sets = {j: set() for j in id_cols}
    id_n = dict.fromkeys(id_cols, 0)
    id_nonint = dict.fromkeys(id_cols, False)
    id_over: set[int] = set()
    seq = {j: _SeqTrack() for j, h in enumerate(header) if _may_number_rows(h)}
    first_set: set[str] = set()
    first_ok = True
    count = 0
    preview: list[list[str]] = []
    pnums: list[int] = []
    for n, r in _header_invalid_on_tail(body):
        if len(r) != ncols:
            raise DataSourceError("data_ragged")
        count += 1
        if count > MAX_ROWS:
            raise DataSourceError("data_too_long", str(count))
        if not count & 0xFFFF and pos is not None:  # 每 65536 行：记已读字节、查取消
            progress.tick("scan", pos(), size)
        if count <= LARGE_PREVIEW_ROWS:
            preview.append(r)
            pnums.append(n)
        for j in range(ncols):
            cell = r[j]
            cls, v = parse(cell)
            s = cols[j]
            if cls == "numeric":
                s.numeric += 1
                if col_tags and col_tags.get(j) is True:
                    s.percent_numeric += 1
                st = sts[j]
                st.numeric += 1
                if st.lo is None:
                    st.lo = st.hi = v
                elif v < st.lo:
                    st.lo = v
                elif v > st.hi:
                    st.hi = v
            elif cls == "text":
                s.text_count += 1
                when = parse_when(cell)
                if when is not None:
                    s.dates += 1
                    if len(dvals[j]) < 2:  # 只为「是不是只有一个日期」：见到第二个就不再收
                        dvals[j].add(when)
                if len(s.text) < TEXT_SAMPLES:
                    s.text.append(cell.strip())
                lv = lvls[j]
                if len(lv) <= MAX_GROUP_LEVELS:
                    lv.add(cell.strip())
            elif cls == "empty":
                s.empty += 1
            else:
                s.nan += 1
        for j, tr in seq.items():
            if tr.ok:
                tr.feed(*parse(r[j]))
        if first_ok:
            lab = r[0].strip()
            if lab in first_set or len(first_set) >= STRUCTURE_SET_CAP:
                first_ok = False
                first_set = set()
            else:
                first_set.add(lab)
        for j in id_cols:
            c = r[j].strip()
            if not c:
                continue
            id_n[j] += 1
            if j not in id_over:
                id_sets[j].add(c)
                if len(id_sets[j]) > STRUCTURE_SET_CAP:
                    id_over.add(j)
            if not id_nonint[j]:
                kind, num = parse(c)
                if kind == "numeric" and not num.is_integer():
                    id_nonint[j] = True
    if count == 0:
        raise DataSourceError("data_empty")
    first = header[0]
    first_labels = (
        first_set
        if first_ok
        and per[first].kind == "text"
        and per[first].nan == 0
        and per[first].text_count == count
        else None
    )
    ids: dict[str, tuple[int, int, bool]] = {}
    capped = set()
    for j in id_cols:
        h = header[j]
        k = per[h]
        if k.kind not in ("text", "numeric") or k.nan:
            continue
        ids[h] = (id_n[j], len(id_sets[j]), not (k.kind == "numeric" and id_nonint[j]))
        if j in id_over:
            capped.add(h)
    layout, groups, id_like, repeats = _structure_from(
        header, per, levels, count, _Facts(first_labels, ids, frozenset(capped))
    )
    return DataSummary(
        path_name=path_name,
        sha256=sha256,
        size=size,
        columns=header,
        rows=[],
        per_column=per,
        layout=layout,
        groups=groups,
        id_like=id_like,
        row_index=[
            h
            for j, h in enumerate(header)
            if j in seq and seq[j].holds() and seq[j].n == count and h not in id_like
        ],
        # 取值全相同的列（口径同 `constant_columns`）：数值列看扫描留下的精确最小 / 最大，日期列看上面收的至多两个不同日期
        constant=[
            h
            for j, h in enumerate(header)
            if (per[h].kind == "numeric" and stats[h].lo is not None and stats[h].lo == stats[h].hi)
            or (per[h].kind == "date" and len(dvals[j]) == 1)
        ],
        repeats=repeats,
        row_count=count,
        delimiter=delimiter,
        header_row=header_row,
        header_line=header_line,
        encoding=encoding,
        units_row=units_row,
        no_header=no_header,
        col_tags=dict(col_tags or {}),
        large=LargeInfo(count, stats, preview, pnums, path),
    )


def _old_reader_stream(fh, delimiter):
    """老读法（嗅探不出读法的 `.csv` / `.tsv`）：第一条非空记录是表头，行号按记录序号（含空行；与 v1 一致）。"""
    reader = csv.reader(fh, delimiter=delimiter)
    for n, row in enumerate(reader, start=1):
        if any(c.strip() for c in row):
            yield n, row


#: 大表整列判定的预扫：先只看开头这么多行，没有哪一列还可能符合就不再读第二遍（绝大多数大表没有带 `%` / 小数逗号的列）
TAG_HEAD_ROWS = 2000


def _large_tags(p, codec, delim, script_header, units, no_header, size) -> dict:
    """大表的整列判定 `{列下标: 真 = 百分号 / 假 = 小数逗号}`（判据与小表整份读的 `tag_columns` 是同一个 `ColumnTagger`）：开头 `TAG_HEAD_ROWS` 行里
    没有任何一列还可能符合就是空；否则再整份读一遍（流式，可取消）定下来。表头读不出来 / 尾部没有名字的列有数据等错误这里不管，留给紧接着的扫描按原样报。"""
    try:
        with io.TextIOWrapper(p.open("rb"), encoding=codec, newline="") as fh:
            header, body = iter_table(fh, delim, script_header, units, no_header)
            if not header:
                return {}
            tagger = ColumnTagger(len(header), delim)
            for _n, cells in itertools.islice(body, TAG_HEAD_ROWS):
                tagger.feed(cells)
            # 「开头没有符合的列」不等于「后面不会有」：小数逗号列可以以整数开头（`1`、`2`……到第 2001 行才出现 `1,5`），百分号列可以以空格开头。
            # 只有每一列都已经被开头的某一格否掉（既不可能整列带 %，也不可能整列小数逗号）才省掉第二遍（Codex #2346 P2）
            if not (any(tagger.pct) or any(tagger.dec)):
                return {}
            for count, (_n, cells) in enumerate(body, start=1):
                tagger.feed(cells)
                if not count & 0xFFFF:
                    progress.tick("scan", fh.buffer.tell(), size)
            return tagger.tags()
    except NamelessTailData:
        return {}


def _read_large_text_table(p: Path, *, header_row: int | None, size: int) -> TextTable:
    """大表（超过 `SMALL_BYTES` / `SMALL_ROWS`）的 `read_text_table`：判定与小表同一套（同一个 `_detect`、同一组错误码与「认得准 / 猜的」口径），
    只是流式读。`.xvg` 要整份改写文本，大表不支持（`data_too_large`）。嗅探 / 预览 / 说明行只看开头 `LARGE_HEAD_BYTES`；
    读法里的 `header_row` 在大表里总是显式的行号（不去判断「整份没有 `#` 行」）。"""
    suffix = _effective_suffix(p)
    if suffix in XVG_SUFFIXES + JSONL_SUFFIXES:
        return _unreadable("data_too_large")  # 要整份改写文本，大表不支持
    try:
        checked = _stream_check(p)
    except OSError:
        return _unreadable("data_unreadable")
    if isinstance(checked, str):
        return _unreadable(checked)
    sha, encoding, codec, newlines = checked
    if newlines > 2 * MAX_ROWS + 1000:
        return _unreadable("data_too_long")

    def _tt(*a, **kw):
        return TextTable(*a, encoding=encoding, **kw)

    try:
        text = _head_text(p, codec)
        layout = _detect(text, suffix)
    except csv.Error:
        return _unreadable("data_malformed")
    except (OSError, UnicodeDecodeError):
        return _unreadable("data_unreadable")
    if isinstance(layout, RaggedLayout):
        if header_row is None:
            return _tt(
                "unreadable", code="data_ragged", delimiter=layout.delimiter,
                header_line=layout.line, preview=_preview(text, layout.line),
            )  # fmt: skip
        layout = TextLayout(layout.delimiter, layout.line, True)
    if layout is None:
        if suffix not in CSV_SUFFIXES + TSV_SUFFIXES:
            return _unreadable("data_not_table")
        layout = TextLayout("\t" if suffix in TSV_SUFFIXES else ",", 0, True)
    delim = layout.delimiter
    lines = re.split(r"\r\n|\r|\n", text)
    if header_row is not None and not 1 <= header_row <= max(len(lines), newlines + 1):
        return _tt("unreadable", code="data_header_row_invalid", preview=_preview(text, 1))
    old_reader = layout.header_line == 0 and header_row is None
    line = 1 if old_reader else (header_row if header_row is not None else layout.header_line)
    units = bool(not old_reader and layout.units and line == layout.header_line)
    no_header = bool(not old_reader and layout.no_header and line == layout.header_line)
    script_header = None if old_reader else line
    guessed = not old_reader and not layout.sure and header_row is None
    summ = None
    ncols = None
    try:
        with io.TextIOWrapper(p.open("rb"), encoding=codec, newline="") as fh:
            if old_reader:
                body = _old_reader_stream(fh, delim)
                first = next(body, None)
                if first is not None:
                    ncols = len(first[1])
                    summ = _scan_summary(
                        first[1], body, path_name=p.name, sha256=sha, size=size, parse=parse_cell,
                        delimiter=delim, header_row=None, header_line=1, encoding=encoding,
                        units_row=False, path=str(p), pos=fh.buffer.tell,
                    )  # fmt: skip
            else:
                col_tags = _large_tags(p, codec, delim, script_header, units, no_header, size)
                head_cells, body = iter_table(
                    fh, delim, script_header, units, no_header, col_tags or None
                )
                if head_cells:
                    ncols = len(head_cells)
                    summ = _scan_summary(
                        head_cells, body, path_name=p.name, sha256=sha, size=size, parse=parse_cell,
                        delimiter=delim, header_row=script_header, header_line=line,
                        encoding=encoding, units_row=units, no_header=no_header, path=str(p),
                        pos=fh.buffer.tell, col_tags=col_tags,
                    )  # fmt: skip
                    if units:
                        summ = replace(
                            summ, col_units=unit_row_map(summ.columns, layout.unit_cells)
                        )
    except csv.Error:
        return _unreadable("data_malformed")
    except (OSError, UnicodeDecodeError):
        return _unreadable("data_unreadable")
    except DataSourceError as exc:
        if guessed and exc.code == "data_header_invalid":
            return _tt(
                "unsure", delimiter=delim, header_line=line, columns=ncols,
                preview=_preview(text, line), lead=_lead(lines, line),
            )  # fmt: skip
        if header_row is not None:
            return _tt(
                "unreadable", code=exc.code, delimiter=delim, header_line=line,
                preview=_preview(text, line),
            )  # fmt: skip
        return _unreadable(exc.code)
    if summ is None:
        if header_row is not None:
            return _tt(
                "unreadable", code="data_header_row_invalid", delimiter=delim,
                header_line=line, preview=_preview(text, line),
            )  # fmt: skip
        return _unreadable("data_empty")
    return _tt(
        "unsure" if guessed else "ok",
        delimiter=delim,
        header_line=line,
        columns=len(summ.columns),
        rows=summ.row_count,
        preview=_preview(text, line) if guessed else (),
        summary=summ,
        lead=() if old_reader else _lead(lines, line),
    )


def read_text_table(
    path: str | Path,
    *,
    header_row: int | None = None,
    keep_rows: bool = True,
    use_cache: bool = False,
) -> TextTable:
    """读一个文本表格（`.csv` / `.tsv` / `.tab` / `.txt` / `.dat` / `.asc` / `.xvg`）：不超过 `SMALL_BYTES` / `SMALL_ROWS` 的**小表**走原来的整份读法
    （`_read_small_text_table`，摘要带行数据）；更大的**大表**走流式读（`_read_large_text_table`，摘要 `rows == []`、`large` 有整表统计），
    上限 `MAX_BYTES` / `MAX_ROWS`，超出 `data_too_large` / `data_too_long`。**不抛异常**。`use_cache`（只对大表有意义）：同一个文件（路径、字节数、
    mtime、inode）同一个表头行的扫描结果复用，省掉文件夹概览 / 出备选反复整份扫一遍；提交前核对 sha256 的读取**不许**用缓存。"""
    p = Path(path)
    try:
        st = p.stat()
    except OSError:
        return _unreadable("data_unreadable")
    if st.st_size > MAX_BYTES:
        return _unreadable("data_too_large")
    if st.st_size <= SMALL_BYTES:
        out = _read_small_text_table(p, header_row=header_row, keep_rows=keep_rows)
        if out.summary is None and (
            out.status == "unsure" or out.code in ("data_header_invalid", "data_ragged")
        ):
            out = _as_sheet(p, header_row=header_row, keep_rows=keep_rows) or out
        if not (out.status == "unreadable" and out.code == "data_too_long"):
            return out
    key = (str(p), st.st_size, st.st_mtime_ns, st.st_ino, header_row)
    if use_cache:
        with _LARGE_LOCK:
            hit = _LARGE_CACHE.get(key)
            if hit is not None:
                _LARGE_CACHE[key] = _LARGE_CACHE.pop(key)  # 最近用过的排到最后
                return hit
    out = _read_large_text_table(p, header_row=header_row, size=st.st_size)
    if use_cache:
        with _LARGE_LOCK:
            _LARGE_CACHE[key] = out
            while len(_LARGE_CACHE) > _LARGE_CACHE_MAX:
                _LARGE_CACHE.pop(next(iter(_LARGE_CACHE)))
    return out


# --------------------------------------------------------------------------- 按内容认数据文件（ADR 0178 修订 2026-11-30）
# 「这份文件按哪种读法读」只有一个出处：`table_kind`。后缀在名单里：与以前逐字相同（不嗅探、不读文件）；后缀不在名单里（含没有后缀）：
# 读文件开头一小段按内容判——只认「工作簿」与「通用文本表」两种，其余一律不是数据文件（不列、不报错）。
#: 后缀 → 读法。`legacy` = `.xls` / `.xlsb`（明确拒绝，`data_excel_unsupported`）
_SUFFIX_KIND: dict[str, str] = {
    **dict.fromkeys(CSV_SUFFIXES, "csv"),
    **dict.fromkeys(TSV_SUFFIXES, "tsv"),
    **dict.fromkeys(TEXT_SUFFIXES, "text"),
    **dict.fromkeys(XVG_SUFFIXES, "xvg"),
    **dict.fromkeys(JSONL_SUFFIXES, "jsonl"),
    **dict.fromkeys(XLSX_SUFFIXES, "xlsx"),
    **dict.fromkeys(LEGACY_EXCEL_SUFFIXES, "legacy"),
}
#: 明显不是数据的后缀：**不读内容**（闭集；省嗅探名额，也省得把它们的内容误当成表）。分五类，各给理由：
#: 源码 / 脚本（内容是代码，行宽碰巧整齐也不是数据）、文档 / 标记 / 配置（散文、键值、标记语言）、图片 / 音视频 / 字体（二进制）、
#: 压缩包 / 可执行 / 库 / 编译产物 / 磁盘镜像（二进制；压缩包里的工作簿不按名字外的东西认）、二进制数据容器（本链路不读）与
#: Tavotto 自己 / 编辑器 / 系统产生的东西（图、临时文件）。**不含** `.log` / `.out` / `.res` / `.dat` 之类——那些恰是要靠内容认的。
NEVER_DATA_SUFFIXES = (
    # 源码 / 脚本
    ".py", ".pyi", ".pyw", ".ipynb", ".js", ".mjs", ".cjs", ".ts", ".tsx", ".jsx", ".c", ".h",
    ".cc", ".cpp", ".cxx", ".hpp", ".hh", ".cs", ".java", ".kt", ".scala", ".go", ".rs", ".rb",
    ".php", ".pl", ".pm", ".lua", ".swift", ".r", ".jl", ".m", ".f", ".f90", ".for", ".sh",
    ".bash", ".zsh", ".fish", ".bat", ".cmd", ".ps1", ".sql", ".cu", ".vue", ".svelte",
    # 文档 / 标记 / 配置
    ".md", ".markdown", ".rst", ".tex", ".bib", ".html", ".htm", ".xhtml", ".xml", ".json",
    ".yaml", ".yml", ".toml", ".ini", ".cfg", ".conf", ".css", ".scss", ".less", ".lock",
    ".rtf", ".doc", ".docx", ".dotx", ".odt", ".ods", ".odp", ".ppt", ".pptx", ".pdf", ".epub",
    # 图片 / 音视频 / 字体
    ".png", ".jpg", ".jpeg", ".gif", ".bmp", ".tif", ".tiff", ".webp", ".ico", ".icns", ".svg",
    ".eps", ".ps", ".ai", ".emf", ".wmf", ".psd", ".heic", ".raw", ".mp3", ".wav", ".flac",
    ".ogg", ".aac", ".m4a", ".mp4", ".mov", ".avi", ".mkv", ".webm", ".ttf", ".otf", ".woff",
    ".woff2", ".ttc",
    # 压缩包 / 可执行 / 库 / 编译产物 / 磁盘镜像
    ".zip", ".gz", ".tgz", ".bz2", ".xz", ".zst", ".7z", ".rar", ".tar", ".exe", ".dll", ".so",
    ".dylib", ".bin", ".o", ".a", ".obj", ".lib", ".pyc", ".pyo", ".pyd", ".whl", ".jar",
    ".class", ".app", ".msi", ".dmg", ".iso", ".img", ".apk", ".deb", ".rpm",
    # 二进制数据容器
    ".db", ".sqlite", ".sqlite3", ".parquet", ".feather", ".npy", ".npz", ".h5", ".hdf5",
    ".mat", ".pkl", ".pickle", ".sav", ".rds", ".rdata", ".fits",
    # 编辑器 / 系统产生的
    ".tmp", ".temp", ".swp", ".swo", ".lnk", ".url",
)  # fmt: skip
#: 嗅探的上限：每个文件只读开头 `SNIFF_HEAD_BYTES`；一次发现最多嗅探 `SNIFF_MAX_FILES` 个未知后缀文件（超过的不看，发现结果标 `truncated`）；
#: 超过 `MAX_BYTES` 的文件（读表本来就拒）与空文件不看
SNIFF_HEAD_BYTES = 64 * 1024
SNIFF_MAX_FILES = 200
#: 文本判据（以结构一致性为主，细则见 `_sniff_text`）：只有空白分隔的才要求数值格占比 `SNIFF_MIN_NUMERIC_SHARE`；数据块要占非注释行的
#: `SNIFF_MIN_BLOCK_SHARE` 以上（前面最多是说明行）
SNIFF_MIN_RECORDS = 5
SNIFF_MIN_RECORDS_EXPLICIT = (
    4  # 逗号 / 制表符 / 分号分隔：表头 + 至少 3 行数据（`percent_strings` 这类小表有 6 行）
)
SNIFF_MIN_BLOCK_SHARE = 0.5
SNIFF_MIN_NUMERIC_SHARE = 0.5
#: 文件头的魔数：认得就是二进制 / 别的格式（不用再解码）。**只收带不可打印字节的、或不可能是表头的**：纯可打印的短前缀
#: （BMP 的 `BM`、可执行文件的 `MZ`、`ID3`、`RIFF`、`GIF8`、`OggS`、`fLaC`、`BZh`、`PAR1`、`Rar!`）会撞上真实的列名
#: （`BMI,age`、质谱的 `MZ,intensity`、`ID3,score`），不放在这里——那些格式的真文件开头几十字节里必有 NUL / 控制字符，由随后的
#: NUL 与控制字符判据（`_ctrl_heavy`）拒掉
_BINARY_MAGIC = (
    b"\x89PNG", b"\xff\xd8\xff", b"%PDF", b"\x1f\x8b", b"II*\x00", b"MM\x00*",
    b"\x7fELF", b"\xcf\xfa\xed\xfe", b"\xce\xfa\xed\xfe", b"\xca\xfe\xba\xbe",
    b"SQLite format 3\x00", b"\xd0\xcf\x11\xe0", b"7z\xbc\xaf", b"\xfd7zXZ",
    b"\x89HDF", b"\x93NUMPY",
)  # fmt: skip
#: 按内容认出来的文件（后缀不在名单里）整份读下来是这些码 = 其实不是数据文件：发现 / 概览不列它（不当成「读不了的数据」）
NOT_DATA_CODES = ("data_not_table", "data_binary", "data_empty")
_SNIFF_CACHE: dict = {}
_SNIFF_CACHE_MAX = 4096
_SNIFF_LOCK = threading.Lock()


#: 内容认出来的文件按它的种类对应的后缀规则读（与同内容的该后缀文件逐项相同）
_KIND_SUFFIX = {"csv": ".csv", "tsv": ".tsv", "text": ".txt"}


def _effective_suffix(p: Path) -> str:
    """读文本表时用的「后缀」：后缀本身（小写）；不在名单里的文件取 `table_kind` 种类对应的后缀（`csv` → `.csv` 等），这样内容相同就读出相同的表。"""
    suffix = p.suffix.lower()
    if suffix in _SUFFIX_KIND:
        return suffix
    return _KIND_SUFFIX.get(table_kind(p) or "", suffix)


def may_be_data_name(name: str) -> bool:
    """纯字符串、不碰文件系统：这个文件名**可能**是数据文件（后缀在名单里，或不在闭集里）。给「脚本来源注释里的数据路径」这类只有名字的场合；
    是不是真的数据文件仍由发现遍历（`walk_data_files`）+ `table_kind` 说了算。"""
    base = name.rsplit("/", 1)[-1].lower()
    if not base or base.startswith((".", "~$")):
        return False
    return base.endswith(TABLE_SUFFIXES) or not base.endswith(NEVER_DATA_SUFFIXES)


def table_kind(path: str | Path) -> str | None:
    """这份文件按哪种读法读：`csv` / `tsv` / `text` / `xvg` / `jsonl` / `xlsx` / `legacy`（`.xls` / `.xlsb`，拒绝读），不是数据文件 = `None`。

    **后缀在名单里**（`TABLE_SUFFIXES` + 旧 Excel）：只看后缀，不碰文件系统，与以前逐字相同。**不在名单里**（含没有后缀）：后缀不在
    `NEVER_DATA_SUFFIXES` 才读文件开头一小段按内容判（`sniff_kind`），只会得到 `xlsx` / `csv` / `tsv` / `text` / `None`。父进程读表、生成脚本挑读表那一句、
    概览、发现，全部经这一个函数。**不抛异常**、只读。"""
    p = Path(path)
    kind = _SUFFIX_KIND.get(p.suffix.lower())
    if kind is not None:
        return kind
    if p.name.lower().endswith(NEVER_DATA_SUFFIXES):
        return None
    return sniff_kind(p)


def _ctrl_heavy(text: str) -> bool:
    """控制字符占 2% 以上（`\\t` `\\r` `\\n` `\\f` 不算）：不是文本。`_read_small_text_table` 与嗅探共用这一条。"""
    return sum(1 for ch in text if ch < " " and ch not in "\t\r\n\f") > max(8, len(text) // 50)


def sniff_kind(path: Path) -> str | None:
    """按内容判后缀不在名单里的文件：`xlsx`（zip 且 `xlsxread.XlsxBook` 打得开、至少一张表）/ `text`（通用文本表，判据见 `_sniff_text`）/ `None`。
    只认普通文件（不跟随链接、不读隐藏文件与 Excel 锁文件、FIFO / 设备不碰）；只读开头 `SNIFF_HEAD_BYTES`（xlsx 另由 `XlsxBook` 按它自己的防护
    与上限打开）；任何意外 = `None`。结果按（路径、字节数、mtime、inode）缓存。"""
    if path.name.startswith((".", "~$")):
        return None
    try:
        st = os.lstat(path)
    except OSError:
        return None
    if not stat.S_ISREG(st.st_mode) or not 0 < st.st_size <= MAX_BYTES:
        return None
    key = (str(path), st.st_size, st.st_mtime_ns, st.st_ino)
    with _SNIFF_LOCK:
        if key in _SNIFF_CACHE:
            return _SNIFF_CACHE[key]
    try:
        out = _sniff_uncached(path, st.st_size)
    except Exception:  # noqa: BLE001 - 一份文件的任何意外只是「不是数据文件」，不拖垮发现
        out = None
    with _SNIFF_LOCK:
        if len(_SNIFF_CACHE) >= _SNIFF_CACHE_MAX:
            _SNIFF_CACHE.clear()
        _SNIFF_CACHE[key] = out
    return out


def sniff_content_kind(path: str | Path) -> str | None:
    """**只按内容**判一份文件是不是数据文件（`xlsx` / `csv` / `tsv` / `text` / None），不看名字与后缀、不缓存。
    与 `sniff_kind` 同一套判据（`_sniff_uncached`），区别只在不拒隐藏名 / 不读缓存——拖入数据文件的导入（`engine/dataimport`）要对着
    隐藏的临时文件验证。不抛异常、只读。"""
    p = Path(path)
    try:
        st = os.lstat(p)
        if not stat.S_ISREG(st.st_mode) or not 0 < st.st_size <= MAX_BYTES:
            return None
        return _sniff_uncached(p, st.st_size)
    except Exception:  # noqa: BLE001 - 任何意外只是「不是数据文件」
        return None


def _sniff_uncached(path: Path, size: int) -> str | None:
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    try:
        fd = os.open(path, flags)
    except OSError:
        return None
    with os.fdopen(fd, "rb") as fh:
        head = fh.read(SNIFF_HEAD_BYTES)
    if head.startswith(b"PK\x03\x04"):
        try:  # 文件大小也由 XlsxBook 按本机内存的预算卡，不在这里另判一次
            with xlsxread.XlsxBook(
                path
            ) as book:  # 成员数 / 解压大小 / 实体 / 路径穿越等防护一条不少，不绕过
                return "xlsx" if book.sheets else None
        except xlsxread.XlsxError:
            return None
    if head.startswith(_BINARY_MAGIC):
        return None
    return _sniff_text(head, truncated=size > len(head))


_PERCENT = re.compile(r"[-+]?\d+(?:\.\d+)?\s*%")
#: 空白分隔时「整列都是它」的记号：`key = 1`、`| 1 | 2 |`、`a : 1`——配置 / 标记的形状，不是测量
_PUNCT_ONLY = re.compile(r"[^\w\s]+")


def _sniff_num(cell: str) -> bool:
    """嗅探用的「像数」：`_numlike` 加上单个百分数（`52.3%`；整列带 % 读表时才按数，嗅探只要认得它是数）。"""
    return _numlike(cell) or bool(_PERCENT.fullmatch(cell.strip()))


def _sniff_text(head: bytes, *, truncated: bool) -> str | None:
    """开头一段是不是文本表，是则给读法 `csv` / `tsv` / `text`（后缀不在名单里的文件，之后就按这个种类对应的后缀规则读，与同内容的 `.csv` / `.tsv` / `.txt`
    逐项相同：见 `_effective_suffix`），不是则 `None`。同一套嗅探（`decode_text` / `_detect`），判据以**结构一致性**为主：

    * 有明确分隔符（逗号 / 分号 → `csv`，制表符 → `tsv`）：数据块里各记录列数一致、≥ 2 列、≥ `SNIFF_MIN_RECORDS_EXPLICIT` 条记录（表头 + 至少 3 行数据），
      且**至少一列是数值列**（`_numeric_columns`：该列多数格是数，百分数算数）。文字分类列多、数值列少是常态，不因此拒收；同值整列（单位 / 批次）也常见，不拒收。
    * 只有空白分隔（`text`，散文风险高所以更严）：≥ `SNIFF_MIN_RECORDS` 条记录、块里数值格占 `SNIFF_MIN_NUMERIC_SHARE` 以上、没有整列是同一个纯标点记号的列
      （`=` / `|` / `:`）、不是 `key: value` 清单。
    * 都要：数据块占非注释行的 `SNIFF_MIN_BLOCK_SHARE` 以上（前面可以有说明行）、不超过 `MAX_COLUMNS` 列；`RaggedLayout`（列数对不上）不收；
      散文 / 源码 / 标记 / 没有数值列的日志与清单 / 空文件都不是。"""
    utf16 = head.startswith((b"\xff\xfe", b"\xfe\xff"))
    if truncated:
        head = (
            head[: len(head) // 2 * 2] if utf16 else head[: head.rfind(b"\n") + 1]
        )  # 只留整行（也避开半个多字节字符）
    if not head or (b"\x00" in head and not utf16):
        return None
    decoded = decode_text(head)
    if decoded is None:
        return None
    text = decoded[0]
    if truncated:
        text = text[: text.rfind("\n") + 1]
    if "\x00" in text or _ctrl_heavy(text) or not text.strip():
        return None
    if text.lstrip().startswith(("<", "{", "#!", "%PDF")):
        return None  # 标记语言 / JSON / 脚本 / PDF；`#` 开头的注释头是仪器导出的常态，不拦
    try:
        # 按种类逐个试：`.csv` 规则找到逗号 / 分号分隔 → csv；`.tsv` 规则找到制表符 → tsv；否则 `.txt` 的通用嗅探（只收空白分隔）。
        # 读它之后用的就是同一套后缀规则（`_effective_suffix`），所以这里判的和之后读的是同一个布局
        layout = kind = None
        for suffix, delims in ((".csv", (",", ";")), (".tsv", ("\t",)), (".txt", ("ws",))):
            got = _detect(text, suffix)
            if isinstance(got, TextLayout) and got.delimiter in delims:
                layout, kind = got, {",": "csv", ";": "csv", "\t": "tsv"}.get(got.delimiter, "text")
                break
        if layout is None or kind is None:
            return None
        explicit = layout.delimiter != "ws"
        recs = delimited_records(text, layout.delimiter)
        plain = [r for r in recs if not _is_hash(r[1])]
        blk = _block(recs)
    except csv.Error:
        return None
    if blk is None:
        return None
    width, block, _count = blk
    body = [r for r in block if not _is_hash(r[1])]
    need = SNIFF_MIN_RECORDS_EXPLICIT if explicit else SNIFF_MIN_RECORDS
    if width > MAX_COLUMNS or len(body) < need:
        return None
    if len(body) < SNIFF_MIN_BLOCK_SHARE * len(plain):
        return None
    data = body[1:]  # 第一条可能是表头：数值判据只看它之后的行
    if explicit:
        tail = data[-50:]
        has_numeric = any(
            (vals := [r[1][j].strip() for r in tail if r[1][j].strip()])
            and sum(_sniff_num(v) for v in vals) >= 0.5 * len(vals)
            for j in range(width)
        )
        return kind if has_numeric else None
    cells = [c.strip() for _, r in data for c in r if c.strip()]
    if not cells or sum(_sniff_num(c) for c in cells) < SNIFF_MIN_NUMERIC_SHARE * len(cells):
        return None
    for j in range(width):
        col = {r[1][j].strip() for r in data}
        if len(col) == 1 and _PUNCT_ONLY.fullmatch(next(iter(col)) or "x") is not None:
            return None
    firsts = [r[1][0].strip() for r in data]
    if width <= 3 and sum(f.endswith((":", "=")) for f in firsts) >= 0.9 * len(firsts):
        return None  # `name: 5` 一类的键值清单
    return kind


def walk_data_files(
    root: str | Path,
    *,
    legacy: bool = True,
    scan_max: int | None = None,
    want: str | None = None,
) -> tuple[list[tuple[str, int]], bool]:
    """数据文件清单 `([(root 相对 POSIX 路径, 字节数)], truncated)`，**不排序**：后缀在名单里的（`TABLE_SUFFIXES`，`legacy` 时再加旧 Excel；**与以前
    `discover.walk_files` 逐字相同**）加上「后缀不在名单也不在 `NEVER_DATA_SUFFIXES`、但内容是表 / 工作簿」的（`sniff_kind`）。遍历规则就是
    `discover.walk_files` 那一份（隐藏 / `PRUNE_DIRS` 剪枝、不跟随链接、非普通文件不列）。

    成本上限：未知后缀的候选按相对路径排序后**只嗅探前 `SNIFF_MAX_FILES` 个**（顺序确定，两次发现看到同一批），其余不看并把 `truncated` 置真
    （如实说「没看完」）；每个文件只读开头 `SNIFF_HEAD_BYTES`。`want`（相对路径）给了 = **指名查找**：只嗅探这一个候选、不受个数上限限制
    （路径只认遍历实际列出的项，不拿字符串拼路径；不同根目录下的查找因此不会因名额不同而互相矛盾）。"""
    from . import discover

    base = Path(root)
    scan_max = PROFILE_SCAN_MAX if scan_max is None else scan_max
    suffixes = TABLE_SUFFIXES + (LEGACY_EXCEL_SUFFIXES if legacy else ())
    others: list[tuple[str, int]] = []
    found, truncated = discover.walk_files(
        base, suffixes, scan_max=scan_max, others=others, skip_suffixes=NEVER_DATA_SUFFIXES
    )
    cands = sorted(o for o in others if 0 < o[1] <= MAX_BYTES)
    if want is not None:
        cands = [o for o in cands if o[0] == want]
    elif len(cands) > SNIFF_MAX_FILES:
        cands, truncated = cands[:SNIFF_MAX_FILES], True
    for rel, size in cands:
        if sniff_kind(base / rel) is not None:
            found.append((rel, size))
    return found, truncated


def _read_delimited(p: Path, delimiter: str) -> tuple[list[list[str]], str, int]:
    """`(表, 原始字节的 sha256, 字节数)`：UTF-8 / UTF-8 BOM；上限与错误码是 CSV / TSV 共用的一份。"""
    try:
        size = p.stat().st_size
        if size > SMALL_BYTES:
            raise DataSourceError("data_too_large", str(size))
        raw = p.read_bytes()
    except OSError as exc:
        raise DataSourceError("data_unreadable", type(exc).__name__) from None
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        raise DataSourceError("data_decode_error") from None
    try:
        table = list(csv.reader(io.StringIO(text, newline=""), delimiter=delimiter))
    except csv.Error as exc:
        raise DataSourceError("data_malformed", str(exc)[:200]) from None
    return table, hashlib.sha256(raw).hexdigest(), size


def inspect_data_source(
    path: str | Path,
    sheet: str | int | None = None,
    *,
    v2: bool = False,
    header_row: int | None = None,
    allow_large: bool = False,
    region: str | None = None,
) -> DataSummary:
    """读一份表的受控摘要。后缀 `.tsv` / `.tab` 按制表符分隔、`.xlsx` 读 `sheet`（表名 / 序号 0 起 / `None` = 第一张可见表）、
    `.xls` / `.xlsb` 拒绝（`data_excel_unsupported`）；**其余一律按 CSV 读**（v1 行为不变：后缀的白名单由调用方
    管，如 `ai_data_task` 的 `data_not_csv`）。UTF-8 / UTF-8 BOM。调用方负责路径在项目内（`contained_path`）。

    `allow_large`：认大表（`read_text_table` 的流式读，摘要不带行数据，见 `DataSummary.large`）的调用方才传；不传时大表抛 `data_too_large`。
    `v2=True`（数据出图 v2 的读法，v1 不传）：文本格式走 `read_text_table`（嗅探分隔符、跳过说明行、找表头行，`.txt` / `.dat` / `.asc` 也认；
    `header_row` 是调用方指定的表头物理行号；编码认 UTF-8 / UTF-8 BOM / 有 BOM 的 UTF-16 / GB18030，见 `decode_text`），单元格规则认千分位（`1,000`）；读不了抛 `DataSourceError`（稳定码）。XLSX 的读法：`header_row`（工作表行号）给了就跳过它之前的行，没给时第一条非空行读不成表头才找标题行后面的列名行（`_summarize_book`）；
    同样认千分位的文字格。

    `region`（ADR 0249 第 3 期，只认 v2；XLSX 与逗号 / 制表符 / 分号分隔的小文本表）：调用方点名的一块（`"B7:F40"`）——只读这一块，`header_row` 给了必须落在块里，没给 = 块里第一条非空行是列名行；
    写法不对 / 这种文件没有块 / 块是空的 `data_header_invalid`，表头行在块外 `data_header_row_invalid`。不给 = 与此前逐字相同。"""
    p = Path(path)
    if region is not None and (not v2 or region_bounds(region) is None):
        raise DataSourceError("data_header_invalid")
    suffix = p.suffix.lower()
    if suffix in LEGACY_EXCEL_SUFFIXES:
        raise DataSourceError("data_excel_unsupported", suffix)
    # 读法的唯一出处是 `table_kind`：后缀在名单里时与以前逐字相同；后缀不在名单里（v2 才认）按内容，工作簿走 xlsx、其余文本表走 `.txt` 那条路
    if suffix in XLSX_SUFFIXES or (v2 and suffix not in _SUFFIX_KIND and table_kind(p) == "xlsx"):
        try:
            with xlsxread.XlsxBook(p) as book:
                out = _summarize_book(
                    book,
                    sheet,
                    parse=parse_cell if v2 else None,
                    header_row=header_row if v2 else None,
                    region=region,
                )
                return replace(out, titles=_titles(book, sheet, out)) if v2 else out
        except xlsxread.XlsxError as exc:
            raise _from_xlsx_error(exc) from None
    if region is not None:
        return _read_text_region(p, region, header_row)
    if v2:
        info = read_text_table(p, header_row=header_row)
        if info.summary is None:
            raise DataSourceError(info.code or "data_header_invalid")
        if info.summary.large is not None and not allow_large:
            # 大表的摘要没有行数据：不认大表的调用方（合画、v1 之外的老入口）一律拒，绝不拿一张空行的表当成读过了
            raise DataSourceError("data_too_large")
        return replace(info.summary, titles=tuple(text for _n, text in info.lead))
    table, sha, size = _read_delimited(p, "\t" if suffix in TSV_SUFFIXES else ",")
    return _summarize(
        table,
        path_name=p.name,
        sha256=sha,
        size=size,
        row_numbers=list(range(1, len(table) + 1)),
    )


class TextBook:
    """把逗号 / 制表符 / 分号分隔的一份小文本表当成只有一张工作表的工作簿（ADR 0247 修订 2026-12-24）：几层表头、分隔列、并排 / 上下几块的
    判读（`_summarize_book`、`xlsx_blocks`）只写一份，文本表照用。文本里没有合并单元格的信息，`merges` 恒为空。只在父进程；只读。"""

    kind = None
    merges = ()
    max_columns = MAX_COLUMNS

    def __init__(self, name: str, raw: bytes, text: str, encoding: str, delimiter: str):
        self.name = name
        self.raw_sha256 = hashlib.sha256(raw).hexdigest()
        self.size = len(raw)
        self.text = text
        self.encoding = encoding
        self.delimiter = delimiter
        numbers, self._cells = text_grid(text, delimiter)
        rows = csv.reader(io.StringIO(text, newline=""), delimiter=delimiter)
        order = [k for k, r in enumerate(rows, 1) if any(c.strip() for c in r)]
        self.row_numbers = LineNumbers(numbers, order)
        self._widths = {n: len(r) for n, r in delimited_records(text, delimiter)}

    def __enter__(self):
        return self

    def __exit__(self, *_exc):
        return None

    def resolve(self, sheet=None):
        if sheet not in (None, 0):
            raise DataSourceError("data_sheet_not_found")
        return SimpleNamespace(index=0, name=None)

    def read(self, sheet=None, *, percent_cell=None):
        return [list(r) for r in self._cells]

    def ragged(self, region: str | None = None) -> bool:
        """范围里有字的行，格子个数够不够这几列：不够 = 少了一格，补在右边可能整行错位，不读。不给范围 = 整份。"""
        width = max(self._widths.values(), default=0)
        c0, r0, c1, r1 = (
            region_bounds(region) if region else (0, 0, width - 1, max(self._widths, default=0))
        )
        return any(
            r0 <= n <= r1 and self._widths[n] <= c1 and any(c.strip() for c in r[c0 : c1 + 1])
            for n, r in zip(self.row_numbers, self._cells)
        )


def text_book(path: str | Path) -> TextBook | None:
    """这份文本表的 `TextBook`；不是逗号 / 制表符 / 分号分隔的小表（大表、按空白切的、`.xvg` / `.jsonl`、解不开、二进制）= None。不抛异常。"""
    p = Path(path)
    suffix = _effective_suffix(p)
    if suffix in XVG_SUFFIXES + JSONL_SUFFIXES or table_kind(p) not in ("csv", "tsv", "text"):
        return None
    try:
        if p.stat().st_size > SMALL_BYTES:
            return None
        raw = p.read_bytes()
        decoded = decode_text(raw)
        if decoded is None or "\x00" in decoded[0] or _ctrl_heavy(decoded[0]):
            return None
        text, encoding = decoded
        if text.count("\n") + text.count("\r") > 2 * SMALL_ROWS + 1000:
            return None
        layout = _detect(text, suffix)
        delimiter = layout.delimiter if layout is not None else None
        if delimiter is None:
            if suffix not in CSV_SUFFIXES + TSV_SUFFIXES:
                return None
            delimiter = "\t" if suffix in TSV_SUFFIXES else ","
        if delimiter == "ws":
            return None
        return TextBook(p.name, raw, text, encoding, delimiter)
    except (OSError, csv.Error):
        return None


def _summarize_text_book(book: TextBook, **kw) -> DataSummary:
    return replace(
        _summarize_book(book, None, parse=parse_cell, **kw),
        delimiter=book.delimiter,
        encoding=book.encoding,
    )


def _read_text_region(p: Path, region: str, header_row: int | None) -> DataSummary:
    book = text_book(p)
    if book is None:
        raise DataSourceError("data_header_invalid")
    if book.ragged(region):
        raise DataSourceError("data_ragged")
    return _summarize_text_book(book, header_row=header_row, region=region)


def _as_sheet(p: Path, *, header_row: int | None, keep_rows: bool) -> TextTable | None:
    """原来的读法读不成的文本表，按工作表那一套再判一次：几层表头、整列为空的分隔列、旁边是说明的一块。读不成、列数对不齐 = None（照旧报原来的）。

    出图与提交拿 `header_line` 重读同一份文件，所以先核对：从那一行起重读必须得到同一张表；原来的读法从那一行起读得成的（会把下一层列名当数据）不收。"""
    book = text_book(p)
    if book is None or book.ragged():
        return None
    try:
        s = _summarize_text_book(book, header_row=header_row, keep_rows=keep_rows)
        if s.region is None and not (s.header_layers and (s.header_layers[0] > 1 or s.fill_down)):
            return None  # 只有一层列名、整张读：原来的读法管（列名重复、中间空着一列照旧不收）
        if header_row is None:
            if _read_small_text_table(p, header_row=s.header_line, keep_rows=False).summary:
                return None
            again = _summarize_text_book(book, header_row=s.header_line, keep_rows=False)
            same = ("columns", "header_layers", "region", "header_line")
            if any(getattr(again, k) != getattr(s, k) for k in same):
                return None
    except DataSourceError:
        return None
    return TextTable(
        "ok",
        delimiter=book.delimiter,
        header_line=s.header_line,
        columns=len(s.columns),
        rows=s.row_count if s.row_count is not None else len(s.rows),
        summary=s,
        lead=_lead(re.split(r"\r\n|\r|\n", book.text), s.header_line or 1),
        encoding=book.encoding,
    )


def _survey_columns(header, rows):
    """只从超过列上限、按常规读不进来的问卷提取一项明确的分类统计。不要截断，也不要把数值题项自动当量表分值。"""
    clean = [re.sub(r"[ _-]", "", h).casefold() for h in header]
    # 认不出是哪一种权重列就不读：宁可读不出来，也不把加权问卷按条数算。
    if not all(clean) or any(
        re.search(r"weight|wgt|^wt|wt\d*$|权重|加权|^[pfi]w$", h) for h in clean
    ):
        return ()
    severity = [h for h, key in zip(header, clean) if key.endswith(("severity", "严重程度"))]
    group = [
        h
        for h, key in zip(header, clean)
        if key in {"participanttype", "respondenttype", "受访者类型"}
    ]
    if severity and not group and 2 <= len(severity) <= 8:
        return ("codes", *severity)
    if severity or len(group) != 1:
        return ()
    # 二选一的**文字**结局。年龄段、收入档等编码列不算。好几个题目均符合时不代用户挑。
    outcomes = [
        h
        for j, (h, key) in enumerate(zip(header, clean))
        if key.endswith(("cat", "category", "类别"))
        and h != group[0]
        and len({r[j].strip() for r in rows}) == 2
        and all(parse_cell(r[j])[0] == "text" for r in rows)
    ]
    return ("cross", group[0], outcomes[0]) if len(outcomes) == 1 else ()


class SurveyPart(str):
    """表头只放固定角色。原回答是单元格内容，不能借列名外发，只在运行时读原表生成图例。"""

    option: str


#: 问卷里认的回答对 `(肯定, 否定, 列名里写的肯定, 否定)`。读表（`frequency_table`）与外发遮盖（`mask_options`）同用这一份
ANSWER_PAIRS = (
    ("yes", "no", "Yes", "No"),
    ("是", "否", "是", "否"),
    ("support", "do not support", "Support", "Do not support"),
    ("agree", "disagree", "Agree", "Disagree"),
    ("支持", "不支持", "支持", "不支持"),
)
_AFFIRMED, _DENIED = (
    re.compile(
        r" · (?:%s) \(%%\)"
        % "|".join(
            re.escape(w) for w in sorted({p[i] for p in ANSWER_PAIRS}, key=len, reverse=True)
        )
    )
    for i in (2, 3)
)
#: 量表编码列名；`frequency_table` 只收 0 / 1 起、至多 8 档的编码，都是一位数
_SCALE_CODE = re.compile(r"(?<![A-Za-z])Code (\d) \(%\)")


def mask_options(value):
    """发给 AI 之前过一遍：列名里的回答选项换成 `option N`。只看字样、不读表、不靠任何映射表，
    所以没有「映射取不到就照发原文」的路径。`value` 是任意 JSON 形状。"""
    if isinstance(value, str):
        value = _AFFIRMED.sub(" · option 1 (%)", value)
        value = _DENIED.sub(" · option 2 (%)", value)
        return _SCALE_CODE.sub(lambda m: f"option {int(m[1]) + 1} (%)", value)
    if isinstance(value, dict):
        return {mask_options(k): mask_options(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [mask_options(v) for v in value]
    return value


def option_aliases(summary) -> dict[str, str]:
    """这张表里外发时换了名字的列：本机列名 → 占位名（拼出来的中性名，或 `mask_options` 改写的回答选项）。"""
    neutral = summary.neutral_columns
    return {n: m for n in summary.columns if (m := mask_options(neutral.get(n, n))) != n}


#: 这一次调用里读表拼出来的 `(column|cell, 本机原文, 中性名)`。回给 AI 与给用户看的换名只认读的当时记下的这份：
#: 事后再读一遍要是读不成，拿到空映射就会把原文放出去
_NAMED: contextvars.ContextVar[set | None] = contextvars.ContextVar(
    "data_figure_names", default=None
)


@contextlib.contextmanager
def recording_names(into: set):
    token = _NAMED.set(into)
    try:
        yield into
    finally:
        _NAMED.reset(token)


def record_names(columns: dict[str, str], cells: dict[str, str]) -> None:
    if (into := _NAMED.get()) is not None:
        into.update(("column", real, neutral) for real, neutral in columns.items())
        into.update(("cell", real, neutral) for real, neutral in cells.items())


def names_of(summary) -> set:
    """这份摘要记着的拼名，`recording_names` 同一种形状。"""
    return {("column", real, neutral) for real, neutral in summary.neutral_columns.items()} | {
        ("cell", real, neutral) for real, neutral in summary.neutral_cells.items()
    }


def neutral_maps(names) -> tuple[dict[str, str], dict[str, str]]:
    """记下的那份 → `(列名映射, 单元格映射)`，方向是本机原文 → 中性名。"""
    return (
        {real: neutral for kind, real, neutral in names if kind == "column"},
        {real: neutral for kind, real, neutral in names if kind == "cell"},
    )


def shown_names(names) -> dict[str, str]:
    """给用户看时换回去的：中性名 → 本机原文。同一个中性名指过几处不同原文的不换；中性名本身是原文一截的
    （`A (n = 31)` → `A`）不是占位词，也不换（换了会改到句子里别处的同样字样）。"""
    seen: dict[str, set[str]] = {}
    for _kind, real, neutral in names:
        if neutral not in real:
            seen.setdefault(neutral, set()).add(real)
    return {neutral: min(reals) for neutral, reals in seen.items() if len(reals) == 1}


#: 占位编号：`样式 → {本机原文: 编号}`。进程内一个原文一个号、不同原文不同号，几张表、几轮对话之间不撞不变
_ORDINALS: dict[str, dict[str, int]] = {}
_ORDINALS_LOCK = threading.Lock()
#: 本进程的下一个号。起点随机（第一次取号时定）：外部 AI 客户端的对话比进程活得久，它拿重启前的号点列时
#: 对不上（让它重新读表），不会指到别的列。号只是发放次序，与原文无关
_numbers: itertools.count | None = None


def reset_neutral_numbers() -> None:
    """忘掉本进程的编号（测试用，等同重启）。"""
    global _numbers
    with _ORDINALS_LOCK:
        _ORDINALS.clear()
        _numbers = None


def _placeholder(template: str, real: str, taken: str) -> str:
    """``real`` 在这张表里的占位名：沿用它的编号；表里本来就有那几个字时另取一个没用过的。"""
    global _numbers
    with _ORDINALS_LOCK:
        seen = _ORDINALS.setdefault(template, {})
        k = seen.get(real)
        while k is None or template.format(k) in taken:
            if _numbers is None:
                _numbers = itertools.count(secrets.randbelow(10**6) * 1000 + 1)
            k = next(_numbers)
        seen[real] = k
        return template.format(k)


def derived_neutral(mode: str, header, body) -> tuple[dict[str, str], dict[str, str]]:
    """拼出来的列名 / 文字格里带着数据行或注释行原文时的中性名 → `(列名映射, 单元格映射)`。只认本模块自己拼的这几种读法；
    表头行、列名之上的标题行拼出的名字是列名，不在此列。`mode` 是 `measured_sections` 的读法名，或文本表的 `qualified`。"""
    columns: dict[str, str] = {}
    cells: dict[str, str] = {}
    #: 表里已有的字样：中性名不许出现在任何一处里（本来就有「level 1」这一组时从 2 起），换回时才不会认错
    taken = "\n".join([*header, *(str(c) for row in body for c in row)])

    def column_values(j: int, name: str, keep=None) -> None:
        for value in dict.fromkeys(row[j] for row in body):
            if value and value not in cells and (keep is None or keep(value)):
                cells[value] = _placeholder(name + " {}", value, taken)

    if (
        mode == "qualified"
    ):  # `qualified_records`：首列名里带着实测条件值；列里的通道名是文字值，照普通文字列处理
        columns[header[0]] = _placeholder("condition {}", header[0], taken)
    elif mode == "intervals":  # `interval_profiles`：「段标题 · 数据行名」
        for name in header[2:]:
            title = name.partition(" · ")[0].replace("{", "{{").replace("}", "}}")
            columns[name] = _placeholder(title + " · row {}", name, taken)
    elif mode == "kinetic" and header[-1] == "Series":  # 「列名 = 条件值」
        column_values(len(header) - 1, "level")
    elif mode == "reported":  # 「组名 (n = 次数)」：次数是读出来的
        for value in (row[0] for row in body):
            cells[value] = value.rpartition(" (n = ")[0]
    elif mode == "treatment_rows":  # 「列名 = 水平」
        column_values(0, "level", lambda v: " = " in v)
    record_names(columns, cells)
    return columns, cells


def analyte_columns(s: DataSummary | None) -> tuple[str, str, str, str, str | None] | None:
    """一份样本测若干种物质的长表。只认明确的列名和原表，表外的条件不由程序补。"""
    if (
        s is None
        or len(s.columns) not in (4, 5)
        or s.large is not None
        or s.sections
        or s.frequency
        or s.stat_rows
        or s.fill_down
        or s.unread_rows
        or s.neutral_columns
        or s.header_layers
        or s.units_row
        or s.region
        or s.header_row
        or s.no_header
    ):
        return None
    # 只有完整列名指明编号时才是这里的样本键。不看通用的 id_like：它收「样本类型」，不收「样品」。
    subjects = [
        c
        for c in s.columns
        if re.fullmatch(
            r"(?:specimen|sample|patient|subject|participant|individual)(?:[ _.-]*(?:id|number|no\.?|code))?"
            r"|(?:样品|样本|个体|患者|受试者)(?:编号|编码)?",
            c,
            re.I,
        )
    ]
    factors = [c for c in s.groups if conventions.analyte_factor(c)]
    analytes = [c for c in s.groups if conventions.analyte_heading(c)]
    readings = [c for c in s.columns if conventions.analyte_reading(c)]
    if not len(subjects) == len(factors) == len(analytes) == len(readings) == 1:
        return None
    subject, x, panel, y = subjects[0], factors[0], analytes[0], readings[0]
    other = set(s.columns) - {subject, x, panel, y}
    pos = next(iter(other), None)
    if len(other) > 1 or (pos and not conventions.plot_position(pos)):
        return None
    if (
        any(s.per_column[c].kind != "text" for c in (x, panel))
        or s.per_column[y].kind not in ("numeric", "mixed")
        or (pos and s.per_column[pos].kind != "numeric")
    ):
        return None
    return subject, x, panel, y, pos


def outbound_summary(summary: DataSummary) -> DataSummary:
    """发给 AI 的那份摘要：拼出来的列名与文字格换成中性名（本机那份不动）。"""
    columns, cells = summary.neutral_columns, summary.neutral_cells
    if not columns and not cells:
        return summary

    def name(n):
        return columns.get(n, n)

    def cell(c):
        return cells.get(c, c)

    return replace(
        summary,
        columns=[name(n) for n in summary.columns],
        rows=[[cell(c) for c in row] for row in summary.rows],
        per_column={
            name(n): replace(col, name=name(n), text=[cell(c) for c in col.text])
            for n, col in summary.per_column.items()
        },
        groups={name(n): v for n, v in summary.groups.items()},
        id_like=[name(n) for n in summary.id_like],
        col_units={name(n): v for n, v in summary.col_units.items()},
    )


def neutralize(value, columns: dict[str, str], cells: dict[str, str]):
    """任意 JSON 形状里换掉拼出来的字样：整串相等的换；列名另外在句子里也换（单元格短，只认整串）。"""
    if not columns and not cells:
        return value
    if isinstance(value, str):
        if value in cells:
            return cells[value]
        return rename_text(value, columns)
    if isinstance(value, dict):
        return {
            neutralize(k, columns, cells): neutralize(v, columns, cells) for k, v in value.items()
        }
    if isinstance(value, (list, tuple)):
        return [neutralize(v, columns, cells) for v in value]
    return value


def local_names(summaries) -> dict[str, str]:
    """AI 按占位名点列时换回本机列名：占位名 → 原名。同一个占位名在几张表里指不同的列 = 不换（让它重选）。"""
    seen: dict[str, set[str]] = {}
    for summary in summaries:
        cells = [(r, n) for r, n in summary.neutral_cells.items() if n not in r]
        for real, neutral in [*option_aliases(summary).items(), *cells]:
            seen.setdefault(neutral, set()).add(real)
    return {neutral: min(reals) for neutral, reals in seen.items() if len(reals) == 1}


def rename_text(value, mapping: dict[str, str]):
    """把 `mapping` 里的列名在任意 JSON 形状（含句子里）换掉。"""
    if not mapping:
        return value
    if isinstance(value, str):
        for old in sorted(mapping, key=len, reverse=True):
            if old[-1:].isdigit():  # 「row 1」不许吃掉「row 12」的前半截
                value = re.sub(re.escape(old) + r"(?!\d)", lambda _, new=mapping[old]: new, value)
            else:
                value = value.replace(old, mapping[old])
        return value
    if isinstance(value, dict):
        return {rename_text(k, mapping): rename_text(v, mapping) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [rename_text(v, mapping) for v in value]
    return value


def frequency_table(table, spec, verify=False):
    """分类名录 → 记录数；问卷 → 各列 / 各组内的记录百分比。不去重、不补缺、不加权。父进程与脚本共用。"""
    header, rows = table[:2]
    mode, *fields = spec
    if verify:  # 脚本重读：列的认法要和生成时一样（后来加了权重列就不能照旧按条数算）
        again = (
            _register_column(header, rows) if mode == "counts" else _survey_columns(header, rows)
        )
        if again != (fields[0] if mode == "counts" else tuple(spec)):
            raise ValueError("fields changed")
    if any(header.count(c) != 1 for c in fields) or len(set(fields)) != len(fields):
        raise ValueError("ambiguous fields")
    cols = [[r[j].strip() for r in rows] for j in map(header.index, fields)]
    if not rows or any(not x or len(x) > 48 for col in cols for x in col):
        raise ValueError("incomplete responses")

    def percentages(name, values, levels):
        n = len(values)
        return [f"{name}\n({n} records)", *(str(100 * values.count(v) / n) for v in levels)]

    if mode == "counts":
        (values,) = cols
        names = list(dict.fromkeys(values))
        if (
            not 3 <= len(names) <= 30
            or len(names) * 2 > len(values)
            or any(
                parse_cell(name)[0] != "text"
                or summary_label(name)
                or name.casefold() in {"na", "n/a", "missing", "未填", "缺失"}
                for name in names
            )
        ):
            raise ValueError("not a repeated class")
        label = "记录数" if re.search(r"[一-龥]", fields[0]) else "Records"
        return [fields[0], label], [[name, str(values.count(name))] for name in names]
    if mode == "codes":
        levels = sorted(set(cols[0]))
        if not 2 <= len(levels) <= 8 or levels[0] not in ("0", "1"):
            raise ValueError("not a scale")
        start = int(levels[0])
        if levels != [str(i + start) for i in range(len(levels))] or any(
            set(col) != set(levels) or len(col) <= len(levels) for col in cols
        ):
            raise ValueError("inconsistent codes")
        names = [re.sub(r"[ _-]*(?:severity|严重程度)$", "", c, flags=re.I).strip() for c in fields]
        if not all(names) or len({n.casefold() for n in names}) != len(names):
            raise ValueError("ambiguous scales")
        return ["Severity", *(f"Code {v} (%)" for v in levels)], [
            percentages(name, col, levels) for name, col in zip(names, cols)
        ]

    groups, answers = cols
    names = list(dict.fromkeys(groups))
    levels = sorted(set(answers))
    if (
        not 2 <= len(names) <= 8
        or any(
            parse_cell(g)[0] != "text"
            or g.casefold() in {"na", "n/a", "unknown", "missing", "未知", "缺失"}
            for g in names
        )
        or len(levels) != 2
    ):
        raise ValueError("not a binary response by group")
    # 只有明确的肯定 / 否定搭档才认，绝不从自由文本推断态度。
    responses = {v.casefold(): v for v in levels}
    for yes, no, positive, negative in ANSWER_PAIRS:
        key = next((k for k in responses if k == yes or k.startswith(yes + " ")), None)
        if key and (other := no + key[len(yes) :]) in responses:
            levels = [responses[key], responses[other]]
            break
    else:
        raise ValueError("unknown response pair")
    parts = []
    for label, role in zip(levels, (positive, negative)):
        part = SurveyPart(f"{fields[1]} · {role} (%)")
        part.option = label
        parts.append(part)
    body = []
    for name in names:
        values = [v for g, v in zip(groups, answers) if g == name]
        if len(values) < 2:
            raise ValueError("not a group")
        body.append(percentages(name, values, levels))
    return [fields[0], *parts], body


def _register_column(header, rows):
    """编码名、地名成对出现，余下只有分类名称。只数明确标注的顶层分类，不猜代码层级、人口权重或实际地区数。"""
    if len(header) < 5 or not all(header) or len(set(header)) != len(header):
        return None
    j = 0
    while j + 1 < len(header):
        m = re.fullmatch(r"(.+?)[ _-]*(?:编码|代码|code)", header[j], re.I)
        if not m or m[1].casefold() != header[j + 1].casefold():
            break
        j += 2
    if j < 4 or j == len(header):
        return None
    candidates = [
        c
        for c in header[j:]
        if re.fullmatch(
            r".+(?:大区|大类|主类|一级分类)|(?:major|primary|top)[ _-](?:class|category|region)",
            c,
            re.I,
        )
    ]
    if len(candidates) != 1:
        return None
    for k in range(0, j, 2):
        if not all(r[k].strip() and parse_cell(r[k + 1])[0] == "text" for r in rows):
            return None
        if sum(r[k].strip().isdecimal() for r in rows) < 0.9 * len(rows):
            return None
    if any(cell.strip() and parse_cell(cell)[0] != "text" for r in rows for cell in r[j:]):
        return None
    return candidates[0]


def normalized_readings(header, rows):
    """原始读数、相对初值的比和比值的自然对数必须逐行一致。时间轴从零严格增加。"""
    if len(header) != 4 or len(rows) < 3:
        return False
    ratio, log = (
        re.sub(r"[\s_]", "", c).casefold().replace("（", "(").replace("）", ")") for c in header[2:]
    )
    if not re.fullmatch(r"([a-z])t?/\1[0₀]", ratio) or log != f"ln({ratio})":
        return False
    last = -1.0
    initial = None
    for row in rows:
        parsed = [parse_cell(c) for c in row]
        if len(parsed) != 4 or any(tag != "numeric" for tag, _ in parsed):
            return False
        when, signal, rel, ln = (v for _, v in parsed)
        if initial is None:
            if when != 0 or signal <= 0:
                return False
            initial = signal
        if when <= last or rel <= 0 or not math.isclose(signal / initial, rel, rel_tol=1e-6):
            return False
        if not math.isclose(math.log(rel), ln, rel_tol=1e-6, abs_tol=1e-8):
            return False
        last = when
    return True


def summary_label(name):
    """汇总行常用的名字（Mean / Total / 平均值 / 合计……）。这种行不是又一个组、又一条记录。"""
    key = re.sub(r"[\s.:：]+", "", name).casefold()
    return bool(
        re.fullmatch(
            r"(?:grand|sub)?total|totals|mean|average|avg|sum|sd|stdev|std|stddev|se|sem|median"
            r"|平均|平均值|均值|合计|总计|总和|小计|中位数|标准差|标准误",
            key,
        )
    )


def wrap_name(text, room, measure, lines=None):
    """长名称按宽度换行：先在空格、连字符后和汉字、假名之间断，不够再在逗号、右括号后断，不拆单词。
    放不进 `lines` 行、或有一段断不开又放不下 = None。`lines` 不给 = 照断点换行，放不下的整段原样留着。"""
    if measure(text) <= room:
        return text
    for marks in (r"\s\-‐/_", r"\s\-‐/_,，、)）"):
        cjk = r"\u3040-\u30ff\u3400-\u9fff"
        pieces = re.split(rf"(?<=[{marks}])|(?<=[{cjk}])|(?=[{cjk}])", text)
        out = [""]
        for piece in filter(None, pieces):
            if out[-1] and measure((out[-1] + piece).rstrip()) > room:
                out.append("")
            out[-1] += piece
        out = [ln.strip() for ln in out]
        if all(measure(ln) <= room for ln in out) and (lines is None or len(out) <= lines):
            return "\n".join(out)
    return "\n".join(out) if lines is None else None


def analyte_grid_fits(
    panels, groups, width=150.0, smallest=7.0, size=9.0, repeated=False, positions=False
) -> bool:
    """出图前的估计：按这张图的栏宽（mm），有没有一种列数（3 / 2 / 1）让名称不拆词地换行、每格短边
    不小于 25 mm、图高不超过 230 mm。估不出真实字形，按偏宽的字符宽度算（宽到 DejaVu 一档），拿不准就
    当放不下。`size` 是正文字号，整词放不下时脚本退到 `smallest`；`repeated`：各格样本量不同，组名每行
    都要写；`positions`：改估位置散点图（横轴是数值，组名在图例里）。"""

    def width_at(pt):
        def measure(text):
            em = sum(
                1.0
                if ord(c) > 0x2E7F or c in "mwMW%@"
                else 0.78
                if c.isupper()
                else 0.34
                if c in " .,'ijl|:;"
                else 0.42
                if c in "frt-()[]"
                else 0.63
                for c in text
            )
            return em * pt * 25.4 / 72

        return measure

    def wrap(texts, room, lines):
        """`(各名称的行数, 用到的字号)`；缩到下限仍有整词放不下或超过 `lines` 行 = None。"""
        pt = size
        while any(wrap_name(t, room, width_at(pt), 99) is None for t in texts):
            if pt <= smallest:
                return None
            pt = max(smallest, pt - 0.5)
        out = [wrap_name(t, room, width_at(pt), lines) for t in texts]
        return None if None in out else (max(t.count("\n") + 1 for t in out), pt)

    for ncols in (3, 2, 1):
        room = width / ncols - 20  # 栏宽减去每格的纵轴刻度和标题
        if room < 25 or ncols > len(panels):
            continue
        if positions:
            titles = wrap(panels, room, 3 if ncols > 1 else 99)
            # 图例放在整张图上方，一项一行地估
            entries = wrap(groups, width - 6 * size * 25.4 / 72, 99)
            if titles is None or entries is None:
                continue
            rows = (len(panels) + ncols - 1) // ncols
            title = titles[0] * 1.3 * titles[1] * 25.4 / 72
            legend = len(groups) * entries[0] * 1.5 * entries[1] * 25.4 / 72
            if rows * (28 + title + 12) + legend <= 230:
                return True
            continue
        slot = room / (len(groups) + 0.2) - size * 25.4 / 72 / 2
        # 单列时脚本不限行数，只受图高约束
        titles = wrap(panels, room, 3 if ncols > 1 else 99)
        names = wrap(groups, slot, 4 if ncols > 1 else 99)
        if titles is None or names is None or width_at(names[1])("(n = 00)") > slot:
            continue
        rows = (len(panels) + ncols - 1) // ncols
        title = titles[0] * 1.3 * titles[1] * 25.4 / 72
        label = (names[0] + 2) * 1.3 * names[1] * 25.4 / 72
        height = rows * (28 + title + 3 + (label if repeated else 0)) + (0 if repeated else label)
        if height <= 230:
            return True
    return False


def check_analytes(header, rows, axes, max_groups, max_facets, skip_na=False):
    """一份样本测几种物质。预览和脚本都按列名、样本键复核，列序和行数不作依据。"""
    sample_column, factor, analyte, value, position = axes
    expected = [c for c in axes if c is not None]
    if sorted(header) != sorted(expected):
        raise ValueError("Column names or units changed. Select the sample table again.")
    si, fi, ai, yi = (header.index(c) for c in (sample_column, factor, analyte, value))
    pi = header.index(position) if position else None
    samples, seen, counts = {}, set(), {}
    groups, panels = set(), set()
    positions, first, varied = {}, {}, set()
    missing = 0
    for row in rows:
        if len(row) != len(header):
            raise ValueError("A sample row has the wrong number of columns.")
        sample, group, panel = (row[j].strip() for j in (si, fi, ai))
        at = None
        if pi is not None:
            kind, at = parse_cell(row[pi])
            if kind != "numeric" or "%" in row[pi]:
                raise ValueError("A sample position is missing or is not numeric.")
            # 同一位置跨组重现，可能是配对或区组，不能直接把它当背景坐标。
            if positions.setdefault(at, group) != group:
                raise ValueError(
                    "A position occurs in multiple groups. Check the experimental design."
                )
        if samples.setdefault(sample, (group, at)) != (group, at):
            raise ValueError("The same sample occurs in different groups or positions.")
        if (sample, panel) in seen:
            raise ValueError("Multiple rows for the same sample and analyte. Check replicates.")
        seen.add((sample, panel))
        panels.add(panel)
        groups.add(group)
        if len(groups) > max_groups or len(panels) > max_facets:
            raise ValueError("Too many groups or analytes. Select the table again.")
        kind, reading = parse_cell(row[yi])
        if kind == "numeric" and "%" not in row[yi]:
            counts[group, panel] = counts.get((group, panel), 0) + 1
            if first.setdefault(sample, reading) != reading:
                varied.add(sample)
        elif kind in ("empty", "nan") or (skip_na and row[yi].strip() in ("NA", "N/A", "#N/A")):
            missing += 1
        else:
            raise ValueError("Expected numeric analyte readings in the original units.")

    def suspect(key):
        return (
            not key
            or summary_label(key)
            or re.fullmatch(
                r"[-–—.]+|#?n/?a|nan|null|none|missing|n|standard (?:deviation|error(?: of the mean)?)"
                r"|mean\s*[±+].+|平均值?\s*±.+|总数|样本量",
                key,
                re.I,
            )
        )

    if any(suspect(key) for key in samples) or any(suspect(key) for key in groups):
        raise ValueError("A sample or group is missing or is a summary.")
    if any(parse_cell(key)[0] != "text" for key in groups | panels):
        raise ValueError("Expected named groups and analytes.")
    if any(suspect(key) for key in panels):
        # 按元素分析时 Na 是钠，Se 是硒，N 是氮。只在整列都是规范的元素符号时放行；
        # 大写 NA 仍是疑似缺失，SE 仍是疑似标准误。这项判定绝不用于样本或组别。
        elements = (
            "H He Li Be B C N O F Ne Na Mg Al Si P S Cl Ar K Ca Sc Ti V Cr Mn Fe Co Ni Cu Zn "
            "Ga Ge As Se Br Kr Rb Sr Y Zr Nb Mo Tc Ru Rh Pd Ag Cd In Sn Sb Te I Xe Cs Ba La "
            "Ce Pr Nd Pm Sm Eu Gd Tb Dy Ho Er Tm Yb Lu Hf Ta W Re Os Ir Pt Au Hg Tl Pb Bi Po "
            "At Rn Fr Ra Ac Th Pa U Np Pu Am Cm Bk Cf Es Fm Md No Lr Rf Db Sg Bh Hs Mt Ds Rg "
            "Cn Nh Fl Mc Lv Ts Og"
        ).split()
        if not panels.issubset(elements):
            raise ValueError("An analyte is missing or is a summary.")
    if len(groups) < 2 or len(panels) < 2 or len(seen) != len(samples) * len(panels):
        raise ValueError("Expected one row per sample and analyte across at least two groups.")
    if any(counts.get((g, a), 0) < 2 for g in groups for a in panels):
        raise ValueError("Each analyte needs at least two measurements in each group.")
    if len(varied) < 2:
        raise ValueError("The values may describe samples, not individual analytes.")
    return missing


def recorded_runs(table, numbers):
    """同表反复给出同样的四列和各自的条件行。按段核对，保留原行号、四列原值及每段独立的标签。"""
    if not 10 <= len(table) <= 10000 or len(table) != len(numbers) or len(table[0]) < 4:
        return None

    def key(row):
        return tuple(c.strip().replace("（", "(").replace("）", ")") for c in row[:4])

    starts = [
        i
        for i, r in enumerate(table)
        if len(r) >= 4 and "/" in r[2] and r[3].strip().lower().startswith("ln")
    ]
    if not 2 <= len(starts) <= 8 or starts[0] == 0:
        return None
    cols = table[starts[0]][:4]
    if not all(cols) or len(set(cols)) != 4 or "Series" in cols:
        return None
    # 第一段条件行之前只能是标题、日期一类文字。那里有数 = 另有一张表，不能只画后面的几段。
    if any(parse_cell(c)[0] == "numeric" for r in table[: starts[0] - 1] for c in r):
        return None
    segments = []
    labels = []
    ph = []
    for i, stop in zip(starts, [*starts[1:], len(table)]):
        marker = table[i - 1]
        if (
            key(table[i]) != key(cols)
            or any(v.strip() for v in table[i][4:])
            or sum("=" in v for v in marker) < 2
            or numbers[i] != numbers[i - 1] + 1
        ):
            return None
        end = i + 1
        while end < stop and parse_cell(table[end][0])[0] == "numeric":
            if numbers[end] != numbers[end - 1] + 1 or any(v.strip() for v in table[end][4:]):
                return None
            end += 1
        readings = [r[:4] for r in table[i + 1 : end]]
        if not normalized_readings(cols, readings):
            return None
        # 列中间不能悄悄少读一行。右侧另有参数表时，不含时间和原值的记录不进入曲线。
        if any(parse_cell(c)[0] == "numeric" for r in table[end:stop] for c in r[:2]):
            return None
        segments.append((i + 1, end))
        # 条件行前有一行短标题，或条件行最后一项是文字。没有唯一标识就用原表位置。
        title = table[i - 2] if i >= 2 else []
        if title and not any(title[1:]) and re.search(r"[^\W\d_]", title[0]):
            name = title[0].strip()
        else:
            name = next(
                (
                    v.strip()
                    for v in reversed(marker)
                    if parse_cell(v)[0] == "text" and not re.match(r"^k\s*=", v, re.I)
                ),
                "",
            )
        labels.append(name)
        ph.append(
            next(
                (
                    v.strip()
                    for v in marker
                    if re.fullmatch(r"ph\s*=\s*\d+(?:\.\d+)?", v.strip(), re.I)
                ),
                "",
            )
        )
    if all(ph) and len({v.casefold() for v in ph}) > 1:
        labels = [f"{v} ({p})" if v != p else v for v, p in zip(labels, ph)]
    if len(set(labels)) != len(starts) or not all(
        0 < len(v) <= 36 and v.isprintable() for v in labels
    ):
        labels = [f"#{numbers[i]}" for i in starts]
    body = []
    origins = []
    for label, (start, end) in zip(labels, segments):
        body.extend([*r[:4], label] for r in table[start:end])
        origins.extend(numbers[start:end])
    return [*cols, "Series"], body, origins


def unread_rows(table, numbers, origins):
    """分段读数之后仍有数字、又没有进图的行（旁表、拟合结果汇总）。按行号如实报为未画。条件行里的设定值不算。"""
    used = set(origins)
    return tuple(
        n
        for n, r in zip(numbers, table)
        if n not in used
        and sum("=" in c for c in r) < 2
        and any(parse_cell(c)[0] == "numeric" for c in r)
    )


def checked_stats(cells, stated, fields):
    """均值、样本 SD、SEM、n 均需与这一组非缺失原值一致。只接受四位有效数字舍入的量级，不改原始值。"""
    parsed = [parse_cell(c) for c in cells]
    samples = [x for tag, x in parsed if tag == "numeric"]
    n = len(samples)
    if n < 2 or any(tag == "text" for tag, _ in parsed) or any(abs(x) > 1e140 for x in samples):
        return False
    mean = math.fsum(samples) / n
    sd = math.sqrt(math.fsum((v - mean) ** 2 for v in samples) / (n - 1))
    stats = {"mean": mean, "sd": sd, "sem": sd / math.sqrt(n), "n": n}
    if len(stated) != len(fields):
        return False
    for c, kind in zip(stated, fields):
        tag, x = parse_cell(c)
        if tag != "numeric" or (kind != "mean" and x < 0):
            return False
        if kind == "n" and x != n or not math.isclose(x, stats[kind], rel_tol=5e-4, abs_tol=1e-12):
            return False
    return True


def repeated_rows(table, numbers):
    """每段都是「指标名 | n_1 ... n_k | Average | SE」。按组名对齐，重复编号只在各自的指标内有意义。"""
    if not 6 <= len(table) <= 150 or len(table[0]) < 6:
        return None
    headers = [i for i, r in enumerate(table) if r[1].strip().lower() in ("n_1", "rep1", "n1")]
    if not 2 <= len(headers) <= 4 or len(headers) * (len(table[0]) - 3) >= 64:
        return None
    header = table[headers[0]]
    tail = [c.strip().lower() for c in header[-2:]]
    if tail[0] not in ("average", "mean") or tail[1] not in ("se", "sem"):
        return None
    prefix = header[1].strip().lower()[:-1]
    repeats = header[1:-2]
    if any(c.strip().lower() != f"{prefix}{n}" for n, c in enumerate(repeats, 1)):
        return None
    labels = []
    out = []
    groups = None
    names = ["Group"]
    origins = []
    width = len(repeats) * len(headers)
    at = 0
    for i in headers:
        if (
            any(any(r[1:]) or parse_cell(r[0])[0] == "numeric" for r in table[at:i])
            or table[i][1:] != header[1:]
        ):
            return None
        title = table[i][0].strip()
        if not title or " · " in title or title in labels or not title.isprintable():
            return None
        labels.append(title)
        names.extend(f"{title} · {c}" for c in repeats)
        at = i + 1
        keys = []
        while at < len(table) and at not in headers and any(table[at][1:]):
            r = table[at]
            group = r[0].strip()
            if not group or group in keys or summary_label(group) or parse_cell(group)[0] != "text":
                return None
            if not checked_stats(r[1:-2], r[-2:], ("mean", "sem")):
                return None
            keys.append(group)
            origins.append(numbers[at])
            # 一行仍指向一个原行号，跨指标不做配对。只填本段对应的重复值列。
            row = [group] + [""] * width
            offset = 1 + (len(labels) - 1) * len(repeats)
            row[offset : offset + len(repeats)] = r[1:-2]
            out.append(row)
            at += 1
        if not 2 <= len(keys) <= 12 or (groups and set(keys) != groups):
            return None
        groups = set(keys)
    if at != len(table) or any(not any(c.strip() for c in col) for col in zip(*out)):
        return None
    return names, out, origins, tuple(labels)


def repeated_panels(table, numbers, merges):
    """横向合并的面板标题下是相同的组别，每组末尾附均值、标准差和标准误。按列核对后只保留原值。"""
    if not 7 <= len(table) <= 250 or not 2 <= len(merges) <= 8:
        return None
    levels = {}
    for n, a, b in merges:
        levels.setdefault(n, []).append((a, b))
    starts = [i for i, n in enumerate(numbers) if n in levels]
    if not starts or starts[0] != 0:
        return None
    titles = []
    groups = None
    body = []
    origins = []
    units = set()
    for i, end in zip(starts, [*starts[1:], len(table)]):
        if end - i < 7:
            return None
        areas = sorted(levels[numbers[i]])
        if (
            areas[0][0]
            or any(b + 1 != c for (_, b), (c, _) in zip(areas, areas[1:]))
            or areas[-1][1] < len(table[0]) - 1
        ):
            return None
        for left, right in areas:
            rows = [r[left : right + 1] for r in table[i:end]]
            title = rows[0][0].strip() if rows[0] else ""
            m = re.fullmatch(r"(.+?)\s*\(([^()]+)\)", title)
            if not m or not m[1].strip() or not m[2].strip() or any(rows[0][1:]) or m[1] in titles:
                return None
            units.add(m[2].strip())
            titles.append(m[1].strip())
            parts = [j for j, c in enumerate(rows[1]) if c.strip()]
            heads = [rows[1][j].strip() for j in parts]
            if (
                0 in parts
                or not 2 <= len(heads) <= 8
                or len(set(heads)) != len(heads)
                or (groups and heads != groups)
            ):
                return None
            groups = heads
            if [r[0].strip().lower() for r in rows[-3:]] != [
                "mean",
                "std. deviation",
                "std. error of mean",
            ]:
                return None
            if any(v.strip() for r in rows[2:-3] for j, v in enumerate(r) if j not in parts):
                return None
            if any(v.strip() for r in rows[-3:] for j, v in enumerate(r) if j and j not in parts):
                return None
            for j in parts:
                if not checked_stats(
                    [r[j] for r in rows[2:-3]], [r[j] for r in rows[-3:]], ("mean", "sd", "sem")
                ):
                    return None
            body.extend([titles[-1], *(r[j] for j in parts)] for r in rows[2:-3])
            origins.extend(numbers[i + 2 : end - 3])
    # 单位写法只差计数名时（“#cells x 10^4/mm3” 与 “x 10^4/mm3”）须共享同一量名。
    unit = max(units, key=len)
    stems = {t.partition(" of ")[0] for t in titles if " of " in t}
    stem = next(iter(stems)) if len(stems) == 1 and all(" of " in t for t in titles) else ""
    if len(units) > 1 and not (
        len(units) == 2
        and unit.startswith("#")
        and " " in unit
        and unit.partition(" ")[2] in units
        and stem
    ):
        return None
    if len(titles) < 2 or len(set(titles)) != len(titles) or "Panel" in groups:
        return None
    if stem and all(parse_cell(t.partition(" of ")[2])[0] == "text" for t in titles):
        for r in body:
            r[0] = r[0].partition(" of ")[2]
    else:
        stem = "Value"
    return ["Panel", *groups], body, origins, (f"{stem} ({unit})",)


def treatment_headings(names):
    """原量、均值和标准差。单位逐字相同；希腊字母可以写全名，不能拿相近的字母或单位凑。"""
    import unicodedata

    raw, avg, sd = (c.strip() for c in names)
    if max(len(raw), len(avg), len(sd)) > 120:
        return False
    m = re.fullmatch(r"(.+?)\s+(\([^()]+\))", raw)
    a = re.fullmatch(r"(.+?)\s+avg(?:\s+(\([^()]+\)))?", avg)
    b = re.fullmatch(r"(.+?)\s+std(?:\s+(\([^()]+\)))?", sd)
    if not m or not a or not b or a.groups() != b.groups() or (a[2] and a[2] != m[2]):
        return False
    if m[1] == a[1]:
        return True
    if len(a[1]) != 1 or not a[2]:
        return False
    name = unicodedata.name(a[1], "")
    return name.startswith(("GREEK SMALL LETTER ", "GREEK CAPITAL LETTER ")) and (
        name.partition(" LETTER ")[2].casefold() == m[1].casefold()
    )


def treatment_rows(table, numbers, *, selected=False):
    """只有条件列换名的多段原值，末尾有对应量的均值、标准差和 n。每段内先核对，再补全该段条件。"""
    if len(table) < 6 or len(table) > 5000 or len(table[0]) < 6:
        return None
    j = next((i for i, c in enumerate(table[0]) if c.strip()), 0)
    head = table[0][j:]
    axis_name = "Condition"
    if selected and (
        len(head) > 40
        or len(table) != len(numbers)
        or any(len(row) != len(table[0]) for row in table)
    ):
        return None
    if (
        any(any(r[:j]) for r in table)
        or len(head) < 6
        or not all(head)
        or len(set(head[1:])) != len(head) - 1
        or axis_name in head[1:]
        or head[-1].strip().lower() != "n"
    ):
        return None
    stem = head[-2].strip().removesuffix(" std")
    if selected:
        if not treatment_headings(head[-4:-1]):
            return None
    elif (
        head[-2] != f"{stem} std"
        or head[-3] != f"{stem} avg"
        or not head[-4].startswith(stem + " (")
    ):
        return None
    sections = [i for i, r in enumerate(table) if r[j + 1 :] == head[1:]]
    headings = [table[i][j].strip() for i in sections]
    if (
        not (1 if selected else 2) <= len(sections) <= 8
        or not all(headings)
        or len(set(headings)) != len(headings)
    ):
        return None
    body = []
    origins = []
    labels = set()
    generic = (axis_name.lower(), "treatment")
    if selected and any(
        len(h) > 100 or (h.lower() not in generic and not re.fullmatch(r".+\s+\([^()]+\)", h))
        for h in headings
    ):
        return None
    single = len(sections) == 1
    numeric_levels = set()
    if single:
        # 同一列的剂量保留原列名与数值。不同单位的多段合读时，才把剂量和单位一起移到类别上。
        axis_name = headings[0]
    for i, stop in zip(sections, [*sections[1:], len(table)]):
        if selected and numbers[stop - 1] - numbers[i] != stop - 1 - i:
            return None
        starts = [n for n in range(i + 1, stop) if table[n][j].strip()]
        if not starts or starts[0] != i + 1:
            return None
        for a, b in zip(starts, [*starts[1:], stop]):
            # 只有给出的 N、均值和 SD 都吻合时才把明确的 NA 视作缺失。
            measured = ["" if r[-4].strip() == "NA" else r[-4] for r in table[a:b]]
            if not checked_stats(measured, table[a][-3:], ("mean", "sd", "n")):
                return None
            if any(any(r[-3:]) for r in table[a + 1 : b]):
                return None
            key = table[i][j].strip()
            level = table[a][j].strip()
            label = level if key.lower() in generic else f"{key} = {level}"
            if label in labels:
                return None
            if selected:
                kind, value = parse_cell(level)
                if len(label) > 150 or kind in ("empty", "nan") or len(labels) >= 8:
                    return None
                if kind == "numeric":
                    if (key, value) in numeric_levels:
                        return None
                    numeric_levels.add((key, value))
            labels.add(label)
            for k in range(a, b):
                body.append(
                    [
                        level if single else label,
                        *table[k][j + 1 : -4],
                        measured[k - a],
                        *table[k][-3:],
                    ]
                )
                origins.append(numbers[k])
    details = (head[-4].strip() if selected else head[-4],)
    if selected:
        # 单一条件没有分组轴，导出时需再次核对图下的标签。
        details += (next(iter(labels)),) if len(labels) == 1 else tuple(headings)
        head = [h.strip() for h in head]
        if single and numeric_levels and len(numeric_levels) != len(labels):
            return None
    return [axis_name, *head[1:]], body, origins, details


def same_spans(table):
    """同宽小表之间必须有贯穿全表的空列，不能从数值变化量猜列界。"""
    if not 5 <= len(table) <= 5000 or not 7 <= len(table[0]) <= 48:
        return None
    spans = []
    for j, col in enumerate(zip(*table)):
        if any(c.strip() for c in col):
            if spans and spans[-1][1] == j:
                spans[-1][1] += 1
            else:
                spans.append([j, j + 1])
    if not 2 <= len(spans) <= 4 or len({b - a for a, b in spans}) != 1:
        return None
    return spans


def parallel_sections(table, numbers, merges, spans):
    """并排指标的两个因子来自同样的合并组头，或来自各自的条件列和明确的受试者号。只按名称比较，不按行号配对。"""
    if spans[0][1] - spans[0][0] < 4:
        return None
    titles = []
    header = ["Group"] if merges else ["Condition", "Subject"]
    body = []
    origins = []
    reference = None
    expected = set()
    for left, right in spans:
        t = [r[left:right] for r in table]
        blocks = []
        if merges:
            # 量名跨整块，下一层各条件下的列名逐一相同。上方可有一行合并的插图编号。
            first = int(bool(re.fullmatch(r"(?i)fig(?:ure)?\.?\s*\S+", t[0][0].strip())))
            if len(t) < first + 5 or any(any(r[1:]) for r in t[: first + 1]):
                return None
            title = t[first][0].strip()
            expected.update((n, left, right - 1) for n in numbers[: first + 1])
            subs = [j for j, c in enumerate(t[first + 1]) if c.strip()]
            if not 2 <= len(subs) <= 6 or subs[0] != 0:
                return None
            leaves = t[first + 2][: subs[1]]
            if t[first + 2] != leaves * len(subs):
                return None
            for j in subs:
                expected.add((numbers[first + 1], left + j, left + j + len(leaves) - 1))
                block = [
                    (numbers[i], [""], t[i][j : j + len(leaves)])
                    for i in range(first + 3, len(t))
                    if any(t[i][j : j + len(leaves)])
                ]
                blocks.append((t[first + 1][j].strip(), block))
        else:
            if t[0][:2] != ["", ""] or t[1][:2] != ["", ""] or any(t[0][3:]):
                return None
            title = t[0][2].strip()
            leaves = t[1][2:]
            for n, row in zip(numbers[2:], t[2:]):
                if not any(row):
                    continue
                if row[0].strip():
                    blocks.append((row[0].strip(), []))
                person = row[1].strip()
                if not blocks or not re.fullmatch(
                    r"(?i)(?:sub(?:ject)?|participant|patient)[ _-]?\d+", person
                ):
                    return None
                blocks[-1][1].append((n, [person], row[2:]))
            person_ids = [{p[0] for _, p, _ in group} for _, group in blocks]
            if (
                not 2 <= len(blocks) <= 6
                or any(len(ids) != len(group) for ids, (_, group) in zip(person_ids, blocks))
                or not set.intersection(*person_ids)
            ):
                return None
        axes = [name for name, _ in blocks], leaves
        if (
            not title
            or " · " in title
            or title in titles
            or not title.isprintable()
            or not 2 <= len(leaves) <= 8
        ):
            return None
        if any(
            not all(names)
            or len(set(names)) != len(names)
            or any(parse_cell(c)[0] != "text" or " · " in c for c in names)
            for names in axes
        ) or (reference and axes != reference):
            return None
        reference = axes
        header.extend(f"{title} · {c}" for c in leaves)
        # 多条件横排展开后会增加占位格；补齐之前限制合成表的大小。
        if (len(body) + sum(len(g) for _, g in blocks)) * (2 + len(spans) * len(leaves)) > 250000:
            return None
        for name, group in blocks:
            if len(group) < 2 or any(
                sum(parse_cell(v)[0] == "numeric" for v in col) < 2
                for col in zip(*(cells for _, _, cells in group))
            ):
                return None
            for n, id_cells, cells in group:
                if any(parse_cell(v)[0] == "text" for v in cells) or not any(
                    parse_cell(v)[0] == "numeric" for v in cells
                ):
                    return None
                k = len(titles) * len(leaves)
                row = [""] * (len(spans) * len(leaves))
                row[k : k + len(leaves)] = cells
                body.append([name, *([] if merges else id_cells), *row])
                origins.append(n)
        titles.append(title)
    if expected != set(merges):
        return None
    return header, body, origins, tuple(titles)


def paired_curves(table, numbers, merges, spans):
    """并排的小图保留各自的完整横轴。只合并同一组量、同一套角色的表段；不同取样网格不按行配对。"""
    if len(spans) not in (1, 2):
        return None
    width = spans[0][1] - spans[0][0]
    head = table[1][slice(*spans[0])]
    if not all(c.strip() for c in head) or (len(spans) == 2 and head != table[1][slice(*spans[1])]):
        return None
    x = head[0]
    if width == 3:
        # 同一函数的 f(t)、df(t)，每个具名面板都提供逐点、非负的差量，只按给定列画，统计类型未知。
        y, d = head[1:]
        function = re.fullmatch(r"([a-zA-Z]\w*)\((\w+)\)", y)
        if not function or d != "d" + y or x.split()[0] != function[2]:
            return None
        if set(merges) != {(numbers[0], a, b - 1) for a, b in spans}:
            return None
        labels = [table[0][a].strip() for a, b in spans if not any(table[0][a + 1 : b])]
        if (
            len(labels) != len(spans)
            or len(set(labels)) != len(spans)
            or any(parse_cell(c)[0] != "text" or not c.isprintable() for c in labels)
        ):
            return None
        mode = "curves"
        n = 1
    else:
        # 每个面板有同一组通道的原值与归一化值；全表须共享常比例，且角色由标题明示。
        n = (width - 1) // 2
        if len(spans) != 2 or merges or width != 2 * n + 1 or not 2 <= n <= 4:
            return None
        y, d = head[1], head[-1]
        if head[1:] != [y] * n + [d] * n or not re.fullmatch(
            r"(?i)(?:[a-z]_?r|relative .+|normali[sz]ed .+)", d
        ):
            return None
        labels = []
        directions = []
        for k, (a, b) in enumerate(spans):
            names = table[0][a + 1 : b]
            if table[0][a] or names[:n] != names[n:]:
                return None
            role = (
                r"(?i)(?:theoretical|theory|model)"
                if not k
                else r"(?i)(?:experiment(?:s|al)?|measured)"
            )
            keys = []
            for c in names[:n]:
                match = re.fullmatch(role + r"\s*\(([^()]+)\)", c.strip())
                if not match:
                    return None
                keys.append(match[1].strip())
            if not all(keys) or len(set(keys)) != n or (k and directions != keys):
                return None
            directions = keys
            labels.extend(c.strip() for c in names[:n])
        mode = "model"
    header = [x, y, d, "Series"]
    if len(set(header)) != 4:
        return None
    scale = None
    body = []
    origins = []
    for k, (a, b) in enumerate(spans):
        for j in range(n):
            xy = []
            for num, r in zip(numbers[2:], table[2:]):
                if not any(r[a:b]):
                    continue
                cells = [r[a], r[a + 1 + j], r[a + 1 + n + j]]
                coords = [parse_cell(c) for c in cells]
                if any(t != "numeric" for t, _ in coords):
                    return None
                t, v, u = [q for _, q in coords]
                if xy and t <= xy[-1][0]:
                    return None
                if mode == "curves":
                    if not 0 <= u < v:
                        return None
                else:
                    if scale is None and v:
                        scale = u / v
                    if scale is None:
                        if u:
                            return None
                    elif (
                        not math.isfinite(scale)
                        or scale <= 0
                        or not math.isclose(u, v * scale, rel_tol=1e-6)
                    ):
                        return None
                xy.append((t, v))
                body.append([*cells, labels[k * n + j]])
                origins.append(num)
            if len(xy) < 4 or not any(v for _, v in xy):
                return None
            if mode == "curves":
                signs = {v2 > v1 for (_, v1), (_, v2) in zip(xy, xy[1:]) if v1 != v2}
                if len(signs) < 2:
                    return None
    if mode == "model" and scale is None:
        return None
    if len(spans) == 1:
        # 单独选中一个面板时没有分组变量，不引入取值恒定的 Series 列。
        return mode, header[:3], [row[:3] for row in body], origins, tuple(labels)
    return mode, header, body, origins, tuple(labels)


def followup_intervals(table, numbers, merges):
    """纵向随访表。每次测量严格对应均值、95% 区间下限和上限三行，每项有两组及两者之差。"""
    width = len(table[0])
    if not 9 <= width <= 21 or width % 3 or not 11 <= len(table) <= 302 or (len(table) - 2) % 3:
        return None
    head = table[1][3:6]
    if (
        head[-1].strip().lower() != "difference"
        or len(set(head)) != 3
        or any(t.strip() != t or not t for t in head)
    ):
        return None
    starts = range(3, width, 3)
    if any(table[0][:3] + table[1][:3]) or any(
        table[1][j : j + 3] != head or any(table[0][j + 1 : j + 3]) for j in starts
    ):
        return None
    titles = [table[0][j].strip() for j in starts]
    if len(set(titles)) != len(titles) or any(parse_cell(t)[0] != "text" for t in titles):
        return None
    expected = {(numbers[0], j, j + 2) for j in starts}
    if not expected.issubset(merges):
        return None
    unit = ""
    times = []
    body = []
    origins = []
    for i in range(2, len(table), 3):
        mean, lo, hi = table[i : i + 3]
        when = re.fullmatch(r"(\d{1,6})\s+(month|week|day|year)s?", mean[0].strip().lower())
        if not when or (times and (unit != when[2] or int(when[1]) <= times[-1])):
            return None
        unit = when[2]
        times.append(int(when[1]))
        if mean[1].strip().lower() != "mean" or mean[2] or lo[0] or any(hi[:2]):
            return None
        if (
            " ".join(lo[1].lower().split()) != "95% confidence interval"
            or lo[2].strip().lower() != "lower bound"
            or hi[2].strip().lower() != "upper bound"
        ):
            return None
        expected.add((numbers[i], 1, 2))
        for j, title in zip(starts, titles):
            row = [when[1], title]
            centers = []
            for k in range(j, j + 3):
                cells = mean[k], lo[k], hi[k]
                values = [parse_cell(c) for c in cells]
                if any(tag != "numeric" for tag, _ in values):
                    return None
                v, lower, upper = [x for _, x in values]
                if not lower <= v <= upper or not math.isfinite(upper - lower):
                    return None
                centers.append(v)
                # 半宽只用于标识给定区间和列角色；绘制时用两侧各自的原始端点，不能约成对称棒。
                row.extend([mean[k], str((upper - lower) / 2), lo[k], hi[k]])
            # 原表的差值可能按一位小数报告。只接受原差值或按该精度舍入的数，不按区间反推差值。
            delta = centers[1] - centers[0]
            if not any(
                math.isclose(d, centers[2], abs_tol=1e-10) for d in (delta, round(delta, 1))
            ):
                return None
            body.append(row)
            origins.append(numbers[i])
    # 标题必须覆盖整组三列。Mean 后的空格已逐行核对，Excel 有时只合并其中的一部分。
    if not set(merges).issubset(expected):
        return None
    header = [unit.title(), "Measure"]
    for name in head:
        header.extend([name, name + " 95% CI", name + " 95% CI lower", name + " 95% CI upper"])
    if len(set(header)) != len(header):
        return None
    return header, body, origins, tuple(head)


def replicate_panels(table, numbers, spans):
    """并排的重复实验，各段同一组条件且各有唯一重复编号。长短不齐的条件不是配对记录。"""
    a, b = spans[0]
    header = [c.strip() for c in table[0][a:b]]
    if (
        not 3 <= len(header) <= 13
        or not all(header)
        or len(set(header)) != len(header)
        or not re.fullmatch(
            r"(?i)(?:replicate|repeat|重复)(?:[ _-]*(?:id|number|no\.?|#|编号))?", header[0]
        )
        or any(parse_cell(c)[0] != "text" for c in header[1:])
    ):
        return None
    body, origins, ids = [], [], set()
    for a, b in spans:
        if [c.strip() for c in table[0][a:b]] != header:
            return None
        start = len(body)
        ident = None
        for n, row in zip(numbers[1:], table[1:]):
            if not any(row[a:b]):
                continue
            value = row[a].strip()
            if not re.fullmatch(r"[1-9]\d{0,4}", value) or (ident and value != ident):
                return None
            ident = value
            cells = row[a + 1 : b]
            if not any(cells) or any(c.strip() and parse_cell(c)[0] != "numeric" for c in cells):
                return None
            body.append([f"{header[0]} {value}", *cells])
            origins.append(n)
        if (
            not ident
            or ident in ids
            or any(
                sum(bool(row[j].strip()) for row in body[start:]) < 2 for j in range(1, len(header))
            )
        ):
            return None
        ids.add(ident)
    return header, body, origins, ()


def nested_replicates(table, numbers):
    """两层明确标为生物学和技术重复的平衡设计。先在每次生物学重复内平均，不能把读数个数当样本量。"""
    if not 5 <= len(table) <= 60 or not 5 <= len(table[0]) <= 96:
        return None

    def flags(row, kind):
        result = {}
        for j, cell in enumerate(row):
            if not cell.strip():
                continue
            m = re.fullmatch(
                kind + r"[\s_-]*(?:rp|rep(?:licate)?)[\s_#-]*(\d+)", cell.strip(), re.I
            )
            if not m:
                return {}
            result[j] = int(m[1])
        return result

    i = next((k for k, row in enumerate(table[:4]) if flags(row, r"bio(?:logical)?")), None)
    if not i or i + 3 >= len(table):
        return None
    bios = flags(table[i], r"bio(?:logical)?")
    tech = flags(table[i + 1], r"tech(?:nical)?")
    left = min(bios) - 1
    if left < 0 or not 2 <= len(bios) <= 12 or len(set(bios.values())) != len(bios):
        return None
    if not tech or min(tech) != left + 1 or not bios.keys() <= tech.keys():
        return None

    def caption(row):
        return parse_cell(row[left])[0] == "text" and all(
            j == left or not c.strip() for j, c in enumerate(row)
        )

    if not all(caption(row) for row in table[:i]):
        return None
    title = table[i - 1][left].strip()
    if len(title) > 64 or " · " in title:
        return None
    end = len(table) - int(caption(table[-1]) and "rep" in table[-1][left].lower())
    origins = numbers[i + 2 : end]
    if len(origins) < 2 or numbers[end - 1] - numbers[i] != end - i - 1:
        return None
    rows = table[i + 2 : end]
    names = [row[left].strip() for row in rows]
    if len(set(names)) != len(names) or any(
        parse_cell(s)[0] != "text" or summary_label(s) for s in names
    ):
        return None
    if any(any(c.strip() for c in r[:left]) for r in rows):
        return None

    body = [[name] for name in names]
    quantity = title + " (mean per biological replicate)"
    header = ["Group"]
    pattern = None
    for a, b in zip(bios, [*list(bios)[1:], len(table[0])]):
        while b > a and all(not row[b - 1].strip() for row in rows):
            b -= 1
        marks = [j for j in tech if a <= j < b]
        ids = [tech[j] for j in marks]
        if len(marks) < 2 or len(set(ids)) != len(ids) or (b - a) % len(marks):
            return None
        width = (b - a) // len(marks)
        if marks != list(range(a, b, width)) or (pattern and pattern != (ids, width)):
            return None
        pattern = (ids, width)
        header.append(quantity + " · " + table[i][a].strip())
        for row, dest in zip(rows, body):
            cells = [parse_cell(c) for c in row[a:b]]
            if any(tag != "numeric" or abs(x) > 1e140 for tag, x in cells):
                return None
            dest.append(str(math.fsum(x for _, x in cells) / len(cells)))
    if len(tech) != len(bios) * len(pattern[0]):
        return None
    return header, body, origins, (quantity,)


def bin_counts(table, numbers, merges):
    """时间分箱已给频数。只有单位逐行一致、坐标递增，才拆开数字和单位。"""
    if not 5 <= len(table) <= 1002 or not 3 <= len(table[0]) <= 9:
        return None
    title = table[0][1].strip()
    head = [s.strip() for s in table[1]]
    if (
        not re.match(r"(?i)(?:no\.? of |number of |counts?\b|frequency\b|频数|数量)", title)
        or any(table[0][:1] + table[0][2:])
        or list(merges) != [(numbers[0], 1, len(head) - 1)]
        or not re.fullmatch(r"(?i)(?:bin(?:ning)? time|time bin|时间分箱)", head[0])
        or not all(head)
        or len(set(head)) != len(head)
    ):
        return None
    body = []
    unit = None
    previous = -math.inf
    for x, *counts in table[2:]:
        m = re.fullmatch(r"(\d+(?:\.\d+)?)\s*(ns|µs|μs|us|ms|s|min|h|d)", x.strip())
        if not m or (unit and unit != m[2]) or not previous < float(m[1]) < math.inf:
            return None
        for cell in counts:
            tag, value = parse_cell(cell)
            if tag != "numeric" or value < 0 or not value.is_integer():
                return None
        previous, unit = float(m[1]), m[2]
        body.append([m[1], *counts])
    return head, body, numbers[2:], (unit, title)


def interval_profiles(table, numbers, merges):
    """不同宽度的分箱作有序标签。原值与降幅分图，其他段须能按分箱复核为相同降幅或其差值。"""
    if not 5 <= len(table) <= 60 or not 4 <= len(table[0]) <= 49 or not 1 <= len(merges) <= 6:
        return None
    titles = [i for i, r in enumerate(table) if r[1].strip() and not any(r[:1] + r[2:])]
    if (
        not titles
        or titles[0] > 1
        or titles[0] == 1
        and (any(table[0][1:]) or parse_cell(table[0][0])[0] != "text")
    ):
        return None
    axis = table[titles[0]][1].strip()
    size = next((b for n, a, b in merges if n == numbers[titles[0]] and a == 1), 0)
    if not 3 <= size <= 24 or len(titles) != len(merges) or not re.search(r"[^\W\d_]", axis):
        return None

    def edges(cells):
        out = []
        for s in cells:
            m = re.fullmatch(r"(\d+(?:\.\d+)?)\s*[-–]\s*(\d+(?:\.\d+)?)", s.strip())
            if (
                not m
                or not float(m[1]) < float(m[2]) < math.inf
                or out
                and out[-1][1] != float(m[1])
            ):
                return None
            out.append((float(m[1]), float(m[2])))
        return out

    def same(x, y):
        return all(math.isclose(a, b, rel_tol=1e-7, abs_tol=1e-9) for a, b in zip(x, y))

    # 只有校验通过才用随后重复印出的降幅证明缺表头的原值段沿用同一套分箱。
    labels = []
    raw, reductions, changes, copies = [], [], [], []
    missing = False
    for i, end in zip(titles, [*titles[1:], len(table)]):
        width = next((b for n, a, b in merges if n == numbers[i] and a == 1), 0)
        if table[i][1].strip() != axis or width not in (size, 2 * size) or i + 1 >= end:
            return None
        stride = width // size
        start = i + 1
        if not table[start][0].strip():
            bins = [c.strip() for c in table[start][1:] if c.strip()]
            if (
                len(bins) != size
                or bins != [c.strip() for c in table[start][1 : width + 1 : stride]]
                or not edges(bins)
            ):
                return None
            if labels and edges(labels) != edges(bins):
                return None
            labels = labels or bins
            start += 1
        elif not labels or stride != 1:
            return None
        else:
            missing = True
        rows = []
        for row in table[start:end]:
            name = row[0].strip()
            cells = [c for c in row[1 : width + 1] if c.strip()]
            if not name or " · " in name or any(row[width + 1 :]) or len(cells) != size:
                return None
            if not any(row[1 + j : width + 1 : stride] == cells for j in range(stride)):
                return None
            parsed = [parse_cell(c) for c in cells]
            if any(k != "numeric" or abs(x) > 1e120 for k, x in parsed):
                return None
            rows.append((name, cells, [x for _, x in parsed]))
        if not rows:
            return None
        if stride == 1:
            # 相邻的 before / after 必须除这两个词之外完全同名，且每一对都有唯一吻合的百分比降幅。
            pairs = len(rows) // 3
            if not 1 <= pairs <= 4 or len(rows) != 3 * pairs:
                return None
            pending = rows[2 * pairs :]
            if not all(re.search(r"(?i)%\s*reduction\b", name) for name, _, _ in pending):
                return None
            for k in range(0, 2 * pairs, 2):
                x, _, xs = rows[k]
                y, _, ys = rows[k + 1]
                if (
                    x == y
                    or re.sub(r"(?i)\bbefore\b", "after", x.casefold()) != y.casefold()
                    or min(xs) <= 0
                    or min(ys) < 0
                ):
                    return None
                diff = [(a - b) / a * 100 for a, b in zip(xs, ys)]
                found = [r for r in pending if same(r[2], diff)]
                if len(found) != 1:
                    return None
                reductions.extend(found)
                pending.remove(found[0])
            raw.append(rows[: 2 * pairs])
        else:
            previous = None
            for r in rows:
                if re.search(r"(?i)incremental\s*%", r[0]):
                    if previous is None or not any(
                        same(v, [x + y for x, y in zip(r[2], previous)]) for _, _, v in reductions
                    ):
                        return None
                    changes.append(r)
                    previous = None
                elif any(same(v, r[2]) for _, _, v in reductions):
                    copies.append(r[2])
                    previous = r[2]
                else:
                    return None
    if not raw or missing and not all(any(same(v, w) for w in copies) for _, _, v in reductions):
        return None
    groups = [(f"Readings {i + 1}", g) for i, g in enumerate(raw)]
    groups.append(("Reduction (%)", reductions))
    if changes:
        groups.append(("Change (percentage points)", changes))
    if len(groups) > 4 or any(len(g) > 8 for _, g in groups):
        return None
    header = ["Bin", axis] + [title + " · " + name for title, g in groups for name, _, _ in g]
    if len(set(header)) != len(header):
        return None
    body = [
        [str(i + 1), s, *[v[i] for _, g in groups for _, v, _ in g]] for i, s in enumerate(labels)
    ]
    return header, body, [numbers[titles[0] + 1]] * size, tuple(title for title, _ in groups)


def picked_cells(numbers, table, merges, region):
    """空行留在区域外。父进程和脚本先按 Excel 坐标裁，再应用块内的表头。"""
    kept = [
        (n, r) for n, r in zip(*region_cells(numbers, table, region)) if any(c.strip() for c in r)
    ]
    return [r for _, r in kept], [n for n, _ in kept], clip_merges(merges, region)


def treatment_means(table, numbers):
    """农学试验的处理均值报告。多个指标要有相同样本量和处理，并与每段的字母分组表按名字交叉核对。"""
    if not 4 <= len(table) <= 300 or len(table[0]) != 8:
        return None
    heads = [
        i
        for i, r in enumerate(table)
        if [v.strip().lower() for v in r[2:]] == ["std", "r", "lcl", "ucl", "min", "max"]
    ]
    if not 1 <= len(heads) <= 4:
        return None
    header = ["Treatment"]
    data = {}
    origins = []
    titles = []
    counts = {}
    consumed = set()
    for i, end in zip(heads, [*heads[1:], len(table)]):
        title = table[i][1].strip()
        if (
            table[i][0].strip().lower() not in ("", "treatment")
            or parse_cell(title)[0] != "text"
            or title in header
            or " · " in title
            or len(title) > 64
        ):
            return None
        local = {}
        j = i + 1
        while j < end and all(cell.strip() for cell in table[j]):
            name = table[j][0].strip()
            parsed = [parse_cell(c) for c in table[j][1:]]
            if (
                name in local
                or summary_label(name)
                or parse_cell(name)[0] != "text"
                or any(kind != "numeric" for kind, _ in parsed)
            ):
                return None
            mean, sd, n, low, high, lo, hi = [v for _, v in parsed]
            if (
                sd < 0
                or not n.is_integer()
                or n < 2
                or not (low <= mean <= high and lo <= mean <= hi)
            ):
                return None
            if titles and counts.get(name) != n:
                return None
            if not titles:
                origins.append(numbers[j])
                counts[name] = n
                data[name] = [name]
            local[name] = mean
            data[name].extend(table[j][1:])
            consumed.add(j)
            j += 1
        if not 3 <= len(local) <= 24 or local.keys() != counts.keys():
            return None
        # 分组字母是检验结果，不是观测。核对重排后的均值，但不把相同字母翻译成显著性声明。
        groups = [
            k
            for k in range(j, end)
            if table[k][1].strip() == title and table[k][2].strip().lower() == "groups"
        ]
        if len(groups) != 1:
            if groups or len(heads) > 1:
                return None
        else:
            start = groups[0] + 1
            if start + len(local) > end:
                return None
            remaining = local.copy()
            for k in range(start, start + len(local)):
                key, cell, letters, *tail = table[k]
                kind, value = parse_cell(cell)
                if (
                    any(tail)
                    or not re.fullmatch(r"[a-zA-Z]+", letters.strip())
                    or kind != "numeric"
                    or remaining.pop(key.strip(), None) != value
                ):
                    return None
                consumed.add(k)
        titles.append(title)
        header.extend([title, *(title + " · " + v.strip() for v in table[i][2:])])
    # 只容许附带的单行报告文字和表头，不略过其它数字或另一份实验。
    if any(
        any(parse_cell(c)[0] == "numeric" for c in row)
        for i, row in enumerate(table)
        if i not in consumed
    ):
        return None
    if len(set(header)) != len(header):
        return None
    return header, list(data.values()), origins, tuple(titles)


def reported_means(table, numbers):
    """报告格里的 n, mean ± SD/SEM。n 是样本量，不能展开成 n 个相等的点。"""
    if not 4 <= len(table) <= 26 or not 2 <= len(table[0]) <= 5:
        return None
    h = int(bool(table[0][0].strip()) and not any(table[0][1:]))
    labels = []
    for value in table[h][1:]:
        match = re.fullmatch(r"(?i)statistical results(?:\s*\(([^()]+)\))?", value.strip())
        if not match:
            return None
        labels.append(match[1] or "")
    if len(set(labels)) != len(labels) or len(table) - h < 4:
        return None
    tag = None
    unit = ""
    body = []
    groups = set()
    number = r"([-+]?\d+(?:\.\d+)?(?:[Ee][+-]?\d+)?)"
    for k, row in enumerate(table[h + 1 :]):
        m = re.fullmatch(
            r"(?i)(.+?)\s*\((?:total number|n)\s*,\s*mean\s*±\s*(SD|SEM)\)", row[0].strip()
        )
        if not m or m[1] in groups or (tag and tag != m[2].upper()):
            return None
        tag = m[2].upper()
        groups.add(m[1])
        cells = []
        count = None
        for text in row[1:]:
            v = re.fullmatch(
                r"([1-9]\d{0,8})\s*,\s*" + number + r"\s*±\s*" + number + r"\s*(/?[a-zA-Zµμ]+|%)?",
                text.strip(),
            )
            if (
                not v
                or (count and v[1] != count)
                or not (abs(float(v[2])) < 1e140 and 0 <= float(v[3]) < 1e140)
            ):
                return None
            count = v[1]
            # 同一表中单位只能一致、或首行写明后省略。残缺的斜线不能猜成任意单位。
            suffix = v[4] or ""
            if suffix and (k or cells) and suffix != unit:
                return None
            if not k and not cells:
                unit = suffix
            if not k and suffix != unit:
                return None
            cells.extend([v[2], v[3]])
        body.append([f"{m[1]} (n = {count})", count, *cells])
    header = ["Group", "n"]
    titles = []
    for label in labels:
        title = (label or "Mean") + (f" ({unit})" if unit else "")
        if " · " in title or title in header:
            return None
        titles.append(title)
        header.extend([title, title + " · " + tag])
    return header, body, numbers[h + 1 :], tuple(titles)


def validation_runs(table, numbers, merges):
    """同一量的实测与仿真共用一列坐标。匿名误差只有一列，归属是待核对的读法，不推断 SD 或 SEM。"""
    if not 5 <= len(table) <= 5002 or len(table[0]) != 4:
        return None
    if list(merges) not in ([(numbers[0], 1, 2)], [(numbers[0], 1, 3)]):
        return None
    x, y, *extra = (c.strip() for c in table[0])
    empty, observed, model, error = (c.strip() for c in table[1])
    if (
        not x
        or not y
        or any(extra)
        or empty
        or len({x, y, error, "Series"}) != 4
        or observed.casefold() not in ("experiment", "experimental", "measured", "observed", "test")
        or model.casefold() not in ("simulation", "simulated", "theory", "theoretical")
        or error.casefold() not in ("error bar", "error bars")
    ):
        return None
    body = []
    previous = -math.inf
    for r in table[2:]:
        cells = [parse_cell(c) for c in r]
        if any(k != "numeric" for k, _ in cells) or cells[0][1] <= previous or cells[-1][1] < 0:
            return None
        previous = cells[0][1]
        body.append([r[0], r[1], r[3], observed])
    body.extend([r[0], r[2], "", model] for r in table[2:])
    return [x, y, error, "Series"], body, [*numbers[2:], *numbers[2:]], (observed, model)


def timed_samples(table, numbers, merges, source_merges, region):
    """选中一项指标及其两个时间点的观测列。标题的合并范围必须和选择完全重合，不能由行号推断配对。"""
    if len(table) < 5 or len(table[0]) != 2 or len(merges) != 1:
        return None
    first, head, *body = table
    name = first[0].strip()
    col = _region_column(re.match("[A-Z]+", region)[0])
    if (
        merges[0] != (numbers[0], 0, 1)
        or (numbers[0], col, col + 1) not in source_merges
        or numbers[-1] - numbers[0] + 1 != len(numbers)
        or parse_cell(name)[0] != "text"
        or first[1].strip()
        or len(name) > 100
        or any(parse_cell(c)[0] != "numeric" for r in body for c in r)
    ):
        return None
    header = [v.strip() for v in head]
    return "visits", header, body, numbers[2:], (name, *header)


def sample_totals(rows):
    """只有均值、样本标准差和标准误的三行，各列没有表头。均值那一行不是列名。"""
    if len(rows) != 3 or not 3 <= len(rows[0]) <= 13:
        return False
    names = [re.sub(r"[.\s]", "", row[0]).casefold() for row in rows if row]
    return (
        len(names) == 3
        and names[0] in ("mean", "average")
        and names[1] in ("sd", "stddeviation", "standarddeviation")
        and names[2] in ("sem", "stderrorofmean", "standarderrorofthemean")
        and all(
            len(row) == len(rows[0]) and all(parse_cell(v)[0] == "numeric" for v in row[1:])
            for row in rows
        )
    )


def sample_columns(table, numbers, merges):
    """跨栏量名、空出的行名栏和各组原值。范围若包含后面的三行统计量，就按列复算。"""
    if not 5 <= len(table) <= 1000 or not 3 <= len(table[0]) <= 14:
        return None
    width = len(table[0])
    if (
        any(len(r) != width for r in table)
        or list(merges) != [(numbers[0], 0, width - 1)]
        or any(v.strip() for v in table[0][1:])
    ):
        return None
    title = table[0][0].strip()
    if len(title) > 128 or not re.fullmatch(r".+\s+[（(][^()（）]{1,40}[)）]", title):
        return None
    j = next((i for i, v in enumerate(table[1]) if v.strip()), 0)
    if j not in (1, 2) or not 2 <= width - j <= 12:
        return None
    cols = [v.strip() for v in table[1][j:]]
    if len(set(cols)) != len(cols) or any(
        not v or len(v) > 60 or parse_cell(v)[0] != "text" for v in cols
    ):
        return None
    footer = [row[j - 1 :] for row in table[-3:]]
    reported = sample_totals(footer)
    end = len(table) - 3 if reported else len(table)
    if (
        end < 5
        or numbers[end - 1] - numbers[0] != end - 1
        or any(v.strip() for row in table[2:end] for v in row[:j])
        or reported
        and (
            numbers[end] - numbers[end - 1] not in (1, 2)
            or numbers[-1] - numbers[end] != 2
            or any(v.strip() for row in table[end:] for v in row[: j - 1])
        )
    ):
        return None
    body = [row[j:] for row in table[2:end]]
    for i in range(len(cols)):
        cells = [row[i] for row in body]
        n = sum(bool(c.strip()) for c in cells)
        if n < 2 or any(parse_cell(c)[0] != "numeric" for c in cells[:n]):
            return None
        if reported and not checked_stats(cells, [r[i + 1] for r in footer], ("mean", "sd", "sem")):
            return None
    # 列名也写进读法，重读时再核对；不能用一列新变量替代原先的一组样本。
    return cols, body, numbers[2:end], (title, "summary" if reported else "raw", *cols)


def captioned_groups(table, numbers, *, selected=False):
    """两列平行样本，下方仅有一个指标代号。左列为逐项归一到 1 的参照；不能把常数列当自变量，或用尾注凑一项观测。"""
    if not 4 <= len(table) <= 102 or len(table[0]) not in (2, 3):
        return None
    if len(table) != len(numbers) or any(len(row) != len(table[0]) for row in table):
        return None
    start = 0
    heading = [v.strip() for v in table[0] if v.strip()]
    if len(heading) == 1 and re.fullmatch(r"(?i)fig(?:ure)?\.?\s*[a-z]?\d+\w*", heading[0]):
        start = 1
    if len(table[0]) == 3 and (
        not re.fullmatch(r"[A-Z]", table[start][0].strip())
        or any(r[0].strip() for r in table[start + 1 :])
    ):
        return None
    names = [v.strip() for v in table[start][-2:]]
    caption = table[-1][-1].strip()
    if table[-1][-2].strip() or not re.fullmatch(
        r"[A-Za-z][A-Za-z_-]{0,20}\d{1,4}[A-Za-z]?", caption
    ):
        return None
    if (
        len(set(names)) != 2
        or caption in names
        or not all(re.fullmatch(r"[A-Za-z][\w+-]{0,24}", v) for v in names)
    ):
        return None
    if any(a + 1 != b for a, b in zip(numbers, numbers[1:-1])):
        return None
    body = [r[-2:] for r in table[start + 1 : -1]]
    # 并排面板的尾注常在同一行。短的那块允许只在指标前空一两行，且只对明确框进来的完整两组生效。
    gap = numbers[-1] - numbers[-2]
    if gap != 1 and (
        not selected
        or gap not in (2, 3)
        or any(not left.strip() for left, _ in body)
        or not re.fullmatch(r"[A-Za-z][A-Za-z_-]{1,20}\d{1,4}[A-Za-z]?", caption)
        or re.fullmatch(
            r"(?:note|fig|figure|table|page|group|panel|sample|test|set|row|col|run|rep|data|block)[_-]?\d+[a-z]?",
            caption,
            re.I,
        )
        or any(re.fullmatch(r"time|date|year|id|index|dose|x|y", v, re.I) for v in names)
    ):
        return None
    n = sum(bool(left.strip()) for left, _ in body)
    if n < 2 or any(parse_cell(left) != ("numeric", 1) for left, _ in body[:n]):
        return None
    if any(parse_cell(right)[0] != "numeric" for _, right in body):
        return None
    return names, body, numbers[start + 1 : -1], (caption,)


def kinetic_sections(table, numbers):
    """固定初始浓度的动力学表，按各段自己的时间、平衡量和列出的三个变换核对。只画表中现有值，不反推缺测或动力学参数。"""
    if not 5 <= len(table) <= 5000 or not 7 <= len(table[0]) <= 14:
        return None
    names = [v.strip() for v in table[0]]
    if any(len(row) != len(names) for row in table) or not all(names) or "Series" in names:
        return None
    key = [re.sub(r"[ _]", "", v.casefold()).replace("−", "-").replace("₀", "0") for v in names]
    if (
        not re.fullmatch(r"(?:t|time)(?:\([a-z]+\))?", key[0])
        or key[1] != "c0"
        or len(set(key)) != len(key)
    ):
        return None
    required = ["qt", "qe", "log(qe-qt)", "t/qt"]
    roots = [i for i, v in enumerate(key) if v in {"sqrt(t)", "t^0.5", "√t"}]
    if not all(v in key for v in required) or len(roots) != 1:
        return None
    indexes = [key.index(v) for v in required] + roots
    qt, _, log, ratio, root = [names[i] for i in indexes]
    starts = [i for i, row in enumerate(table) if row == table[0]]
    if len(starts) > 6:
        return None
    body, origins, labels = [], [], []
    limits = set()
    for start, stop in zip(starts, [*starts[1:], len(table)]):
        series = table[start + 1 : stop]
        group = {r[1].strip() for r in series if r[1].strip()}
        if len(series) < 4 or len(group) != 1:
            return None
        level = group.pop()
        tag, limit = parse_cell(level)
        if tag != "numeric" or limit <= 0 or limit in limits:
            return None
        limits.add(limit)
        label = f"{names[1]} = {level}"
        labels.append(label)
        last = -1
        equilibrium = None
        for row in series:
            kind, t = parse_cell(row[0])
            if kind != "numeric" or not 0 <= t < 1e140 or t <= last:
                return None
            last = t
            if t == 0 and not any(row[i].strip() for i in indexes):
                continue
            parsed = [parse_cell(row[i]) for i in indexes]
            if not row[1].strip() or not all(k == "numeric" and abs(v) < 1e140 for k, v in parsed):
                return None
            q, e, log_value, ratio_value, root_value = [v for _, v in parsed]
            if not 0 < q < e or equilibrium not in (None, e):
                return None
            equilibrium = e
            expected = [math.log10(e - q), t / q, math.sqrt(t)]
            if any(
                not math.isclose(a, b, rel_tol=1e-6, abs_tol=1e-9)
                for a, b in zip(expected, (log_value, ratio_value, root_value))
            ):
                return None
        body.extend([*row, label] if len(starts) > 1 else row for row in series)
        origins.extend(numbers[start + 1 : stop])
    if len(starts) > 1:
        names.append("Series")
    return names, body, origins, (log, ratio, root, qt, *labels)


def sample_profiles(table, numbers):
    """样品号、坐标和多对独立的量及其不确定度。单位行逐对一致，空行划开的每一段坐标各自递增。"""
    width = len(table[0])
    if not (6 <= width <= 12 and width % 2 == 0 and 6 <= len(table) <= 10002):
        return None
    if any(len(r) != width for r in table):
        return None
    head = [v.strip() for v in table[0]]
    units = [u.strip() for u in table[1]]
    if not re.fullmatch(r"(?i)(sample(?:[ _-].+)?|样品.*|样本.*)", head[0]):
        return None
    if len(set(head)) != width or not all(head) or units[0] or not all(units[1:]):
        return None
    for j in range(2, width, 2):
        if units[j] != units[j + 1] or not re.fullmatch(
            re.escape(head[j]) + r"[-_ ]+(uncertainty|error|sd|sem)", head[j + 1], re.I
        ):
            return None
    if any(parse_cell(u)[0] != "text" or len(u) > 24 for u in units[1:]):
        return None
    ids = [row[0].strip() for row in table[2:]]
    if not all(ids) or len(set(ids)) != len(ids):
        return None
    starts = [2] + [i for i in range(3, len(table)) if numbers[i] != numbers[i - 1] + 1]
    if len(starts) > 6 or "Block" in head or numbers[2] != numbers[0] + 2:
        return None
    body = []
    for a, b in zip(starts, [*starts[1:], len(table)]):
        last = None
        counts = [0] * (width // 2 - 1)
        label = [f"Rows {numbers[a]}–{numbers[b - 1]}"] if len(starts) > 1 else []
        for row in table[a:b]:
            tag, coord = parse_cell(row[1])
            if tag != "numeric" or (last is not None and coord <= last):
                return None
            last = coord
            for k, j in enumerate(range(2, width, 2)):
                if not row[j].strip() and not row[j + 1].strip():
                    continue
                kind, _ = parse_cell(row[j])
                error, length = parse_cell(row[j + 1])
                if kind != "numeric" or error != "numeric" or length < 0:
                    return None
                counts[k] += 1
            body.append([*row, *label])
        if min(counts) < 3:
            return None
    if len(starts) > 1:
        head.append("Block")
    return head, body, numbers[2:], tuple(units)


def cited_pairs(table, numbers):
    """同一标题和单位行下、多篇文献各给一批站点观测。换文献清空地区，纯说明行和缺测行分开。"""
    if not 12 <= len(table) <= 5000 or len(table[0]) not in (3, 4) or len(numbers) != len(table):
        return None
    width = len(table[0])
    if (
        any(len(r) != width for r in table)
        or numbers[1] - numbers[0] > 2
        or numbers[3] - numbers[1] != 2
        or any(not 1 <= b - a <= 4 for a, b in zip(numbers, numbers[1:]))
    ):
        return None
    title = table[0][0].strip()
    header = [c.strip() for c in table[2]]
    units = [v.strip() for v in table[3][-2:]]
    if (
        not title
        or len(title) > 100
        or parse_cell(title)[0] != "text"
        or any(table[0][1:])
        or not re.fullmatch(r"(?:core|site|station|sample)(?:[ _](?:id|name))?", header[-3], re.I)
        or width == 4
        and header[0].casefold() not in ("species", "taxon", "type", "material")
        or len({v.casefold() for v in [*header, "Source", "Area"]}) != width + 2
        or any(not v or len(v) > 80 or parse_cell(v)[0] != "text" for v in header)
        or any(
            re.search(
                r"(?i)(?:^|[\W_])(?:se|sd|sem|std|error|id|ci|p|n|time|date|uncertainty)(?:[\W_]|$)|[()（）]|\s\[",
                v,
            )
            for v in header[-2:]
        )
        or any("[" in v and not re.fullmatch(r"[Δ∆]?\[[^\[\]]+\]", v) for v in header[-2:])
        or any(not re.fullmatch(r"[a-zA-Zµμ]{1,9}/[a-zA-Zµμ]{1,9}", v) for v in units)
        or any(table[3][:-3])
    ):
        return None

    def citation(row):
        text = row[0].strip()
        if len(text) > 250 or any(row[1:]):
            return None
        m = re.fullmatch(
            r"([^()]{2,64}\s+(?:19|20)\d\d[a-z]?)\s*\((?:https?://(?:dx\.)?doi\.org/|doi:\s*)10\.\d{4,9}/[^\s]+\)",
            text,
            re.I,
        )
        return m[1] if m else None

    def area(text):
        return len(text) <= 65 and re.fullmatch(
            r"[^\d]+ (?:Ocean|Sea|Gulf|Bay|Lake|Basin)", text, re.I
        )

    label = citation(table[1])
    location = table[3][-3].strip()
    if not label or location and not area(location):
        return None
    sources = [table[1][0].strip()]
    counts = {label: 0}
    observed_codes = set()
    empty_codes = set()
    origin = []
    body = []
    for n, row in zip(numbers[4:], table[4:]):
        if source := citation(row):
            if not body or not counts[label] or source in counts or len(counts) >= 8:
                return None
            sources.append(row[0].strip())
            counts[source] = 0
            label, location = source, ""
            continue
        station, x, y = [v.strip() for v in row[-3:]]
        if not station or len(station) > 100 or station.startswith("#"):
            return None
        if not x and not y and not any(row[:-3]) and area(station):
            location = station
            continue
        if width == 4 and (
            not row[0].strip() or len(row[0]) > 120 or parse_cell(row[0])[0] != "text"
        ):
            return None
        if any(value and parse_cell(value)[0] != "numeric" for value in (x, y)):
            return None
        # 只有站点号的行可能也是下一张表的标题。只有同一篇来源确有同类站号时才留作缺测行。
        code = re.fullmatch(r"([A-Za-z]+)[-_ ]?\d[\w.-]*", station)
        if not x and not y:
            if not code:
                return None
            empty_codes.add((label, code[1]))
        elif code:
            observed_codes.add((label, code[1]))
        body.append([*row, label, location])
        origin.append(n)
        counts[label] += int(bool(x and y))
    if len(counts) < 2 or min(counts.values()) < 3 or not empty_codes <= observed_codes:
        return None
    return [*header, "Source", "Area"], body, origin, (title, *units, *header, *sources)


def station_profiles(table, numbers):
    """同一站位有固定经纬度和水深，另一列才是各次测量的深度。只处理各列角色和观测次序都能确证的选区。"""
    if not 13 <= len(table) <= 10000 or any(len(row) != 6 for row in table):
        return None
    start = int(sum(bool(c.strip()) for c in table[0]) == 1)
    header = [c.strip() for c in table[start]]
    if (
        len(set(header)) != 6
        or any(len(c) > 100 or parse_cell(c)[0] != "text" for c in header)
        or numbers[-1] - numbers[start] != len(table) - 1 - start
    ):
        return None
    positions = []
    for pattern in (
        r"(?:core|station|site|borehole)(?:[ _](?:id|name))?",
        r"lat(?:itude)?(?:,?\s+decimal|\s*\(°\))?",
        r"lon(?:gitude)?(?:,?\s+decimal|\s*\(°\))?",
        r"water depth\s*\((?-i:m|cm|mm)\)",
        r"(?:sediment|sample|sampling|core) depth\s*\((?-i:m|cm|mm)\)",
    ):
        hits = [j for j, c in enumerate(header) if re.fullmatch(pattern, c, re.I)]
        if len(hits) != 1:
            return None
        positions.append(hits[0])
    key, lat, lon, water, depth = positions
    (y,) = set(range(6)) - set(positions)
    if re.search(
        r"(?i)(?:^|[\W_])(?:se|sd|sem|stdev|std|error|ci|uncertainty|id|date|time|timestamp)(?:$|[\W_])",
        header[y],
    ):
        return None
    stations = {}
    rows = []
    count = 0
    for row in table[start + 1 :]:
        name = row[key].strip()
        coords = [parse_cell(row[j]) for j in (lat, lon, water, depth)]
        if (
            parse_cell(name)[0] != "text"
            or len(name) > 100
            or any(k != "numeric" for k, v in coords)
        ):
            return None
        a, b, h, d = (v for k, v in coords)
        if abs(a) > 90 or abs(b) > 180 or h <= 0 or d < 0:
            return None
        # 经纬度按百分之一度核对，画图仍保留原始精度。站内深度必须递增。
        site = (round(a, 2), round(b, 2), h)
        previous, last, n = stations.get(name, (site, -1, 0))
        if site != previous or d <= last:
            return None
        stations[name] = (site, d, n + 1)
        point = list(row)
        if row[y].strip() == "#REF!":
            point[y] = ""
        elif parse_cell(row[y])[0] == "numeric":
            count += 1
        else:
            return None
        rows.append(point)
    if (
        not 3 <= len(stations) <= 200
        or sum(n >= 3 for _, _, n in stations.values()) * 5 < len(stations) * 4
        or count < 12
        or count * 10 < len(rows) * 9
    ):
        return None
    return (
        header,
        rows,
        numbers[start + 1 :],
        tuple(header[j] for j in (key, water, depth, y, lat, lon)),
    )


def depth_profile(table, numbers):
    """深度剖面。站点说明与列名分开，水样参照没有数值深度，ND 处保留原行和断点。"""
    if not 4 <= len(table) <= 5000 or len(table[0]) != 2 or any(len(r) != 2 for r in table):
        return None
    start = 0
    site = ""
    if not table[0][1].strip() and len(table) >= 7:
        # 一行站名、两对「说明项：值」。导出时重核站点，不把具体位置写进画图脚本。
        if (
            parse_cell(table[0][0])[0] != "text"
            or not all(a.strip().endswith((":", "：")) and b.strip() for a, b in table[1:3])
            or numbers[3] - numbers[0] != 3
        ):
            return None
        import hashlib

        start = 3
        site = hashlib.sha256(repr(table[:start]).encode("utf8")).hexdigest()
    x, y = [c.strip() for c in table[start]]
    ns = numbers[start + 1 :]
    if (
        len(x) > 80
        or len(y) > 80
        or not re.fullmatch(r"(?i:(?:[a-z -]+ )?depth)\s*\((?:m|cm|mm|[µμu]m)\)", x)
        or parse_cell(y)[0] != "text"
        or y.casefold() == x.casefold()
        or re.fullmatch(r"(?i:se|sem|sd|std|error|uncertainty|id|n|p[- ]?value)", y)
        or ns[0] - numbers[start] not in (1, 2)
        or ns[-1] - ns[0] + 1 != len(ns)
    ):
        return None
    body = []
    reference = ""
    quantified = 0
    last = None
    missing = False
    for position, reading in table[start + 1 :]:
        kind, value = parse_cell(position)
        if kind != "numeric":
            label = position.strip()
            if (
                last is not None
                or len(body) >= 2
                or (reference and reference != label)
                or not re.fullmatch(r"(?i)(?:bottom|surface|overlying) water", label)
                or parse_cell(reading)[0] != "numeric"
            ):
                return None
            reference = label
            body.append(["", reading])
            continue
        if value < 0 or (last is not None and value <= last):
            return None
        last = value
        if reading.strip() == "ND":
            missing = True
            body.append([position, ""])
        elif parse_cell(reading)[0] == "numeric":
            quantified += 1
            body.append([position, reading])
        else:
            return None
    if quantified < 3 or not (site or reference or missing):
        return None
    return [x, y], body, ns, (x, y, site, reference, "ND" if missing else "")


def interleaved_series(table, numbers, col0):
    """同一时间列，两个量各占连续两三列，观测时刻严格交错。空标题只标原列号，不解释为重复或误差。"""
    if (
        not 9 <= len(table) <= 5001
        or len(table) != len(numbers)
        or not 5 <= len(table[0]) <= 7
        or col0 < 0
        or any(b != a + 1 for a, b in zip(numbers, numbers[1:]))
        or any(len(row) != len(table[0]) for row in table)
    ):
        return None
    names = [v.strip() for v in table[0]]
    time = names[0]
    if not re.fullmatch(
        r"time(?:\s+(?:ms|s|sec|min|h|hr|hours?|days?)|\s*\((?:ms|s|sec|min|h|hr|hours?|days?)\))",
        time,
        re.I,
    ):
        return None
    starts = [j for j in range(1, len(names)) if names[j]]
    if len(starts) != 2 or starts[0] != 1:
        return None
    mid = starts[1]
    if mid - 1 not in (2, 3) or len(names) - mid not in (2, 3):
        return None
    first, second = labels = [names[j] for j in starts]
    if first.casefold() == second.casefold() or any(
        len(c) > 60
        or not c.isprintable()
        or " · " in c
        or parse_cell(c)[0] != "text"
        or not re.search(r"[A-Za-z\u4e00-\u9fff]", c)
        or re.search(
            r"(?i)(?:^|[\W_])(?:time|date|id|index|n|p|mean|median|avg|std|stdev|sd|se|sem|ci|cv|error|err|fit|fitted|model|lower|upper|min|max)(?:$|[\W_])|[±%]|均值|误差|拟合|置信",
            c,
        )
        for c in labels
    ):
        return None
    values = [set() for _ in names]
    counts = [0, 0]
    switches = 0
    previous = last = None
    for row in table[1:]:
        cells = [c.strip() for c in row]
        if any(isinstance(c, NumberCell) or "%" in c for c in cells):
            return None
        kind, t = parse_cell(cells[0])
        if kind != "numeric" or (last is not None and t <= last):
            return None
        last = t
        group = 0 if cells[1] else 1
        counts[group] += 1
        if previous is not None and previous != group:
            switches += 1
        previous = group
        for j, c in enumerate(cells[1:], 1):
            if (j < mid) == (group == 0):
                mode, v = parse_cell(c)
                if mode != "numeric":
                    return None
                values[j].add(v)
            elif c:
                return None
    if min(counts) < 4 or switches < 4 or any(len(v) < 2 for v in values[1:]):
        return None
    columns = [time] + [
        f"{first if j < mid else second} · {col_letter(col0 + j)}" for j in range(1, len(names))
    ]
    return columns, table[1:], numbers[1:], (first, second, *columns)


def sparse_series(table, numbers):
    """一项测量的两列各有采样点，共用位置和单位。只在这样的选区把双短横线视为空位。"""
    if (
        not 10 <= len(table) <= 5000
        or len(table[0]) != 3
        or numbers[-1] - numbers[0] + 1 != len(table)
        or any(len(row) != 3 for row in table)
    ):
        return None
    title, names, units, keys = ([c.strip() for c in row] for row in table[:4])
    if any((*title[1:], names[2], units[2], keys[0])):
        return None
    labels = [title[0], *names[:2], *keys[1:]]
    if (
        any(
            not c.isprintable() or len(c) > 64 or " · " in c or parse_cell(c)[0] != "text"
            for c in labels
        )
        or names[0].casefold() == names[1].casefold()
        or keys[1].casefold() == keys[2].casefold()
        or any(
            not re.fullmatch(r"[pnuµμmkMG]?(?:m|s|A|V|J|N|W|Pa|Hz|F|Ω|K|g|mol|T|C|H|L)", u)
            for u in units[:2]
        )
    ):
        return None
    # 统计量、界限和拟合列不能被当作另一条原始测量。
    special = r"(?i)(?:^|[\W_])(?:mean|median|avg|std|stdev|sd|se|sem|ci|cv|error|err|fit|fitted|model|lower|upper|min|max)(?:$|[\W_])"
    if any(re.search(special, k) or re.search(r"[±]|均值|误差|拟合|置信", k) for k in keys[1:]):
        return None
    body = []
    seen = [set(), set()]
    padding = False
    last = None
    for row in table[4:]:
        x, a, b = (c.strip() for c in row)
        if x == "--" and a in ("", "--") and b in ("", "--"):
            padding = True
            continue
        kind, v = parse_cell(x)
        if padding or kind != "numeric" or (last is not None and v <= last):
            return None
        last = v
        for j, c in enumerate((a, b)):
            if parse_cell(c)[0] == "numeric":
                seen[j].add(v)
            elif c not in ("", "--"):
                return None
        body.append([x, "" if a == "--" else a, "" if b == "--" else b])
    # 两列都有充足的自身观测、共同位置和独有位置。不能因一列零星缺失拆开普通误差表。
    first, second = seen
    if (
        min(len(first), len(second)) < 5
        or len(first & second) < 2
        or not first - second
        or not second - first
        or not all(any(row[j].strip() == "--" for row in table[4 : 4 + len(body)]) for j in (1, 2))
    ):
        return None
    xname, yname = (f"{n} ({u})" for n, u in zip(names[:2], units[:2]))
    header = [xname, *(yname + " · " + k for k in keys[1:])]
    return header, body, numbers[4 : 4 + len(body)], (title[0], xname, yname, *keys[1:])


def panel_reading(table, numbers, merges, *, selected=False, region=None):
    """已由用户确定的一个面板或一整页，共用同一套结构与数值检查。"""
    if not table or len(numbers) != len(table):
        return None
    if merges:
        if selected and (found := sample_columns(table, numbers, merges)):
            return ("sample_columns", *found)
        if (
            selected
            and len(table) >= 5
            and 3 <= len(table[0]) <= 48
            and all(len(r) == len(table[0]) for r in table)
        ):
            span = [(0, len(table[0]))]
            if len(table[0]) == 3:
                if found := paired_curves(table, numbers, merges, span):
                    return found
            elif found := parallel_sections(table, numbers, merges, span):
                return ("factors", *found)
        if found := validation_runs(table, numbers, merges):
            return ("validation", *found)
        if found := bin_counts(table, numbers, merges):
            return ("bin_counts", *found)
        if found := interval_profiles(table, numbers, merges):
            return ("intervals", *found)
    elif found := captioned_groups(table, numbers, selected=selected):
        return ("captioned", *found)
    elif found := kinetic_sections(table, numbers):
        return ("kinetic", *found)
    elif found := sample_profiles(table, numbers):
        return ("profiles", *found)
    elif found := treatment_means(table, numbers):
        return ("treatments", *found)
    elif found := reported_means(table, numbers):
        return ("reported", *found)
    elif selected and (found := cited_pairs(table, numbers)):
        return ("cited_pairs", *found)
    elif selected and (found := station_profiles(table, numbers)):
        return ("station_profiles", *found)
    elif selected and (found := depth_profile(table, numbers)):
        return ("depth_profile", *found)
    elif (
        selected
        and region
        and (
            found := interleaved_series(
                table, numbers, _region_column(re.match("[A-Z]+", region)[0])
            )
        )
    ):
        return ("interleaved", *found)
    elif selected and (found := sparse_series(table, numbers)):
        return ("sparse_series", *found)
    elif selected and (found := treatment_rows(table, numbers, selected=True)):
        mode = "one_treatment" if len({r[0] for r in found[1]}) == 1 else "treatment_rows"
        return (mode, *found)
    return None


def referenced_percentages(table, numbers):
    """固定时间的读数、逐行最大参考值、另列的百分比及其汇总。只使用表中已有的百分比，逐格验算后才把几段视作同一组实验。"""
    if len(table) < 9 or len(table) > 103 or len(table) % 2 != 1:
        return None
    n = (len(table) - 3) // 2
    header = [c.strip() for c in table[0]]
    start = next((j for j, name in enumerate(header) if name), None)
    if start is None or not 6 <= len(header) - start <= 27:
        return None
    ref = re.fullmatch(r"(?i)max(?:imum)?\s+(.+)", header[start])
    when = start + 2
    if not ref or header[start + 1] or not re.fullmatch(r"(?i)time(?:\s*\([^)]+\))?", header[when]):
        return None
    cols = header[when + 1 :]
    if len(set(cols)) != len(cols) or not all(c and parse_cell(c)[0] == "text" for c in cols):
        return None
    raw = table[1 : n + 1]
    derived = table[n + 1 : -2]
    if any(any(v.strip() for v in row[:start]) or row[start + 1].strip() for row in table):
        return None
    if any(row[start].strip() for row in table[n + 1 :]):
        return None
    if [r[when].strip().casefold() for r in table[-2:]] not in (
        ["average", "stdev"],
        ["mean", "sd"],
    ):
        return None
    stamps = [parse_date(row[when]) for row in derived]
    if None in stamps or len(set(stamps)) != n:
        return None
    time = raw[0][when].strip()
    if parse_cell(time)[0] != "numeric" or not all(r[when].strip() == time for r in raw):
        return None
    for row, percentages in zip(raw, derived):
        kind, limit = parse_cell(row[start])
        if kind != "numeric" or limit <= 1 or limit > 1e140:
            return None
        for cell, reported in zip(row[when + 1 :], percentages[when + 1 :]):
            tag, value = parse_cell(cell)
            scale, percent = parse_cell(reported)
            if tag != "numeric" or scale != "numeric" or abs(value) > 1e140:
                return None
            if not math.isclose(
                100 * (value - 1) / (limit - 1), percent, rel_tol=1e-7, abs_tol=1e-9
            ):
                return None
    for j in range(when + 1, len(header)):
        if not checked_stats([r[j] for r in derived], [r[j] for r in table[-2:]], ("mean", "sd")):
            return None
    axis = f"{ref[1]} (%) · {header[when]} = {time}"
    return cols, [r[when + 1 :] for r in derived], numbers[n + 1 : -2], (axis,)


def paired_clock_table(table, numbers):
    """两次已观测时点，另有两组不完整的时间窗。只作同一行内的差，不拿窗的端点代替事件时刻。"""
    if not 5 <= len(table) <= 20000 or len(table[0]) != 7:
        return None
    head = [h.strip() for h in table[0]]
    if head[0].casefold() not in {"source", "dataset", "cohort", "study", "site"}:
        return None
    if not re.fullmatch(r"(?i)t(?:ime)?[_ ]?[a-z]*1", head[1]) or head[2] != head[1][:-1] + "2":
        return None
    window = re.fullmatch(r"(?i)(t(?:ime)?[_ ]?[a-z]+)1([,._ ]+)L", head[3])
    if not window or window[1].casefold() == head[1][:-1].casefold():
        return None
    if [f"{window[1]}{i}{window[2]}{side}".casefold() for i in (1, 2) for side in "LR"] != [
        h.casefold() for h in head[3:]
    ]:
        return None
    title = f"Observed {head[2]} − {head[1]}"
    body = []
    complete = set()
    for row in table[1:]:
        if not row[0].strip():
            return None
        cells = [parse_cell(c) for c in row[1:]]
        if any(tag != "numeric" for tag, _ in cells[:2]) or any(
            tag == "text" for tag, _ in cells[2:]
        ):
            return None
        if any(tag == "numeric" and abs(x) > 1e140 for tag, x in cells):
            return None
        for j in (2, 4):
            (a, lo), (b, hi) = cells[j : j + 2]
            if a == b == "numeric":
                if lo > hi:
                    return None
                complete.add(j)
        body.append([*row, str(cells[1][1] - cells[0][1])])
    if len(complete) != 2:
        return None
    return [*head, title], body, numbers[1:], (title,)


def measured_sections(table, numbers, merges):
    """多段数据在整张表上取证；表头或区域已指定时不用。"""
    if (
        not table
        or len(table) != len(numbers)
        or not table[0]
        or any(len(r) != len(table[0]) for r in table)
    ):
        return None
    if found := panel_reading(table, numbers, merges):
        return found
    if spans := same_spans(table):
        if not merges and (found := replicate_panels(table, numbers, spans)):
            return ("replicates", *found)
        if found := paired_curves(table, numbers, merges, spans):
            return found
        if found := parallel_sections(table, numbers, merges, spans):
            return ("factors", *found)
    if merges:
        if found := followup_intervals(table, numbers, merges):
            return ("followup", *found)
        if found := repeated_panels(table, numbers, merges):
            return ("panels", *found)
        return None
    if found := referenced_percentages(table, numbers):
        return ("normalized", *found)
    if found := paired_clock_table(table, numbers):
        return ("elapsed", *found)
    if found := nested_replicates(table, numbers):
        return ("biological", *found)
    if found := recorded_runs(table, numbers):
        return ("runs", *found, ())
    if found := repeated_rows(table, numbers):
        return ("rows", *found)
    if found := treatment_rows(table, numbers):
        return ("treatment_rows", *found)
    return None


def _wide_sheet(book, info, keep_rows):
    """只借整理宽表的读取额度。原表摘要、v1、指定读法和工作簿中其它页的列数上限都不变。"""
    # 借用已经检查过的同一个 ZIP，只让自己的读法看到更多列。格子数、解压预算等限制仍由 read 在补齐前核对。
    wide = copy(book)
    wide.max_columns = xlsxread.WIDE_COLUMNS
    try:
        raw = wide.read(info.index, percent_cell=NumberCell)
    except xlsxread.XlsxError as exc:
        if exc.code != "data_too_wide":
            raise
        return _spatial_summary(wide, info, keep_rows)
    if raw and any(xlsxread._GRID_X.fullmatch(r[2]) for r in raw[:4] if len(r) > 2):
        return _spatial_summary(wide, info, keep_rows)
    if not raw or wide.merges:
        return None
    header = [h.strip() for h in raw[0]]
    rows = raw[1:]
    if not (spec := _survey_columns(header, rows)):
        return None
    return _frequency_summary(book, info, keep_rows, header, rows, spec)


def _spatial_summary(book, info, keep_rows):
    try:
        header, rows = book.read_spatial(info.index, percent_cell=NumberCell)
    except xlsxread.XlsxError as exc:
        if exc.code == "data_too_wide":
            return None
        raise
    s = _summarize(
        [header, *rows],
        path_name=book.name,
        sha256=book.raw_sha256,
        size=book.size,
        sheet=info.name,
        keep_rows=keep_rows,
        parse=parse_cell,
        fill_once=False,
    )
    return replace(s, kind="xlsx", spatial_grid=True)


def _frequency_summary(book, info, keep_rows, header, rows, spec, source_region=None):
    try:
        h, body = frequency_table((header, rows), spec)
    except ValueError:
        return None
    out = _summarize(
        [h, *body],
        path_name=book.name,
        sha256=book.raw_sha256,
        size=book.size,
        sheet=info.name,
        keep_rows=keep_rows,
        parse=parse_cell,
        fill_once=False,
    )
    # 本地预览使用 rows。文件夹 / 模型摘要只需要类型与计数，不带回答、组名或各组分母。
    for column in out.per_column.values():
        column.text.clear()
    return replace(
        out,
        kind="xlsx",
        frequency=spec,
        source_shape=(len(rows), len(header)),
        source_region=source_region,
    )


def _header_scripts(columns, rows, drop=()):
    """只记同一源列、能逐字对齐的一层。空列、跨列补过的标题和重名词片不借用别处的格式。"""
    result = {}
    if not rows:
        return result
    excluded = set(drop)
    indices = (j for j in range(len(rows[0])) if j not in excluded)
    for name, j in zip(columns, indices):
        parts = []
        for row in rows:
            if j >= len(row) or not (spans := getattr(row[j], "scripts", ())):
                continue
            raw = row[j]
            text = raw.strip()
            base = re.sub(r" \([A-Z]{1,3}\)$", "", name)
            if (
                not text
                or name.count(text) != 1
                or (text != name and text not in base.split(LAYER_SEP))
            ):
                continue
            lead = len(raw) - len(raw.lstrip())
            if any(a < lead or b > lead + len(text) for a, b, _ in spans):
                continue
            shift = name.index(text) - lead
            parts.extend((a + shift, b + shift, kind) for a, b, kind in spans)
        if parts:
            parts.sort()
            if all(b <= c for (_, b, _), (c, _, _) in zip(parts, parts[1:])):
                result[name] = tuple(parts)
    return result


def _summarize_book(
    book: xlsxread.XlsxBook,
    sheet: str | int | None,
    *,
    keep_rows: bool = True,
    parse=None,
    header_row: int | None = None,
    region: str | None = None,
) -> DataSummary:
    """XLSX 一张表的摘要。`region`：调用方点名的一块（见 `inspect_data_source`），只读它，不再自己认块。`header_row`（工作表里的行号，与文本表同一口径）给了 = 它之前的行是说明、不读。v2（`parse` 给了）且没指定行时：第一条非空行
    读不成表头（`data_header_invalid`）就用 `xlsx_header_guess` 找标题行后面的列名行（与文本表猜表头行同一套判据）；读不成就仍报原来的错。
    **真的跳过了行**才把行号记进摘要（`header_row` / `header_line`），其余（常态）两者都是 None，生成的脚本与此前逐字相同。v1（`parse` 没给）逐字不变。"""
    info = book.resolve(sheet)
    v2 = parse is not None
    try:
        table = book.read(info.index, percent_cell=NumberCell if v2 else None)
    except xlsxread.XlsxError as exc:
        if (
            exc.code == "data_too_wide"
            and v2
            and header_row is None
            and region is None
            and isinstance(book, xlsxread.XlsxBook)
            and book.max_columns == MAX_COLUMNS
            and (wide := _wide_sheet(book, info, keep_rows)) is not None
        ):
            return wide
        raise
    kind = getattr(book, "kind", "xlsx")
    numbers = getattr(book, "row_numbers", [])
    if kind == "xlsx":
        numbers = list(numbers)
    delimiter = getattr(book, "delimiter", None)

    def settled(header, body, named):
        # 文本表没有「百分比格式」，按整列写法认（与 `table_from_text` 同一个 `tag_columns`）；工作簿看列名与单位里写没写百分数
        if delimiter:
            return tag_columns(header, body, delimiter)
        return settle_percent_scale(body, named)

    def down_merges(region, drop=()):
        # 竖着的合并，列号改成从读进来的第一列数（只读一块、删掉了左边的空列时）
        c0 = _region_column(re.match(r"[A-Z]+", region)[0]) if region else 0
        first = c0 + next(i for i in range(len(drop) + 1) if i not in drop)
        return tuple((a, b, c - first) for a, b, c in getattr(book, "down_merges", ()))

    def layered(tbl, nums_all, found, region, picked=None):
        # 两三层表头 / 分隔列（ADR 0246）：表从第一层起；列名与删掉的列由 `xlsx_layers` 定，读表用运行时的 `layered_table`（脚本照抄同一组参数）
        first, depth, names, drop = found
        rows, nums = skip(tbl, nums_all, first)
        header, body = layered_table(rows, depth, names, drop)
        if delimiter:  # 工作簿的百分数格已在 `layered_table` 里定
            body = tag_columns(header, body, delimiter)
        header, body = split_interval_cells(header, body)
        # 用户指的是最下一层（`xlsx_layers` 的 `start`）：记下他指的那一行，拿它重读才是同一张表
        line = picked if picked in nums[1:depth] else first
        return replace(
            _summarize(
                [header, *body],
                row_numbers=[nums[depth - 1], *nums[depth:]],
                path_name=book.name,
                sha256=book.raw_sha256,
                size=book.size,
                sheet=info.name,
                keep_rows=keep_rows,
                parse=parse,
                max_columns=book.max_columns,
                down_merges=down_merges(region, drop),
                header_row=first,
                header_line=line,
            ),
            kind=kind,
            header_layers=(depth, tuple(names), tuple(drop)),
            label_scripts=_header_scripts(header, rows[:depth], drop),
            header_cells=header_cells(rows, depth),
            region=region,
        )

    def one(rows, nums, hrow, region=None):
        # 列名行后紧跟的单位行（`min | a.u.`）不是数据：切掉、记下每列的单位。生成的脚本里由 `read_xlsx(…, units_row)` 做同一件事。全空行先去掉再看「下一行」
        unit_cells: tuple[str, ...] = ()
        if v2 and len(nums) == len(rows):
            kept = [(n, r) for n, r in zip(nums, rows) if any(c.strip() for c in r)]
            if _units_below([r for _, r in kept]):
                unit_cells = tuple(kept.pop(1)[1])
                rows, nums = [r for _, r in kept], [n for n, _ in kept]
        if v2:
            if rows:
                units = [*unit_cells, *[""] * (len(rows[0]) - len(unit_cells))]
                named = [f"{h} {u}" for h, u in zip(rows[0], units)]
                rows = [rows[0], *settled(rows[0], rows[1:], named)]
        if v2 and rows and not unit_cells:  # 有单位行的表不拆：单位按列位置对应
            header, body = split_interval_cells(rows[0], rows[1:])
            if len(header) != len(rows[0]):
                rows = [header, *body]
        return replace(
            _summarize(
                rows,
                row_numbers=nums,
                down_merges=down_merges(region),
                path_name=book.name,
                sha256=book.raw_sha256,
                size=book.size,
                sheet=info.name,
                keep_rows=keep_rows,
                parse=parse,
                max_columns=book.max_columns,
                header_row=hrow,
                header_line=hrow,
                units_row=bool(unit_cells),
                unit_cells=unit_cells,
            ),
            kind=kind,
            region=region,
            blank_first_header=bool(v2 and rows and rows[0] and not rows[0][0].strip()),
        )

    def skip(tbl, nums_all, first: int):
        pairs = [(n, r) for n, r in zip(nums_all, tbl) if n >= first]
        return [r for _, r in pairs], [n for n, _ in pairs]

    def second_layer(tbl, nums_all, mg, region, col0, hrow):
        # 只读一块时：列名下面还有一层列名（`Animal1 | Animal2` 下面是 `Depth (µm) | Depth (µm)`）。上一层名字各不相同就读得成，
        # 但会把下一层当成一行数据——先认几层表头。单位行（`min | a.u.`）照旧由 `one` 切掉
        if not v2 or region is None or len(nums_all) != len(tbl):
            return None
        found = xlsx_layers(tbl, nums_all, mg, start=hrow, col0=col0)
        if found is None or found[1] < 2 or not _label_layers(tbl, nums_all, mg, *found[:2]):
            return None
        rows, _nums = skip(tbl, nums_all, found[0])
        return None if _units_below([r for r in rows if any(c.strip() for c in r)]) else found

    def described(tbl, nums_all, region, col0, hrow):
        # 表头形状有明确证据的两种（ADR 0247 修订 2026-12-24）：`name` / `unit` 标签行、实验条件行下面的列名行
        if not v2 or len(nums_all) != len(tbl):
            return None
        if tbl and hrow in (None, nums_all[0]) and (traces := _timed_channels(tbl, nums_all, col0)):
            args, units, pairs = traces
            got = layered(tbl, nums_all, args, region)
            return replace(got, col_units=units, units_row=True, trace_pairs=pairs)
        if tbl and hrow in (None, nums_all[0]) and (axes := _numbered_axes(tbl, col0)):
            names = tuple(c for block in axes for c in block)
            got = layered(tbl, nums_all, (nums_all[0], 1, names, ()), region)
            return replace(got, numbered_axes=axes)
        named = xlsx_name_unit_header(tbl, nums_all, col0)
        if named is not None and hrow in (None, named[0]):
            try:
                got = layered(tbl, nums_all, named[:4], region)
            except DataSourceError:
                return None
            return replace(got, col_units=unit_row_map(named[2], named[4]))
        cond = xlsx_condition_header(tbl, nums_all)
        if cond is None or hrow not in (None, cond[0]):
            return None
        line, another = cond
        if another:
            if hrow is None:  # 几张表：不接成一张，交给「几块数据由用户挑」
                raise DataSourceError("data_header_invalid")
            return None
        rows, nums = skip(tbl, nums_all, line)
        try:
            return one(rows, nums, line, region)
        except DataSourceError:
            return None

    def read(tbl, nums_all, mg, region=None, col0=0, hrow=header_row):
        got = described(tbl, nums_all, region, col0, hrow)
        if got is not None:
            return got
        found = second_layer(tbl, nums_all, mg, region, col0, hrow)
        if found is not None:
            try:
                return layered(tbl, nums_all, found, region, hrow)
            except DataSourceError:
                pass
        if v2 and hrow is not None and len(nums_all) == len(tbl):
            rows, nums = skip(tbl, nums_all, hrow)
            if not rows:
                raise DataSourceError("data_header_row_invalid")
            try:
                return one(
                    rows,
                    nums,
                    nums[0] if (len(rows) < len(tbl) or region is not None) else None,
                    region,
                )
            except DataSourceError as exc:
                # 记下的表头行是几层表头的第一层（出图 / 提交拿 `header_line` 重读）：同一套判读，从这一行起
                found = (
                    xlsx_layers(tbl, nums_all, mg, start=nums[0], col0=col0)
                    or xlsx_candidate(tbl, nums_all, mg, start=nums[0])
                    if exc.code == "data_header_invalid"
                    else None
                )
                if found is None:
                    raise
                return layered(tbl, nums_all, found, region, hrow)
        try:
            return (
                one(tbl, nums_all, None, region)
                if region is None
                else one_region(tbl, nums_all, region)
            )
        except DataSourceError as exc:
            if not v2 or exc.code != "data_header_invalid" or len(nums_all) != len(tbl):
                raise
            guess = xlsx_header_guess(tbl, nums_all)
            if guess is not None:
                rows, nums = skip(tbl, nums_all, guess)
                try:
                    return one(rows, nums, nums[0], region)
                except DataSourceError:
                    pass
            found = xlsx_layers(tbl, nums_all, mg, col0=col0)
            if found is None:
                # 整张表读不成时先按块看（`region_of_failing_sheet`）；候选读法只用在已经定下的一块上
                found = xlsx_candidate(tbl, nums_all, mg) if region is not None else None
                if found is None:
                    raise exc from None
                return layered(tbl, nums_all, found, region)
            # 与「拿记下的行号重读」同一个先后（上面 `header_row` 那一支）：从第一层起照原来的读法读得成就用它，读不成才拼几层表头
            rows, nums = skip(tbl, nums_all, found[0])
            try:
                return one(rows, nums, nums[0], region)
            except DataSourceError:
                pass
            if region is None and notes_below():
                raise exc from None  # 改读那一块（下面 `xlsx_region` 那一支）：表下面的拟合参数、说明不是观测
            try:
                return layered(tbl, nums_all, found, region)
            except DataSourceError:
                raise exc from None

    def one_region(tbl, nums_all, region):
        # 一块里的第一条非空行就是列名行：照样记下行号（脚本按块裁过之后才找表头，`header_row` 是工作表行号）
        kept = [(n, r) for n, r in zip(nums_all, tbl) if any(c.strip() for c in r)]
        if not kept:
            raise DataSourceError("data_header_invalid")
        return one([r for _, r in kept], [n for n, _ in kept], kept[0][0], region)

    merges = getattr(book, "merges", ())

    def guarded(summary, area):
        return replace(summary, region_guard=outside_region(numbers, table, area))

    def cut(region):
        kept = [
            (n, r)
            for n, r in zip(*region_cells(numbers, table, region))
            if any(c.strip() for c in r)
        ]
        return [r for _, r in kept], [n for n, _ in kept], clip_merges(merges, region)

    def notes_below():
        # 几层表头的表，下面空一行之后还有以字为主的一块（拟合参数、统计结论），而且只读数据那一块读得成
        region = xlsx_region(table, numbers, merges)
        if region is None:
            return False
        c0, _r0, _c1, last = region_bounds(region)
        if not any(b[0] > last and not b[4] for b in xlsx_blocks(table, numbers, merges)):
            return False
        try:
            read(*cut(region), region, c0)
        except DataSourceError:
            return False
        return True

    def region_of_failing_sheet():
        # 整张表（不指定表头行）读不成、且只有一块是数据：那一块的范围；否则 None。第一次读与拿记下的行号重读都按它定，所以两次读的是同一块（Codex #3096）
        if not v2 or len(numbers) != len(table):
            return None
        region = _data_region(table, numbers, merges)
        if region is None:
            return None
        try:
            read(table, numbers, merges, hrow=None)
        except LevelRowUnsure:
            return None
        except DataSourceError as exc:
            return region if exc.code == "data_header_invalid" else None
        return None

    def read_observations(area, report):
        # 与自动识别时完全相同的裁剪范围。用户显式框选走独立分支，不参考框外的统计结论。
        summary = read(*cut(area), area, region_bounds(area)[0])
        return replace(summary, group_report=report)

    def section_summary(sections, region, nums, source_rows):
        mode, header, body, origins, details = sections
        # 区域清单要取表头上方的标题。转置后首行的来源正是区间标签行。
        line = (
            nums[3 if details[2] else 0]
            if mode == "depth_profile"
            else origins[0]
            if mode == "intervals"
            else nums[2]
            if mode == "cited_pairs"
            else nums[1]
            if mode in ("bin_counts", "sparse_series")
            else nums[0]
            if mode in ("normalized", "profiles")
            else origins[0] - 1
        )
        got = _summarize(
            [header, *body],
            row_numbers=[line, *origins],
            header_line=line if region else None,
            path_name=book.name,
            sha256=book.raw_sha256,
            size=book.size,
            sheet=info.name,
            keep_rows=keep_rows,
            parse=parse_cell,
            fill_once=False,
        )
        if mode == "followup":
            got = replace(got, stated_errors=tuple((name + " 95% CI", name) for name in details))
        if mode in ("treatments", "reported"):
            got = replace(
                got, stated_errors=tuple((header[header.index(y) + 1], y) for y in details)
            )
        if mode == "treatment_rows" and region and got.per_column[header[0]].kind == "numeric":
            # 原表逐档列出统计量，只有逐项验算通过的浓度才同时具有组别含义。保留原数字供用户点作定量轴。
            groups = len({row[0] for row in body})
            got = replace(got, groups={**got.groups, header[0]: groups})
        if mode in ("cited_pairs", "depth_profile", "profiles"):
            raw = source_rows[nums.index(line)]
            got = replace(got, label_scripts=_header_scripts(header, [raw]))
        if mode == "cited_pairs":
            got = replace(got, col_units=dict(zip(header[-4:-2], details[1:3])))
        if mode == "profiles":
            got = replace(
                got,
                col_units={c: u for c, u in zip(header, details) if u},
                stated_errors=tuple((header[j + 1], header[j]) for j in range(2, len(details), 2)),
            )
        if mode == "curves":
            got = replace(got, stated_errors=((header[2], header[1]),))
        if mode == "bin_counts":
            got = replace(got, col_units={header[0]: details[0]})
        columns, cells = derived_neutral(mode, header, body)
        return replace(
            got,
            kind=kind,
            sections=mode,
            section_details=details,
            region=region,
            neutral_columns=columns,
            neutral_cells=cells,
        )

    if v2 and region is not None:
        # 调用方点名的一块（ADR 0249 第 3 期）：与自己认出的块同一套读法（裁块、合并单元格裁到块内、表头行在块里），只是范围不由 `xlsx_region` 定
        bounds = region_bounds(region)
        if bounds is None or len(numbers) != len(table):
            raise DataSourceError("data_header_invalid")
        if header_row is not None and not bounds[1] <= header_row <= bounds[3]:
            raise DataSourceError("data_header_row_invalid")
        rows, nums, mg = picked_cells(numbers, table, merges, region)
        if not rows:
            raise DataSourceError("data_header_invalid")
        sections = (
            panel_reading(rows, nums, mg, selected=True, region=region) if kind == "xlsx" else None
        )
        if (
            sections
            and sections[0] == "sample_columns"
            and not (
                conventions.compared_pair(sections[1]) or conventions.all_conditions(sections[1])
            )
        ):
            # 同一标题下也可能是两列仪器读数。只有明确的组名才作独立样本。
            sections = None
        if (
            kind == "xlsx"
            and not sections
            and mg
            and len(rows) > 1
            and conventions.visit_times(rows[1])
        ):
            sections = timed_samples(rows, nums, mg, merges, region)
        if sections:
            # 候选计算会带上预览中识别的表头行重读。仍是同一行时保留块内读法，用户另点一行时遵循指定。
            panel = section_summary(sections, region, nums, rows)
            if header_row is None or header_row == panel.header_line:
                return panel
        got = read(rows, nums, mg, region, bounds[0], header_row)
        # 点名的就是自动认出的那一块时（出图、提交按它重读），同样带上核对
        auto = (
            xlsx_region(table, numbers, merges),
            _comparison_footer(table, numbers),
            (_mirrored_tables(table, numbers, merges) or (None,))[0],
        )
        return guarded(got, region) if region in auto else got
    if v2 and kind == "xlsx" and len(numbers) == len(table):
        if header_row is None and len(table) > 1:
            sections = measured_sections(table, numbers, merges)
            if sections and (sections[0] != "runs" or conventions.time_axis(sections[1][0])):
                got = section_summary(sections, None, numbers, table)
                if sections[0] == "runs":
                    got = replace(got, unread_rows=unread_rows(table, numbers, sections[3]))
                return got
        if header_row is None and len(table) > 1 and not merges:
            # 孤立的标定行不属于分段表头。各段的原值和汇总都吻合时，让用户选范围，不静默跳过参数。
            if (
                7 <= len(table) <= 5001
                and 2 <= numbers[1] - numbers[0] <= 3
                and any(parse_cell(c)[0] == "numeric" for c in table[0])
                and (parts := treatment_rows(table[1:], numbers[1:], selected=True))
                and len(parts[2]) <= len(table) - 3
            ):
                raise DataSourceError("data_header_invalid")
            header = [h.strip() for h in table[0]]
            if category := _register_column(header, table[1:]):
                area = f"A{numbers[0]}:{col_letter(len(header) - 1)}{numbers[-1]}"
                result = _frequency_summary(
                    book, info, keep_rows, header, table[1:], ("counts", category), area
                )
                if result is not None:
                    return result
        same = _mirrored_tables(table, numbers, merges)
        if same and header_row in (None, same[1]):
            area = same[0]
            return guarded(read(*cut(area), area, region_bounds(area)[0]), area)
    if (
        v2
        and kind == "xlsx"
        and len(numbers) == len(table)
        and numbers
        and header_row in (None, numbers[0])
    ):
        if area := _scan_footer(table, numbers, merges):
            return guarded(read(*cut(area), area), area)
        raw = _comparison_footer(table, numbers)
        if raw:
            return guarded(read_observations(raw, True), raw)
    if v2 and header_row is not None:
        found = region_of_failing_sheet()
        if found is not None:
            _, r0, _, r1 = region_bounds(found[0])
            if r0 <= header_row <= r1:
                return guarded(read_observations(*found), found[0])
    try:
        return read(table, numbers, merges)
    except LevelRowUnsure:
        raise
    except DataSourceError as exc:
        # 整张表读不成：是不是「只有一块是数据、旁边是标题 / 统计结论」（ADR 0247 P1）。是就读那一块——读法是范围定的，重读时照样认出同一块
        if not v2 or exc.code != "data_header_invalid" or len(numbers) != len(table):
            raise
        found = _data_region(table, numbers, merges)
        if found is None:
            raise
        try:
            return guarded(read_observations(*found), found[0])
        except LevelRowUnsure:
            raise
        except DataSourceError:
            raise exc from None


def channel_table(table, columns):
    """按原行序给通道记录编号，不推断采样频率。预览和脚本重读时都须确认完整性、合计与连续性。"""
    header, rows = table
    if (
        not 32 <= len(rows) <= 100000
        or list(columns[1:]) != list(header)
        or not 3 <= len(header) <= 6
    ):
        raise ValueError("channel layout changed")
    series = [[] for _ in header]
    for row in rows:
        if len(row) != len(header):
            raise ValueError("incomplete channel record")
        for data, cell in zip(series, row):
            kind, value = parse_cell(cell)
            if kind != "numeric" or not 0 <= value <= 1e140:
                raise ValueError("invalid channel value")
            data.append(value)
        total = math.fsum(data[-1] for data in series[:-1])
        if not math.isclose(total, series[-1][-1], rel_tol=1e-9):
            raise ValueError("channel total differs")
    for data in series:
        # 变化要逐行连续。至少一半不同、相邻差的均值不超过全距的 5%。拒绝常数合计、分档数据及乱序。
        span = max(data) - min(data)
        distance = math.fsum(abs(a - b) for a, b in zip(data, data[1:]))
        if len(set(data)) * 2 < len(data) or distance > 0.05 * span * (len(data) - 1):
            raise ValueError("no evidence of recording order")
    # 合计只用来核对；图上的数仍取自原表，保留原来的精度。
    return list(columns), [[str(i), *row] for i, row in enumerate(rows, 1)]


def clock_columns(rows, cycles):
    """只有钟点的轮次表里，哪几列是条件、哪几列像测量值（都按列号）。条件列：每一轮里取值不变、轮与轮之间有别。
    测量值：多数行取值互不相同，且不是等步长递增的序号 / 累计时间。别的（标记、重复使用的设定值）两样都不算。
    """
    steady, results = [], []
    for j in range(1, len(rows[0])):
        values = [parse_cell(r[j])[1] for r in rows]
        within = {}
        for cycle, value in zip(cycles, values):
            within.setdefault(cycle, set()).add(value)
        distinct = len(set(values))
        if distinct > 1 and all(len(found) == 1 for found in within.values()):
            steady.append(j)
        elif distinct * 2 > len(values):
            step = values[1] - values[0]
            if step <= 0 or any(
                not math.isclose(b - a, step, rel_tol=1e-8) for a, b in zip(values, values[1:])
            ):
                results.append(j)
    return steady, results


def clock_table(table, mode):
    """只按原行序读完整的等间隔日内网格。缺一行、日期倒退、钟点错位都不补。
    calendar：工作簿的日期与一天的小数部分。cycles：没有日期的 H:00 列，不虚构日期或实验分组。
    运行时重读必须仍符合原结构，不能在源文件变化后继续按旧行号分组。
    """
    header, rows = table[:2]
    if mode == "calendar":
        out = []
        day = None
        for i, r in enumerate(rows):
            stamp = parse_date(r[0])
            h = i % 24
            if stamp is None or not math.isclose(float(r[1]) * 24, h, rel_tol=0, abs_tol=1e-8):
                raise ValueError("date and hour")
            if day is not None and (stamp != day if h else stamp <= day):
                raise ValueError("day order")
            day = stamp
            out.append([f"{day.isoformat()}T{h:02}:00:00", *r[1:]])
        if len(out) < 48 or len(out) % 24:
            raise ValueError("incomplete day")
        return header, out
    if mode != "cycles" or len(rows) < 8:
        raise ValueError("clock series")
    out = []
    step = 0
    for i, r in enumerate(rows):
        match = re.fullmatch(r"([01]?\d|2[0-3]):00(?::00)?", r[0].strip())
        if not match or any(parse_cell(v)[0] != "numeric" for v in r[1:]):
            raise ValueError("clock and measurements")
        hour = int(match[1])
        if i == 1:
            step = hour
            if not 1 <= step <= 6 or 24 % step:
                raise ValueError("hour increment")
        if hour != i * step % 24:
            raise ValueError("clock order")
        out.append([str(hour), *r[1:], f"#{i * step // 24 + 1}"])
    if len(rows) * step % 24 or not 2 <= len(rows) * step // 24 <= 8:
        raise ValueError("incomplete cycles")
    steady, results = clock_columns([r[:-1] for r in out], [r[-1] for r in out])
    if not results:
        raise ValueError("no measurement")
    if not steady:
        return [*header, header[0] + " · #"], out
    # 有条件列：轮次就是这个条件，不另编号。多于一个、或不是整数编码时分不清按哪个分组，照原样读。
    if len(steady) > 1 or any(not parse_cell(r[steady[0]])[1].is_integer() for r in out):
        raise ValueError("cycle steady")
    return header, [r[:-1] for r in out]


def _clock_mode(header, *, workbook):
    if len(header) < 2:
        return None
    if (
        workbook
        and len(header) >= 3
        and header[0].casefold() in ("date", "日期")
        and header[1].casefold() in ("time", "时间", "时刻")
    ):
        return "calendar"
    if (
        not workbook
        and len(header) < MAX_COLUMNS
        and header[0].casefold() in ("time", "时刻", "时间")
        and header[0] + " · #" not in header
    ):
        return "cycles"
    return None


def drop_stat_rows(table, j):
    """`(表头, 数据行)` → 同样的一对，去掉第 `j` 列写了字的行（`Mean`、`SEM`、`n`……，观测行这一格是空的）。**运行时函数**：该不该去掉、
    看哪一列只在父进程判一次（`_stat_rows`），脚本照抄结果。只改读进来的表，不碰用户的文件。"""
    header, rows = table[:2]
    return header, [r for r in rows if not r[j].strip()]


def bin_center(c: str) -> bool:
    """明确指分箱坐标的列名，不把测量值的 center / mean 单独当成横轴。"""
    leaf = (layer_of(c) or ("", c))[1]
    return bool(re.fullmatch(r"bin[\s_-]+cent(?:er|re)|组中值|分箱中心", leaf, re.I))


def _reference_axis(header, rows, per):
    """首尾的文字与其余数值水平并列。其余行须严格有序，不能把检测限、缺测码或重复观测当成新水平。"""
    if not 4 <= len(rows) <= 24 or len(header) < 5:
        return None
    x, *cols = header
    axis = per[x]
    if axis.numeric != len(rows) - 1 or axis.text_count != 1 or axis.unscaled:
        return None
    level = axis.text[0]
    if level not in (rows[0][0].strip(), rows[-1][0].strip()):
        return None
    if any(per[c].numeric != len(rows) for c in cols):
        return None
    coords = [parse_cell(row[0])[1] for row in rows if row[0].strip() != level]
    if not (
        all(a < b for a, b in zip(coords, coords[1:]))
        or all(a > b for a, b in zip(coords, coords[1:]))
    ):
        return None
    if conventions.temperature_reference(x, level):
        return "temperature"
    if not conventions.prediction_pairs(cols, level):
        return None
    for row in rows:
        vals = [parse_cell(v)[1] for v in row[1:]]
        if any(v < 0 or v > 2**52 or not v.is_integer() for v in vals):
            return None
        totals = [a + b for a, b in zip(vals[::2], vals[1::2])]
        if totals[0] <= 0 or len(set(totals)) != 1:
            return None
    return "partitions"


def _binned_uncertainty(header, rows, per):
    """选中一个面板后可能只剩底层列名。实测值和 SD / SEM 使用同一套分箱，右侧拟合使用另一套更密的坐标。
    读表时逐行核对，精简摘要丢掉行之后仍知道是哪一列的误差。"""
    if not 5 <= len(header) <= 16 or not bin_center(header[0]):
        return ()
    axis, value, error, independent, *curves = header
    if not (
        error.casefold() in ("sd", "sem", "标准差", "标准误")
        and re.fullmatch(r"(?i)independent[ _-]+variable|自变量", independent)
        and all(re.search(r"(?i)\bfit(?:ted)?\b|拟合", c) for c in curves)
        and all(per[c].kind == "numeric" and layer_of(c) is None for c in header)
        and error_kind(value, [c for c in header if c != value]) is None
    ):
        return ()
    n = per[axis].numeric
    if not (3 <= n < len(rows) and per[value].numeric == per[error].numeric == n):
        return ()
    if any(per[c].numeric != len(rows) for c in header[3:]):
        return ()
    last = grid = -math.inf
    for row in rows:
        kind, x_fit = parse_cell(row[3])
        if kind != "numeric" or x_fit <= grid:
            return ()
        grid = x_fit
        if not any(c.strip() for c in row[:3]):
            continue
        cells = [parse_cell(c) for c in row[:3]]
        if not all(kind == "numeric" for kind, _ in cells):
            return ()
        x, _, width = [v for _, v in cells]
        if width < 0 or x <= last:
            return ()
        last = x
    return ((error, value),)


def _cycles_keep_apart(header, rows, parse) -> bool:
    """省掉轮次号的读法只在条件列与钟点都接得住分组时用；否则不同条件或时刻会被悄悄并成均值。补了轮次号的读法不受此限。"""
    if header[-1] == header[0] + " · #":
        return True
    hours = [int(r[0]) for r in rows]
    cycles, n = [], 0
    for i, hour in enumerate(hours):
        n += bool(i and hour <= hours[i - 1])
        cycles.append(n)
    steady, _results = clock_columns(rows, cycles)
    probe = _summarize(
        [header, *rows], path_name="", sha256="", size=0, parse=parse, fill_once=False
    )
    return header[steady[0]] in probe.numcat and len(set(hours)) <= RECIPE_GROUP_LIMIT


def _summarize(
    table: list[list[str]],
    *,
    path_name: str,
    sha256: str,
    size: int,
    sheet: str | None = None,
    keep_rows: bool = True,
    row_numbers: list[int] | None = None,
    parse=None,
    delimiter: str | None = None,
    header_row: int | None = None,
    header_line: int | None = None,
    encoding: str | None = None,
    units_row: bool = False,
    unit_cells: tuple[str, ...] = (),
    no_header: bool = False,
    max_columns: int | None = None,
    fill_once: bool = True,
    down_merges: tuple[tuple[int, int, int], ...] = (),
) -> DataSummary:
    #: `fill_once=False`：这张表是拼出来的（合画），各份读的时候已经判过补不补组名，脚本只按各份的读法补——这里不许再判一次
    #: 单元格规则：默认 v1 的（不认千分位）；v2 传 `parse_cell`
    v2 = parse is not None
    parse = parse or legacy_parse_cell
    date_of = parse_when if v2 else parse_date  # v1 的日期规则逐字不变（只认 ISO 日期）
    numbered = (
        list(zip(row_numbers, table)) if row_numbers and len(row_numbers) == len(table) else None
    )
    if numbered is not None:
        numbered = [(n, r) for n, r in numbered if any(c.strip() for c in r)]
        table = [r for _, r in numbered]
        row_numbers = [n for n, _ in numbered]
    else:
        row_numbers = None
    table = [r for r in table if any(c.strip() for c in r)]  # 纯空行不算数据行
    if not table:
        raise DataSourceError("data_empty")
    header = fill_header([h.strip() for h in table[0]])
    rows = table[1:]
    if v2:  # v1 逐字不变：尾部没有名字的空列只在 v2 的读法里丢
        try:
            header, body = _trim_tail(header, ((0, r) for r in rows))
            rows = [r for _, r in body]
        except NamelessTailData:
            raise DataSourceError("data_header_invalid") from None
    if len(header) > (max_columns or MAX_COLUMNS):
        raise DataSourceError("data_too_wide", str(len(header)))
    if any(not h for h in header) or len(set(header)) != len(header):
        raise DataSourceError("data_header_invalid")
    # XLSX（带 `sheet`）的行数不在这里卡：`xlsxread` 读的时候已按本机内存的格子预算卡过（维护者 2026-12-21 Desk c-2848683918）
    if sheet is None and len(rows) > SMALL_ROWS:
        raise DataSourceError("data_too_long", str(len(rows)))
    if not rows:
        raise DataSourceError("data_empty")
    for r in rows:
        if len(r) != len(header):
            raise DataSourceError("data_ragged")
    fill = (0,) if v2 and fill_once and _groups_once(rows) else ()
    blank: tuple[int, ...] = ()
    if fill:
        blank = _outside_merges(rows, row_numbers, down_merges)
        header, rows = fill_groups((header, rows), fill, blank)
    stat_column, stat_rows = None, ()
    if v2 and fill_once and not fill and (found := _stat_rows(rows)) is not None:
        stat_column, at = found
        numbers = row_numbers[1:] if row_numbers and len(row_numbers) == len(rows) + 1 else None
        stat_rows = tuple((rows[i][stat_column].strip(), numbers[i] if numbers else 0) for i in at)
        if numbers:
            row_numbers = [row_numbers[0], *(n for i, n in enumerate(numbers) if i not in at)]
        header, rows = drop_stat_rows((header, rows), stat_column)
    clock = None
    indexed = False
    if v2 and fill_once and not fill and stat_column is None and not unit_cells:
        clock = _clock_mode(header, workbook=sheet is not None)
        if clock is not None:
            try:
                read = clock_table((header, rows), clock)
            except ValueError:
                clock = None
            else:
                if clock == "cycles" and not _cycles_keep_apart(*read, parse):
                    clock = None
                else:
                    header, rows = read
        elif (axis := conventions.channel_index_name(header)) and len(header) < (
            max_columns or MAX_COLUMNS
        ):
            try:
                header, rows = channel_table((header, rows), [axis, *header])
            except ValueError:
                pass  # 只凭表头不够，保留原表
            else:
                indexed = True
    per = {h: ColumnSummary(h) for h in header}
    # 取值集合只为「分组列」判定：超过 `MAX_GROUP_LEVELS` 个就不再收（长度 > 上限即「太多」）
    levels: dict[str, set[str]] = {h: set() for h in header}
    for r in rows:
        for h, cell in zip(header, r):
            s = per[h]
            cls, _ = parse(cell)
            if cls == "text":
                s.text_count += 1
                if date_of(cell) is not None:
                    s.dates += 1
                s.unscaled += isinstance(cell, UnscaledCell)
                if len(s.text) < TEXT_SAMPLES:
                    s.text.append(cell.strip())
                lv = levels[h]
                if len(lv) <= MAX_GROUP_LEVELS:
                    lv.add(cell.strip())
            else:
                setattr(s, cls, getattr(s, cls) + 1)
                if (
                    cls == "numeric"
                    and isinstance(cell, NumberCell)
                    and cell.rstrip().endswith("%")
                ):
                    s.percent_numeric += 1
    layout, groups, id_like, repeats = _structure(header, rows, per, levels, parse)
    row_index = row_index_columns(header, rows, parse, id_like)
    numcat = numcat_levels(header, rows, per, id_like) if parse is parse_cell else {}
    design = design_kinds(header, rows, per, id_like, row_index) if parse is parse_cell else {}
    # 轮次表的钟点改写成整数后，仍要像原来的文字时间一样能作分组（用户另选横轴时按时间分开）
    if clock == "cycles" and (hours := len({r[0] for r in rows})) <= RECIPE_GROUP_LIMIT:
        numcat = {**numcat, header[0]: hours}
    return DataSummary(
        path_name=path_name,
        sha256=sha256,
        size=size,
        columns=header,
        stated_errors=_binned_uncertainty(header, rows, per) if parse is parse_cell else (),
        rows=rows if keep_rows else [],
        per_column=per,
        sheet=sheet,
        layout=layout,
        groups=groups,
        numcat=numcat,
        many=many_levels(header, rows, per, levels) if parse is parse_cell else {},
        labels=label_levels(header, rows, per) if parse is parse_cell else {},
        id_like=id_like,
        id_axis=id_axis_columns(header, rows, groups, id_like),
        row_index=row_index,
        constant=constant_columns(header, rows, per, parse, date_of),
        design=design,
        attributes=attribute_columns(header, rows, design, groups, layout),
        grid=grid_columns(header, rows, per, id_like, row_index) if parse is parse_cell else [],
        repeats=repeats,
        row_count=None if keep_rows else len(rows),
        row_numbers=list(row_numbers[1:]) if row_numbers and keep_rows else [],
        delimiter=delimiter,
        header_row=header_row,
        header_line=header_line,
        encoding=encoding,
        units_row=units_row,
        col_units=unit_row_map(header, unit_cells),
        label_scripts=_header_scripts(header, table[:1]) if v2 and sheet is not None else {},
        no_header=no_header,
        fill_down=fill,
        fill_blank=blank,
        stat_column=stat_column,
        clock_mode=clock,
        indexed_traces=indexed,
        reference_axis=_reference_axis(header, rows, per) if v2 and parse is parse_cell else None,
        stat_rows=stat_rows,
    )


def constant_columns(header, rows, per, parse, date_of) -> list[str]:
    """取值全相同的列（`DataSummary.constant`）。主语是**列里的有限取值**：数值列 / 夹着文字的数值列看有限数值格（缺失 / NaN / 文字格不算取值），
    日期列看日期格；恰好 1 个不同取值才算。一个有限取值都没有的列（全文字、全空）不算——它不是横轴候选，不在这里表态。遇到第二个取值就停，多数列不会扫完。"""
    out: list[str] = []
    for j, h in enumerate(header):
        kind = per[h].kind
        if (
            kind not in ("numeric", "date")
        ):  # 夹着文字格的列（mixed）要等用户定了处理规则才知道实际取值：这里不表态（`ai_data_recipe.constant_with_cells`）
            continue
        seen: set = set()
        for r in rows:
            cell = r[j]
            if kind == "date":
                v = date_of(cell)
            else:
                cls, v = parse(cell)
                if cls != "numeric":
                    continue
            if v is None:
                continue
            seen.add(v)
            if len(seen) > 1:
                break
        if len(seen) == 1:
            out.append(h)
    return out


# --------------------------------------------------------------------------- 结构线索（布局 / 分组 / 编号）
_ID_WORDS = frozenset(
    {
        "subject",
        "sample",
        "patient",
        "animal",
        "mouse",
        "rat",
        "participant",
        "individual",
        "specimen",
    }
)
#: 复数写法（`subjects`、`patients`）也可能是人数：不进 `_id_name`，取值从 0 或 1 起逐行加 1 时才算行号（`row_index_columns`）
_ID_PLURALS = frozenset({f"{w}s" for w in _ID_WORDS if w != "mouse"} | {"mice"})
_ID_SUFFIX_WORDS = frozenset({"no", "number", "code", "index"})
_ID_CJK = ("编号", "个体", "受试", "被试", "样本", "动物", "小鼠", "大鼠", "患者", "病人")
_CAMEL = re.compile(r"(?<=[a-z0-9])(?=[A-Z])")


def _id_name(name: str) -> bool:
    """列名像个体编号：词切分（驼峰与非字母数字处切开、转小写）后——最后一个词是 `id`；或只有一个词且在
    `_ID_WORDS`（`subject` / `sample` / `patient` / `animal` / `mouse` / `rat` / `participant` / `individual` / `specimen`）；
    或两个词，前一个在 `_ID_WORDS`、后一个是 `no` / `number` / `code` / `index`；或名字含 `_ID_CJK` 里的中文词。
    `sample_mean`、`rating`、`valid` 这类**不算**（词边界，不做子串匹配；中文词除外）。"""
    tokens = [t for t in re.split(r"[^a-z0-9]+", _CAMEL.sub(" ", name).lower()) if t]
    if tokens and tokens[-1] == "id":
        return True
    if len(tokens) == 1 and tokens[0] in _ID_WORDS:
        return True
    if len(tokens) == 2 and tokens[0] in _ID_WORDS and tokens[1] in _ID_SUFFIX_WORDS:
        return True
    if len(tokens) == 2 and tokens[1] == "no" and name.rstrip().endswith("."):
        return True  # `Tree No.`、`Plot No.`
    return any(w in name for w in _ID_CJK)


#: 行号列的列名闭集（`_row_index_name` 规范化之后：小写、去掉空白 / `_` / `.` / `-` / `:`）：R 的 `rownames`、pandas 的 `Unnamed: 0`、`index`、`No.`、`序号`……
#: `id` / `*_id` 另有 `_id_name`（个体编号线索）管，这里不重复收；只凭名字不够，见 `row_index_columns`。
_ROW_INDEX_NAMES = frozenset(
    {
        "rownames",
        "rowname",
        "rowid",
        "rownumber",
        "rownum",
        "rowno",
        "row",
        "index",
        "idx",
        "no",
        "sn",
        "#",
        "序号",
        "行号",
    }
)
_UNNAMED_INDEX = re.compile(r"unnamed:\s*0(\.\d+)?")


def _row_index_name(name: str) -> bool:
    """列名像行号：规范化后在 `_ROW_INDEX_NAMES` 里，或是 pandas 存出来的 `Unnamed: 0`（`.1` 后缀也算）。"""
    low = name.strip().lower()
    if _UNNAMED_INDEX.fullmatch(low):
        return True
    return re.sub(r"[\s_.\-:]+", "", low) in _ROW_INDEX_NAMES


def _may_number_rows(name: str) -> bool:
    """列名允许它是行号（取值还要逐行加 1）：`_row_index_name`，或个体的复数（`subjects`）。"""
    return _row_index_name(name) or name.strip().lower() in _ID_PLURALS


#: 行号列至少要这么多行才认（两三行的 1, 2 太容易是真的取值）
ROW_INDEX_MIN_ROWS = 3


class _SeqTrack:
    """逐行核「从 0 或 1 起、逐行恰好 +1 的整数」：小表与大表扫描共用的唯一实现（`row_index_columns` 与 `_scan_summary` 各喂一遍）。"""

    __slots__ = ("n", "ok", "start")

    def __init__(self) -> None:
        self.n = 0
        self.ok = True
        self.start = 0.0

    def feed(self, cls: str, v: float) -> None:
        if not self.ok:
            return
        if cls != "numeric" or not float(v).is_integer():
            self.ok = False
            return
        if self.n == 0:
            if v not in (0, 1):
                self.ok = False
                return
            self.start = v
        elif v != self.start + self.n:
            self.ok = False
            return
        self.n += 1

    def holds(self) -> bool:
        return self.ok and self.n >= ROW_INDEX_MIN_ROWS


def row_index_columns(header, rows, parse, id_like) -> list[str]:
    """行号列（保守，**两条同时满足**）：① 列名是 `_may_number_rows`；② 每一行（一格不缺、没有文字 / nan）都是整数，第一行是 0 或 1、之后逐行恰好 +1（不是 `id_like` 列，
    至少 `ROW_INDEX_MIN_ROWS` 行）。只凭取值不认：一列 1..n 也可能是真的「第几天」；只凭名字也不认：`index` 可能是别的量。"""
    out: list[str] = []
    for j, h in enumerate(header):
        if h in id_like or not _may_number_rows(h):
            continue
        tr = _SeqTrack()
        for r in rows:
            cls, v = parse(r[j])
            tr.feed(cls, v)
            if not tr.ok:
                break
        if tr.holds() and tr.n == len(rows):
            out.append(h)
    return out


#: 列名里「这是误差量」的词 → 它是哪一种（`unknown` = 是误差量、但名字没说是哪种）。判法见 `error_kind`
_ERROR_WORDS = {
    "sd": "sd",
    "stdev": "sd",
    "stddev": "sd",
    "std": "sd",
    "sem": "sem",
    "stderr": "sem",
    "se": "sem",
    "err": "unknown",
    "error": "unknown",
    "uncertainty": "unknown",
    "ci": "ci",
    "ci95": "ci",
}
#: 整个列名就是这一个词时，单凭名字就算（`sem` / `se` / `std` / `ci` 不在里面：扫描电镜、硒、标准品、别的缩写）
_ERROR_ALONE = frozenset({"sd", "stdev", "stddev", "stderr", "err", "error", "uncertainty"})
_ERROR_CJK = (("标准差", "sd"), ("标准误", "sem"), ("置信区间", "ci"), ("误差", "unknown"))
_MEAN_WORDS = frozenset({"mean", "avg", "average"})
#: 中文里「这一列是均值」的词（长的在前：先去掉「平均值」再看「平均」）。只用于给中文误差列找搭档（`error_match`），不凭它认任何角色
_MEAN_CJK = ("平均值", "均值", "平均数", "均数", "平均")
#: 中文列名里词与词之间常见的连接符 / 括号：比对「去掉误差词之后剩下什么」时不算数
_CJK_GLUE = re.compile(r"[\s_\-—·、，,：:()（）\[\]【】的]+")
_CJK_STAT_SUFFIX = re.compile(r"\s*(?:\(\s*([a-z0-9]+)\s*\)|（\s*([a-z0-9]+)\s*）)\s*$", re.I)


#: 带点的缩写写法：`S.D`、`S.D.`、`S.E.M.`、`S.E.`（前后不挨着字母数字）
_DOTTED_ERROR = re.compile(r"(?<![A-Za-z0-9])([Ss])\.\s?([DdEe])(?:\.\s?([Mm]))?\.?(?![A-Za-z0-9])")


#: `error bar(s)` 说的就是误差：去掉 bar，免得它被当成测量名的一部分
_ERROR_BAR = re.compile(r"(?<![A-Za-z])(err(?:or)?)[\s_\-]*bars?(?![A-Za-z])", re.I)
#: `Er±`、`Err +-`、`error +/-`：同样是误差
_ERROR_PM = re.compile(r"(?<![A-Za-z])err?(?:or)?\s*(?:±|\+\s*/?\s*[-−])", re.I)


#: 写全了的英文：`Standard deviation`、`Std. Deviation`、`Std_Dev`；`Standard error`、`Std. Error of Mean`（GraphPad Prism 导出的就是这两种）
_SPELLED_SD = re.compile(r"(?<![A-Za-z])st(?:andar)?d[\s._\-]*dev(?:iation)?s?(?![A-Za-z])", re.I)
_SPELLED_SEM = re.compile(
    r"(?<![A-Za-z])st(?:andar)?d[\s._\-]*err(?:or)?s?(?![A-Za-z])(?:[\s._\-]*(?:of|to)[\s._\-]*(?:the[\s._\-]*)?mean(?![A-Za-z]))?",
    re.I,
)


def _name_tokens(name: str) -> list[str]:
    name = _SPELLED_SEM.sub(" stderr ", _SPELLED_SD.sub(" stdev ", name))
    name = _DOTTED_ERROR.sub(lambda m: f" {''.join(g for g in m.groups() if g).upper()} ", name)
    name = _ERROR_BAR.sub(r"\1", _ERROR_PM.sub("err", name))
    return [t for t in re.split(r"[^a-z0-9]+", _CAMEL.sub(" ", name).lower()) if t]


def _measurement_unit(leaf: str) -> str | None:
    if m := _BRACKET_TAIL.search(leaf):
        unit = m["annotation"].strip().replace("μ", "µ")
        return re.sub(r"\s*/\s*", "/", unit) or None
    return None


def mean_error_unit(name: str) -> str | None:
    """列名明确说是均值的标准误，且给出了单位。保留单位的大小写与前缀。"""
    leaf = name.rpartition(LAYER_SEP)[2]
    if leaf[:2].lower() != "st":
        return None
    core = _drop_unit_suffix(leaf).strip()
    if core.lower().endswith("mean") and _SPELLED_SEM.fullmatch(core):
        return _measurement_unit(leaf)
    return None


def stated_mean_error(name: str, others: list[str]) -> str | None:
    """`mean_error_unit` 加上前提：表里有写明是均值的列，才按严的配法（同层、同单位、唯一）。一个都没有时照通用名字规则走，不能把原来画得出的误差棒丢掉。"""
    if unit := mean_error_unit(name):
        for c in others:
            words = set(_name_tokens(_drop_unit_suffix(c.rpartition(LAYER_SEP)[2])))
            if words & _MEAN_WORDS and not words.intersection(_ERROR_WORDS):
                return unit
    return None


def _measure_words(name: str) -> list[str]:
    """`_name_tokens` 加上汉字：它只切英文，`SEM 膜厚 (nm)` 会只剩 `sem` 与单位，拿单位就能配上任何一列。汉字里的均值词换成 `mean`。"""
    for w in _MEAN_CJK:
        name = name.replace(w, " mean ")
    spaced = re.sub(r"[\u4e00-\u9fff]+", lambda m: f" {m[0]} ", name)
    return [
        t
        for part in re.split(r"([\u4e00-\u9fff]+)", spaced)
        for t in ([part] if re.match(r"[\u4e00-\u9fff]", part) else _name_tokens(part))
    ]


def _sem_before_measure(name: str) -> bool:
    """名字里的 `SEM` 后面还跟着测量名（`SEM depth (nm)`、`Film SEM thickness`）。`depth SEM (nm)`、`depth_sem_mg_L`、`depth_sem_1` 后面只有单位或编号，不算。"""
    tokens = _measure_words(_drop_unit_suffix(name))
    if "sem" not in tokens:
        return False
    at = tokens.index("sem")
    units = {u.lower() for u in (*UNITS, *_UNIT_TOKENS_EXTRA)}
    tail = tokens[at + 1 :]
    return bool(tail) and (
        at == 0 or any(not (t in units or t.isdigit() or _UNIT_POWER.fullmatch(t)) for t in tail)
    )


def _without_mean(words: list[str]) -> list[str]:
    """去掉均值词再比名字，两侧都走这里。去掉后什么都不剩时原样保留。"""
    return [w for w in words if w not in _MEAN_WORDS] or words


#: 样本量列的写法。只给 `_summary_evidence` 用：别处认样本量仍按 `ai_data_recipe.sample_size_columns`
_EVIDENCE_SIZE = re.compile(
    r"n|count|(?:number|no\.?|#)\s+of\s+(?:values|samples|cells|animals)|sample\s*size|样本量|样本数|动物数|例数",
    re.I,
)


def _sample_size_evidence(name: str) -> bool:
    """这一列能否当「表里有样本量」的证据：`n` / `N` / `样本量` / `例数` / `number of cells`，可带 `=…` 或括注。
    括注是单位的不算（`N (%)`、`N (wt%)`、`Sample size (nm)` 是测量值）；`count` 带括注的也不算。"""
    m = re.fullmatch(r"([^(（\[【]*)(?:[(（\[【](.*)[)）\]】])?", name.split("=")[0].strip())
    if not m or not _EVIDENCE_SIZE.fullmatch(stem := m[1].strip()):
        return False
    note = (m[2] or "").strip()
    if not note:
        return True
    unit = (
        "%" in note
        or "/" in note
        or note in _UNIT_TOKENS_EXTRA
        or _declared_error_unit(f"x ({note})")
    )
    return not unit and stem.lower() != "count"


def _summary_evidence(name: str, rest: list[str], others: list[str]) -> bool:
    """另一列 `name` 能否说明「这是统计汇总表，所以 `rest` 那个量旁边的 SEM 是标准误」。`rest` = 那一列去掉 `sem` 与均值词后的词
    （不含单位括注），`others` = 表里除 SEM 那一列之外的列。

    证据只有三种：样本量列；误差列**没写是谁的**（`SD`、`标准差`、`95% CI`）或写的就是同一个量（`SD depth`、`膜厚标准差`）；
    别的量的误差列、且那个量在表里有自己的测量列（`width SD` 有 `width`、`宽度标准差` 有 `宽度`）。
    孤零零的 `Temperature SD` 不算。`depth SEM` 只在它是别的量的标准误时算（同一个量的 `depth SEM` 说明 `SEM depth` 更像
    扫描电镜），单写的 `SEM` 与 `SEM width` 这类前置写法不算。写成 `Se` 的是硒。"""
    if _sample_size_evidence(name):
        return True
    quantity = _error_quantity(name)
    if quantity is None:
        return False
    if (not quantity or quantity == rest) and "sem" not in _measure_words(name):
        return True
    return quantity != rest and any(_is_measurement_of(other, quantity) for other in others)


def _error_quantity(name: str) -> list[str] | None:
    """误差列写的是哪个量：去掉误差词、均值词与单位括注后剩下的词（中文留着），`[]` = 没写是谁的；
    不是误差列、或 `SEM` 写在测量名前面（它自己就分不清）= None。"""
    text = _drop_unit_suffix(name).strip()
    if text == "Se" or _sem_before_measure(name):
        return None
    said = False
    for word, _kind in _ERROR_CJK:
        if word in text:
            text, said = text.replace(word, " "), True
    words = _measure_words(text.replace("的", " "))
    if not (said or any(w in _ERROR_WORDS for w in words)):
        return None
    skip = {*_ERROR_WORDS, *_MEAN_WORDS, "of", "the"}
    if "ci" in words or "ci95" in words or "置信区间" in name:
        skip |= {"lower", "upper", "low", "high"}
    return [w for w in words if w not in skip and not w.isdigit()]


def _is_measurement_of(name: str, quantity: list[str]) -> bool:
    """`name` 是不是 `quantity` 这个量的测量列：样本量、误差列、带 `sem` 的列都不算。"""
    if not quantity or _sample_size_evidence(name):
        return False
    if any(word in name for word, _kind in _ERROR_CJK):
        return False
    words = _measure_words(_drop_unit_suffix(name))
    if any(w in _ERROR_WORDS for w in words):
        return False
    return [w for w in words if w not in _MEAN_WORDS] == quantity


def ambiguous_sem(name: str, others: list[str]) -> str | None:
    """`SEM depth` 与 `depth` 并列：SEM 可能是扫描电镜（另一组测量值），也可能是标准误，名字分不出来 → 它旁边的那一列；分得出来 = None。

    写明是统计量的不算歧义：SEM 写在测量名后面（`depth SEM`）、搭档写明是均值（`mean_response`、`sem_response`）、表里另有汇总表的证据（`_summary_evidence`）。
    数值大小不作依据。歧义时按测量值读，误差线要用户说明了才画（`ai_data_recipe.with_sem_errors`）。"""
    if not _sem_before_measure(name):
        return None
    rest = [t for t in _measure_words(name) if t != "sem"]
    if _MEAN_WORDS & set(rest):
        return None
    plain = [t for t in _measure_words(_drop_unit_suffix(name)) if t != "sem"]
    mates = []
    for other in others:
        if _summary_evidence(other, plain, others):
            return None
        tokens = _measure_words(other)
        core = _without_mean(tokens)
        if core == rest:
            if core != tokens:
                return None
            mates.append(other)
    return mates[0] if len(mates) == 1 else None


def error_match(name: str, others: list[str]) -> tuple[str | None, list[str]]:
    """`error_kind` 的判法本体，另外带回「它修饰的是哪几列」：`(种类 | None, 搭档列)`。搭档列 = `others` 里让名字里的误差词成立的那些列
    （去掉误差词后剩下的词与某一列去掉 `mean` / `avg` / `average` 之后的词相同；去掉后什么都不剩时是名字里带 `mean` / `avg` / `average` 的列），
    可能为空（整个名字就是 `sd` / 中文词、而表里没有 `mean` 列）或多个（歧义）。**判「是不是误差列」的口径只有这一处**——误差列配对
    （`ai_data_recipe.paired_error`）读同一个结果，不另写一份名字规则。"""
    if unit := stated_mean_error(name, others):
        # 明写了标准误和单位，只能配同一层级下量纲一致的均值。上层即使含统计词也不参与判定。
        head = name.rpartition(LAYER_SEP)[0]
        reported = []
        for c in others:
            h, _, leaf = c.rpartition(LAYER_SEP)
            if h != head or _measurement_unit(leaf) != unit:
                continue
            words = set(_name_tokens(_drop_unit_suffix(leaf)))
            if words & _MEAN_WORDS and not words.intersection(_ERROR_WORDS):
                reported.append(c)
        return "sem", reported
    if ambiguous_sem(name, others) is not None:
        return None, []
    kind: str | None = None
    for word, k in _ERROR_CJK:
        if word in name:
            kind = k
            break
    if kind is not None:
        localized = _without_redundant_error_suffix(name, kind)
        if localized != name:
            # 括号里的同义缩写不是测量名。不能让空的英文核心把中文测量名盖掉。
            localized_partners = _cjk_partners(localized, others)
            if localized_partners or not _name_tokens(localized):
                return kind, localized_partners
    tokens = _name_tokens(name)
    alone = len(tokens) == 1 and tokens[0] in _ERROR_ALONE
    if kind is None and alone:
        kind = _ERROR_WORDS[tokens[0]]
    partners: list[str] = []
    word_kind: str | None = None
    for t in tokens:
        if t in _ERROR_WORDS:
            # 误差列名里也可能带着均值词：分层表头拼出的「Mean volume (µm3) · STD」「…; average · Plpwt/y · SEM」（ADR 0246 / 0247 P1b）。
            # 两边都去掉均值词再比，不然搭档列去掉了 mean、误差列没去，永远对不上。去掉后什么都不剩（`mean_sd`）时照旧：那可能是「SD 的均值」这个量
            rest = [x for x in tokens if x != t]
            rest = [x for x in rest if x not in _MEAN_WORDS] or rest
            for other in others:
                ot = _name_tokens(other)
                core = [x for x in ot if x not in _MEAN_WORDS]
                if ((rest and core == rest) or (not rest and _MEAN_WORDS & set(ot))) and (
                    other not in partners
                ):
                    partners.append(other)
                    word_kind = word_kind or _ERROR_WORDS[t]
    if not partners:
        partners = _cjk_partners(name, others)
    if kind is None and not partners:
        word_kind, partners = _stem_error(name, tokens, others)
    if kind is None and not partners:
        kind, partners = _layer_error(name, others)
    if len(partners) == 1 and _other_chinese_quantity(name, partners[0]):
        return None, []
    return (kind or word_kind), partners


def _other_chinese_quantity(name: str, partner: str) -> bool:
    """`SEM 膜厚 (nm)` 只剩 `sem` 与单位记号可比，会凭单位相同配给 `宽度 (nm)`。SEM 写在中文量名前面、唯一的搭档却是另一个量时为真。"""
    if not re.search(r"(?<![A-Za-z])SEM[\s_\-]*[\u4e00-\u9fff]", name) or any(
        w in name for w, _k in _ERROR_CJK
    ):
        return False
    if any(w in partner for w, _k in _ERROR_CJK):
        return False
    mine = _without_mean([t for t in _measure_words(_drop_unit_suffix(name)) if t != "sem"])
    theirs = _without_mean(_measure_words(_drop_unit_suffix(partner)))
    return mine != theirs


def _paired_errors(stem: str, word: str, others: list[str]) -> tuple[str | None, list[str]]:
    """`C2 yield`、`C2-Error`、`C3 yield`、`C3-Error`：前面只有一个词时单看一对说不准（`relative_humidity` 与 `relative_error`），
    表里另有一对用同样的两个词（`yield` / `Error`）才算。"""
    pairs = {tuple(t) for o in others if len(t := _name_tokens(o)) == 2}
    paired = {w for s, w in pairs if s != stem and (s, word) in pairs and w not in _ERROR_WORDS}
    whats = [w for w in sorted(paired) if (stem, w) in pairs]
    if len(whats) != 1:
        return None, []
    found = [o for o in others if _name_tokens(o) == [stem, whats[0]]]
    return (_ERROR_WORDS[word], found) if len(found) == 1 else (None, [])


def _stem_error(name: str, tokens: list[str], others: list[str]) -> tuple[str | None, list[str]]:
    """`Log_total_X_SE` 配 `Log_total_X_ions`：误差词在最后，前面至少两个词，恰好只有一列以这几个词开头、后面再多一个词 → `(种类, [那一列])`；否则 `(None, [])`。
    多于一列时不猜；那一列自己带着误差词的不算。`se` 只认大写的 `SE`：`soil_total_Se` 是硒，不是标准误。"""
    if len(tokens) < 2 or tokens[-1] not in _ERROR_WORDS:
        return None, []
    if tokens[-1] == "se" and not name.rstrip().endswith("SE"):
        return None, []
    stem = tokens[:-1]
    if len(stem) == 1:
        return _paired_errors(stem[0], tokens[-1], others)
    found = [
        o
        for o in others
        if (ot := _name_tokens(o))[: len(stem)] == stem
        and len(ot) == len(stem) + 1
        and not _ERROR_WORDS.keys() & set(ot)
    ]
    return (_ERROR_WORDS[tokens[-1]], found) if len(found) == 1 else (None, [])


#: 分层表头里同一组下「这是统计附带的数」的最后一层：样本量、P 值（不是测量值）
_LAYER_STATS = frozenset({"n", "count", "p", "pvalue", "pval", "padj", "qvalue"})


def layer_of(name: str) -> tuple[str, str] | None:
    """分层表头拼出的列名 → `(前几层, 最后一层)`；没有分层 = None。"""
    head, sep, leaf = name.rpartition(LAYER_SEP)
    return (head, leaf.strip()) if sep and head and leaf.strip() else None


def layer_stat_leaf(leaf: str) -> bool:
    """最后一层是不是样本量 / P 值（`n`、`p-value`…）。"""
    return re.sub(r"[\s_.\-]+", "", leaf.lower()) in _LAYER_STATS


def _layer_error(name: str, others: list[str]) -> tuple[str | None, list[str]]:
    """分层表头里最后一层**整个就是**误差词的列（「0-II · SE」）→ `(种类, 同一组里可能被它修饰的列)`；不是 = `(None, [])`。
    `sem` / `se` / `std` / `ci` 有别的意思（扫描电镜、标准品），同一组里另有样本量 / P 值列才算；写成 `Se` 的是硒，不算。
    搭档可能不止一个（「Class B」与「Plants」），由调用方看取值再定（`ai_data_recipe._owners`）。"""
    here = layer_of(name)
    if here is None:
        return None, []
    head, leaf = here
    words = _name_tokens(leaf)
    if leaf == "Se" or len(words) != 1 or words[0] not in _ERROR_WORDS:
        return None, []
    mates = [(o, at[1]) for o in others if (at := layer_of(o)) is not None and at[0] == head]
    if words[0] not in _ERROR_ALONE and not any(layer_stat_leaf(x) for _o, x in mates):
        return None, []
    return _ERROR_WORDS[words[0]], [
        o
        for o, x in mates
        if not layer_stat_leaf(x) and not (len(t := _name_tokens(x)) == 1 and t[0] in _ERROR_WORDS)
    ]


#: 列名末尾括号里的**单位 / 缩写**（`(kPa)`、`（%）`、`[mg/L]`、`(SD)`）：括号内没有汉字。它不是测量量的名字——
#: 「标准差 (kPa)」没有写明修饰谁，「压力均值 (kPa)」的核心是「压力」。括号里是汉字的（「标准差（株高）」）才是在点名测量量，不去。
#: （与下划线后缀的单位表 `_UNIT_SUFFIX` 是两回事：那个管 `time_s` 这种写法的轴标签）
_BRACKET_TAIL = re.compile(
    r"\s*[(（\[【](?P<annotation>[^()（）\[\]【】\u4e00-\u9fff]*)[)）\]】]\s*$"
)


def _drop_unit_suffix(name: str) -> str:
    """去掉末尾的单位 / 缩写括号（见 `_BRACKET_TAIL`）；没有就原样。只去一层。"""
    return _BRACKET_TAIL.sub("", name, count=1)


# 单位门只认已知记号；普通括注（如 SD）仍不是单位。大小写和量级前缀有意义，不做换算。
_ERROR_UNIT_EXTRA = {"%": "%", "℃": "°C", "°C": "°C", "℉": "°F", "°F": "°F", "degF": "°F"}
_ERROR_UNIT_EXTRA.update({u: u for u in ("L", "mL", "uL", "N", "kN", "GPa", "hPa", "mbar", "psi")})


def _declared_error_unit(name: str) -> str | None:
    tail = _BRACKET_TAIL.search(name)
    if tail:
        annotation = tail["annotation"].strip().replace("µ", "u").replace("μ", "u")
        # 例如 mg/L。只归一化斜线周围的空白和已知记号的等价写法，不化简或换算。
        parts = [part.strip() for part in annotation.split("/")]
        units = [_ERROR_UNIT_EXTRA.get(part) or UNITS.get(part) for part in parts]
        if all(units):
            return "/".join(u for u in units if u is not None)
        # (SD) 等不是单位，前面仍可能有已登记的下划线单位（如 stress_sd_kPa (SD)）。
        name = name[: tail.start()]
    suffix = _UNIT_SUFFIX.match(name)
    return UNITS.get(suffix["unit"]) if suffix else None


def error_units_compatible(error: str, measure: str) -> bool:
    """只挡两列均有明确且不同的单位；缺一方时沿用旧判据。不将误差数值自动换算。"""
    # 配对已去掉的中英同义统计括注，也不能挡住它前面明确写出的单位。
    kind = next((kind for word, kind in _ERROR_CJK if word in error), None)
    if kind is not None:
        error = _without_redundant_error_suffix(error, kind)
    error_unit = _declared_error_unit(error)
    measure_unit = _declared_error_unit(_without_redundant_mean_suffix(measure))
    return error_unit is None or measure_unit is None or error_unit == measure_unit


def _cjk_core(name: str, words: tuple[str, ...]) -> str | None:
    """`name` 里含 `words` 之一 → 去掉末尾的单位括号、这个词（只去第一处）与连接符之后剩下的核心（可能是空串）；不含 = None。"""
    for w in words:
        if w in name:
            return _CJK_GLUE.sub("", _drop_unit_suffix(name).replace(w, "", 1)).casefold()
    return None


def _without_redundant_error_suffix(name: str, kind: str) -> str:
    m = _CJK_STAT_SUFFIX.search(name)
    if m and _ERROR_WORDS.get((m[1] or m[2]).lower()) == kind:
        return name[: m.start()]
    return name


def _without_redundant_mean_suffix(name: str) -> str:
    """有中文均值词时，末尾的同义英语括注不算单位或测量名。"""
    m = _CJK_STAT_SUFFIX.search(name)
    if m and (m[1] or m[2]).lower() in _MEAN_WORDS:
        stem = name[: m.start()]
        if any(word in stem for word in _MEAN_CJK):
            return stem
    return name


def _cjk_error_core(name: str) -> str | None:
    """有中文误差词时，返回其测量名核心；同义的括号缩写不算测量名。"""
    for word, kind in _ERROR_CJK:
        if word in name:
            return _cjk_core(_without_redundant_error_suffix(name, kind), (word,))
    return None


def _cjk_partners(name: str, others: list[str]) -> list[str]:
    """中文误差列的搭档（与英文那条同一个思路，判据只换成中文的词）：`标准差` ↔ `均值`、`产量标准差` ↔ `产量` / `产量均值` / `平均产量`。
    去掉误差词后**什么都不剩**时，搭档是名字里带均值词的列（中文的，或英文的 `mean` / `avg` / `average`）；剩下核心时，搭档是去掉均值词后
    核心相同的列。名字里只有「误差」这种说不清种类的词也照此找搭档（种类仍是 `unknown`）。"""
    rest = _cjk_error_core(name)
    if rest is None:
        return []
    out: list[str] = []
    for other in others:
        if other == name or _cjk_core(other, tuple(w for w, _ in _ERROR_CJK)) is not None:
            continue
        mean_core = _cjk_core(_without_redundant_mean_suffix(other), _MEAN_CJK)
        if rest:
            plain = _CJK_GLUE.sub("", _drop_unit_suffix(other)).casefold()
            ok = (mean_core is not None and mean_core == rest) or plain == rest
        else:
            ok = mean_core is not None or bool(_MEAN_WORDS & set(_name_tokens(other)))
        if ok and other not in out:
            out.append(other)
    # 光秃秃的「标准差」：表里恰好有一列就叫「均值」、其余都是另算的量（「平均相对差分」）时就是它；「产量均值」也可能是，仍算说不准
    exact = [o for o in out if _drop_unit_suffix(o).strip() in _MEAN_CJK]
    derived = [o for o in out if re.search(r"差分|差值|偏差|变异|系数|比率", o)]
    return exact if not rest and len(exact) == 1 and len(derived) == len(out) - 1 else out


def summary_name(name: str) -> bool:
    """整个列名就是一个汇总统计量（`Average`、`SE`、`均值`、`标准差`、`n`）。"""
    tokens = _name_tokens(name)
    if len(tokens) == 1:
        return tokens[0] in _MEAN_WORDS or tokens[0] in _ERROR_WORDS or tokens[0] in _LAYER_STATS
    return _drop_unit_suffix(name).strip() in (*_MEAN_CJK, *(w for w, _k in _ERROR_CJK))


def error_kind(name: str, others: list[str]) -> str | None:
    """这一列的名字是不是在说「我是误差量」（`sd` / `sem` / `ci` / `unknown`；不是 = None）。只看列名的**词**（驼峰与非字母数字处切开，
    不做子串匹配：`residue`、`used`、`semester` 不算），宁可认不出、不可认错（认错 = 把一列真的测量值悄悄踢出候选）：

    * 含中文词（标准差 / 标准误 / 置信区间 / 误差）→ 算；
    * 整个名字就是一个词，且在 `sd` / `stdev` / `stddev` / `stderr` / `err` / `error` 里 → 算；
    * 其它含误差词的名字（`mass_sd`、`SEM_depth`、单独的 `sem` / `se` / `std` / `ci`）→ 只有表里另有**它修饰的那一列**时才算：
      去掉这个词后剩下的词与某一列去掉 `mean` / `avg` / `average` 之后的词相同（`mass_sd` ↔ `mass`、`response_sem` ↔ `mean_response`）；
      去掉后什么都不剩时，要有一列的名字里带 `mean` / `avg` / `average`（`mean, sem`）。`SEM_depth_nm`（扫描电镜测的深度）、`Se`（硒）
      没有这样的搭档，不算。

    这只是名字上的线索：它让规则**不把这一列当测量值去画**，不替用户断定误差线的含义（名字只说 `err` 的记 `unknown`，绝不当成 SD）。"""
    return error_match(name, others)[0]


def _structure(
    header: list[str],
    rows: list[list[str]],
    per: dict[str, ColumnSummary],
    levels: dict[str, set[str]],
    parse=None,
    facts=None,
) -> tuple[str, dict[str, int], list[str], bool | None]:
    """`(layout, groups, id_like, repeats)`。全部保守：拿不准就 `unknown` / 空 / None，不猜。定义（一处，下面是实现）：

    * **groups**：列 kind 是 `text`（没有数、不是日期、没有 `nan`）、不同取值（去首尾空白、区分大小写）个数 `k` 满足
      `2 <= k <= MAX_GROUP_LEVELS`（12），且非空格子数 > `k`（有取值重复出现；全不同的是标签不是分组）。
      值 = `k`。数字编码的分组（`1 2 3`）与混合列不算——不猜。
    * **id_like**：`_id_name` 认的列名（线索一）**并且**这一列的非空值至少两种不同取值、整列是文字或全是整数
      （线索二；日期 / 混合 / 有小数的数不算）。只是线索，不代表真是个体。
    * **repeats**：没有 id_like 列 → `None`；有 → 任一 id_like 列「非空格子数 > 不同取值数」（某个编号出现在不止一行）为
      `True`，否则 `False`。
    * **layout**（按此顺序判，全不满足 = `unknown`）：
      `matrix` = 至少 3 列、第一列是文字且各行取值互不相同（行标签），其余列全是数、且其余列的表头集合 == 行标签集合
      （对称，如相关 / 混淆矩阵）；刻意很窄；
      `long` = 有 groups、没有混合列，且数值列恰有 1 或 2 个（一个值列，可再有一个 x / 时间列）；
      `wide` = 没有 groups、没有混合列，第一列是数 / 日期 / 互不相同的文字，其余**至少 2 列**全是数（行 = 位置，列 = 系列）。
      单个 y 的两列表 `x, y`、分组加多个数值列、带备注文字列的表，一律 `unknown`。"""
    parse = parse or legacy_parse_cell
    n = len(rows)
    if facts is None:
        facts = _row_facts(header, rows, per, parse)
    return _structure_from(header, per, levels, n, facts)


@dataclass
class _Facts:
    """`_structure` 要逐行才能知道的两类事实（小表从行数据算，大表扫描时边读边累计）：
    `first_labels`：第一列是否「每行都是文字、互不相同」——是则给出标签集合（大表超过 `STRUCTURE_SET_CAP` 个不同取值就不再收，按「不是」处理）；
    `ids[列名]`：名字像编号的列的 `(非空格子数, 不同取值数, 数值是否全是整数)`（大表不同取值超过上限时 `capped`：不同取值数按上限算，
    **不据此断言「有重复」**——拿不准的 `repeats` 不报 True）。"""

    first_labels: set[str] | None
    ids: dict[str, tuple[int, int, bool]]
    capped: frozenset[str] = frozenset()


def _row_facts(header, rows, per, parse) -> _Facts:
    n = len(rows)
    first_labels: set[str] | None = None
    first = header[0]
    if per[first].kind == "text" and per[first].nan == 0 and per[first].text_count == n:
        labs = [r[0].strip() for r in rows]
        if len(set(labs)) == n:
            first_labels = set(labs)
    col_of = {h: i for i, h in enumerate(header)}
    ids: dict[str, tuple[int, int, bool]] = {}
    for h in header:
        s = per[h]
        if not _id_name(h) or s.kind not in ("text", "numeric") or s.nan:
            continue
        vals = [r[col_of[h]].strip() for r in rows]
        vals = [v for v in vals if v]
        all_int = not (s.kind == "numeric" and not all(parse(v)[1].is_integer() for v in vals))
        ids[h] = (len(vals), len(set(vals)), all_int)
    return _Facts(first_labels, ids)


def _structure_from(header, per, levels, n, facts: _Facts):
    groups: dict[str, int] = {}
    for h in header:
        s = per[h]
        k = len(levels[h])
        if s.kind == "text" and s.nan == 0 and 2 <= k <= MAX_GROUP_LEVELS and s.text_count > k:
            groups[h] = k
    id_like: list[str] = []
    repeats: bool | None = None
    for h in header:
        if h not in facts.ids:
            continue
        nonempty, distinct, all_int = facts.ids[h]
        if not all_int or distinct < 2:
            continue
        id_like.append(h)
        repeats = bool(repeats) or (nonempty > distinct and h not in facts.capped)
    kinds = {h: per[h].kind for h in header}
    numeric = [h for h in header if kinds[h] == "numeric"]
    layout = "unknown"
    if "mixed" not in kinds.values():
        first = header[0]
        first_labels = facts.first_labels
        rest = header[1:]
        if (
            first_labels is not None
            and len(header) >= 3
            and all(kinds[h] == "numeric" for h in rest)
            and set(rest) == first_labels
        ):
            layout = "matrix"
        elif groups and len(numeric) in (1, 2):
            layout = "long"
        elif (
            not groups
            and len(rest) >= 2
            and all(kinds[h] == "numeric" for h in rest)
            and (kinds[first] in ("numeric", "date") or first_labels is not None)
        ):
            layout = "wide"
        elif (
            not groups
            and kinds[first] in ("numeric", "date")
            and sum(1 for h in rest if kinds[h] == "numeric") >= 2
            and all(kinds[h] in ("numeric", "text") for h in rest)
        ):
            # 宽表带文字备注列（取值每格不同的文字，不是分组）：备注列不参与「其余列全是数」的判断（ADR 0178 修订 2026-12-09）
            layout = "wide"
    return layout, groups, id_like, repeats


#: 一个工作簿最多逐表数行列的工作表个数（超出的只给名字，数字是 None）
SHEET_COUNT_MAX = 20


def xlsx_sheets(
    path: str | Path, *, counts: bool = False, max_counted: int | None = None
) -> list[dict] | None:
    """一个 XLSX 的工作表清单（工作簿里的顺序，隐藏表也列）；读不了回 None。每项 `{name, hidden, rows, columns, status, code}`。

    `counts=False`（默认）：只读工作簿目录、不读单元格，`rows` / `columns` / `status` / `code` 都是 None（= 没读）。
    `counts=True`：前 `max_counted`（缺省 `SHEET_COUNT_MAX`）张表各读一次，口径与整文件夹摘要（`profile_folder`）和 `propose` 读到的那张表同一份
    （`_summarize_book` + `parse_cell`）：`rows` 是数据行数（不含表头、全空行不算）、`columns` 是列数、`status` 是 `ok` / `unreadable`
    （`code` 是稳定错误码，此时行列数是 None）；超出 `max_counted` 的表四项仍是 None。
    `/api/ai/data-files` 给每个 XLSX 带上它。"""
    limit = SHEET_COUNT_MAX if max_counted is None else max_counted
    try:
        with xlsxread.XlsxBook(Path(path)) as book:
            out = []
            for n, info in enumerate(book.sheets):
                item = {
                    "name": info.name,
                    "hidden": bool(info.hidden),
                    "rows": None,
                    "columns": None,
                    "status": None,
                    "code": None,
                }
                if counts and n < limit:
                    try:
                        summ = _summarize_book(book, info.index, keep_rows=False, parse=parse_cell)
                        shape = (
                            summ.source_shape if summ.frequency else None
                        )  # 汇总过的表说原表的行列
                        rows, cols = shape or (summ.row_count, len(summ.columns))
                        item.update(rows=rows, columns=cols, status="ok")
                    except LevelRowUnsure:
                        item.update(
                            status="ok"
                        )  # 读得成，只等用户指认列名行：点开再问，不写「无法读取」
                    except (DataSourceError, xlsxread.XlsxError) as exc:
                        item.update(status="unreadable", code=exc.code)
                    except Exception:  # noqa: BLE001 —— 单张表的任何意外只是这一张读不了
                        item.update(status="unreadable", code="data_unreadable")
                out.append(item)
            return out
    except Exception:  # noqa: BLE001 —— 单个文件读不了只是不带清单，不拖垮列表
        return None


# --------------------------------------------------------------------------- 整文件夹摘要
#: 一次最多摘要多少张表（XLSX 每个工作表算一张）/ 最多记多少条跳过 / 最多看多少个目录项；超了标 `truncated`，不静默截断
MAX_PROFILE_TABLES = 20
MAX_PROFILE_SKIPPED = 50
#: 一次文件夹摘要里**大表**（> `SMALL_BYTES`）最多整份扫描多少字节（每份约 5 s / 100 MB）：超出的大表进 `skipped`（`data_too_large`，「这一轮没读」），
#: 用户显式选中的表不受限（`ai_data_propose.with_explicit_table`）。已缓存的扫描不另算时间，但仍计入，保持结果与缓存状态无关。
PROFILE_LARGE_BYTES = 1536 * 1024 * 1024
PROFILE_SCAN_MAX = 50_000


@dataclass(frozen=True)
class TableEntry:
    """文件夹里的一张表。`path` 是相对所选文件夹的 POSIX 路径；`summary` 不带行数据（见 `DataSummary`）。"""

    path: str
    sheet: str | None
    hidden: bool
    summary: DataSummary

    def to_dict(self) -> dict:
        return {"path": self.path, "hidden": self.hidden, **self.summary.to_dict()}


@dataclass(frozen=True)
class SkippedEntry:
    """读不了的文件（或 XLSX 里读不了的一张表）：`code` 是 `ERROR_CODES` 里的稳定码。"""

    path: str
    sheet: str | None
    code: str

    def to_dict(self) -> dict:
        return {"path": self.path, "sheet": self.sheet, "code": self.code}


@dataclass(frozen=True)
class FolderProfile:
    """`truncated_reason`：`tables`（表超过 `MAX_PROFILE_TABLES`）/ `skipped`（跳过项超过 `MAX_PROFILE_SKIPPED`）/
    `scan`（目录项超过 `PROFILE_SCAN_MAX`，没看完）；多个同时成立时取先发生的那个（`scan` 只在没有别的原因时才记）。"""

    tables: tuple[TableEntry, ...]
    skipped: tuple[SkippedEntry, ...]
    truncated: bool
    truncated_reason: str | None

    def to_dict(self) -> dict:
        return {
            "tables": [t.to_dict() for t in self.tables],
            "skipped": [k.to_dict() for k in self.skipped],
            "truncated": self.truncated,
            "truncated_reason": self.truncated_reason,
        }


def profile_folder(root: str | Path, header_rows: dict[str, int] | None = None) -> FolderProfile:
    """一个文件夹里全部表（`.csv` / `.tsv` / `.tab` / `.xlsx`，后缀大小写不敏感）的受控摘要。

    `header_rows`：`{相对路径: 表头物理行号}`，调用方按文件指定「每列名字在第几行」；键只和遍历结果逐字比对（不拼路径）。
    文本格式（含 `.txt` / `.dat` / `.asc`）一律经 `read_text_table`；单元格规则认千分位。

    后缀不在名单里、但内容是表 / 工作簿的文件也列（`walk_data_files`，有嗅探个数上限，超了 `truncated_reason == "scan"`；按内容认出来的文件整份读下来
    其实不是表 / 是二进制 / 是空的，直接不列）；读法一律取自 `table_kind`。

    遍历规则就是 `discover.walk_files`（与 `/api/ai/data-files` 同一份：隐藏 / `PRUNE_DIRS` 剪枝、不跟随链接）；按相对
    POSIX 路径排序，XLSX 内按工作簿里的表顺序（隐藏表也列，`hidden=True`）。`.xls` / `.xlsb` 进 `skipped`
    （`data_excel_unsupported`）；Excel 的锁文件 `~$*` 不是数据，不列。单个文件 / 工作表读不了只进 `skipped`
    （相对路径 + 稳定码），不让整个文件夹失败。不执行、不写任何东西；`root` 不是目录 → `data_not_found`。"""
    base = Path(root)
    if not base.is_dir():
        raise DataSourceError("data_not_found")
    found, scan_truncated = walk_data_files(base, scan_max=PROFILE_SCAN_MAX)
    found = sorted(f for f in found if not Path(f[0]).name.startswith("~$"))
    tables: list[TableEntry] = []
    skipped: list[SkippedEntry] = []
    reason: str | None = None

    def skip(rel: str, sheet: str | None, code: str) -> bool:
        """记一条跳过；记满了返回 False（调用方停）。"""
        nonlocal reason
        if len(skipped) >= MAX_PROFILE_SKIPPED:
            reason = reason or "skipped"
            return False
        skipped.append(SkippedEntry(rel, sheet, code))
        return True

    large_read = 0
    for rel, _size in found:
        if len(tables) >= MAX_PROFILE_TABLES:
            reason = "tables"
            break
        p = base / rel
        suffix = p.suffix.lower()
        kind = table_kind(
            p
        )  # 后缀在名单里就是后缀说了算；不在名单里的是按内容认出来的（见 `walk_data_files`）
        if kind not in ("xlsx", "legacy") and _size > SMALL_BYTES:
            large_read += _size
            if large_read > PROFILE_LARGE_BYTES:
                if not skip(rel, None, "data_too_large"):
                    break
                continue
        if kind == "legacy":
            if not skip(rel, None, "data_excel_unsupported"):
                break
            continue
        if kind == "xlsx":
            try:
                book = xlsxread.XlsxBook(p)
            except xlsxread.XlsxError as exc:
                if not skip(rel, None, exc.code):
                    break
                continue
            except Exception:  # noqa: BLE001 - 单个文件的任何意外都不该拖垮整个文件夹
                if not skip(rel, None, "data_unreadable"):
                    break
                continue
            with book:
                for info in book.sheets:
                    if len(tables) >= MAX_PROFILE_TABLES:
                        reason = "tables"
                        break
                    try:
                        summ = _summarize_book(book, info.index, keep_rows=False, parse=parse_cell)
                    except (DataSourceError, xlsxread.XlsxError) as exc:
                        if not skip(rel, info.name, exc.code):
                            break
                        continue
                    except Exception:  # noqa: BLE001
                        if not skip(rel, info.name, "data_unreadable"):
                            break
                        continue
                    tables.append(TableEntry(rel, info.name, info.hidden, summ))
            if reason:
                break
            continue
        try:
            info = read_text_table(
                p, header_row=(header_rows or {}).get(rel), keep_rows=False, use_cache=True
            )
        except Exception:  # noqa: BLE001 - 单个文件的任何意外都不该拖垮整个文件夹
            info = TextTable("unreadable", code="data_unreadable")
        if info.summary is None:
            if info.code == "data_not_table":
                continue  # README / 清单这类散文不是数据，不当成「读不了的数据」占名额
            if suffix not in _SUFFIX_KIND and info.code in NOT_DATA_CODES:
                continue  # 按内容认出来的文件，整份读下来其实是二进制 / 空的：不是数据文件，不列、不报错
            if not skip(rel, None, info.code or "data_header_invalid"):
                break
            continue
        tables.append(TableEntry(rel, None, False, info.summary))
    if reason is None and scan_truncated:
        reason = "scan"
    return FolderProfile(tuple(tables), tuple(skipped), reason is not None, reason)


# --------------------------------------------------------------------------- 数值列里夹着的文字格：读表时套的规则
def km_curves(header, rows, x, ys):
    """逐个个体的记录 → 每组一条 Kaplan–Meier 曲线 `(时间, 生存率, 删失时间, 删失处的生存率, 个体数)`。
    一行一个个体：`x` 是时间（≥ 0），`ys` 里恰好一列有值，1 = 事件、0 = 删失。同一时刻先算事件、再移除删失；从 (0, 1) 起，
    延伸到该组最后一次观察。与表头逐格相同的行（表里重复写的表头）和空行不是个体；别的不合格行直接报错，不悄悄丢。
    **这是运行时函数**：父进程算期望值与生成的脚本调用同一份源码。"""
    xi = header.index(x)
    yis = [header.index(y) for y in ys]
    seen = [{} for _ in ys]
    for row in rows:
        cells = [c.strip() for c in row]
        if cells == list(header) or not any(cells):
            continue
        kind, t = parse_cell(cells[xi])
        have = [(j, parse_cell(cells[i])) for j, i in enumerate(yis) if cells[i]]
        if kind != "numeric" or not 0 <= t < math.inf or len(have) != 1:
            raise ValueError(f"not one record per row: {cells}")
        j, (value_kind, event) = have[0]
        if value_kind != "numeric" or event not in (0, 1):
            raise ValueError(f"not an event (1) or censored (0) mark: {cells}")
        at = seen[j].setdefault(t, [0, 0])
        at[0 if event == 1 else 1] += 1
    out = []
    for counts in seen:
        total = at_risk = sum(d + c for d, c in counts.values())
        level = 1.0
        times, surv, censor_times, censor_surv = [0.0], [1.0], [], []
        for t in sorted(counts):
            events, censored = counts[t]
            if events:
                level *= 1 - events / at_risk
            times.append(t)
            surv.append(level)
            if censored:
                censor_times.append(t)
                censor_surv.append(level)
            at_risk -= events + censored
        out.append((times, surv, censor_times, censor_surv, total))
    return out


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
                # 分不清是 36% 还是 0.36% 的格子不取数（只能由用户在 map 里写明）
                if how == "extract" and not isinstance(r[i], UnscaledCell)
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


# --------------------------------------------------------------------------- 水平很多的分组列（子集）
def many_levels(header, rows, per, levels) -> dict[str, int]:
    """水平很多的文字分组列 → 不同取值个数（**客观条件的唯一实现**：摘要、配方校验、列角色挑选都读 `DataSummary.many`）。

    条件（全部满足才算）：列 kind 是 `text`（没有数、没有日期、没有 `nan`）、不同取值（去首尾空白、区分大小写）个数 `k` 满足
    `MAX_GROUP_LEVELS < k <= MAX_MANY_LEVELS`、文字格数 >= `MANY_MIN_ROWS_PER_LEVEL` × `k`（平均每个水平至少两行：物种 / 菌株 / 样品名有这样的重复；
    样品编号 / 文件名每个水平一行，是标签不是分组）。`levels` 是 `_summarize` 收的水平集合（最多收到 `MAX_GROUP_LEVELS + 1` 个，长度超过上限即「多」），
    只对已经「多」的列再数一遍，数到超过 `MAX_MANY_LEVELS` 就停。只看小表的行数据；大表没有行数据，得到空。规则从不用它——只有被点名才进。"""
    out: dict[str, int] = {}
    if not rows:
        return out
    for j, h in enumerate(header):
        s = per[h]
        if s.kind != "text" or s.nan or len(levels[h]) <= MAX_GROUP_LEVELS:
            continue
        seen: set[str] = set()
        n = 0
        for r in rows:
            cell = r[j]
            if parse_cell(cell)[0] != "text":
                continue
            n += 1
            seen.add(cell.strip())
            if len(seen) > MAX_MANY_LEVELS:
                break
        k = len(seen)
        if k <= MAX_MANY_LEVELS and n >= MANY_MIN_ROWS_PER_LEVEL * k:
            out[h] = k
    return out


def label_levels(header, rows, per) -> dict[str, int]:
    """「每行一个名字」且名字很多的文字列 → 名字个数（**客观条件的唯一实现**：摘要、配方校验、列角色挑选都读 `DataSummary.labels`）。

    条件（全部满足才算）：列 kind 是 `text`（没有数、没有日期、没有 `nan`）、非空文字格（去首尾空白）**互不相同**、个数 `k` 满足 `MAX_RANK_KEEP` < `k` <= `MAX_MANY_LEVELS`
    （30 个以内是竖向排序图的事，`ai_data_recipe._label_columns`；200 个以上不出图）。只看小表的行数据；大表没有行数据，得到空。"""
    out: dict[str, int] = {}
    if not rows:
        return out
    for j, h in enumerate(header):
        if per[h].kind != "text" or per[h].nan:
            continue
        seen: set[str] = set()
        n = 0
        for r in rows:
            cell = r[j]
            if parse_cell(cell)[0] != "text":
                continue
            n += 1
            seen.add(cell.strip())
            if len(seen) > MAX_MANY_LEVELS:
                break
        if len(seen) == n and MAX_RANK_KEEP < n <= MAX_MANY_LEVELS:
            out[h] = n
    return out


_SERIAL_TAIL = re.compile(r"(.*?)([0-9]+)", re.S)


def serial_like(names) -> bool:
    """这一列名字（**按表里的行序**）是不是「编号」：共同的前缀 + 一个十进制数字尾巴，尾巴从某个数起**逐行恰好加 1**，写法前后一致（补零的位数一致，或都不补零）。
    `run_001` … `run_120`、`s1` … `s97` 是；`run_001, run_002, run_004`（缺号）、行序被打乱的编号、前缀不同、没有数字尾巴的都**不是**——**宁可放过、不错拒**
    （维护者 2026-12-04 的决定）：把编号按数值排序会打乱编号的顺序，所以只拦「确实在按行序数数」的列。少于 3 个名字谈不上（False）。
    **唯一实现**：横向排序点图的 `x_serial_like`（`ai_data_recipe`）读它。"""
    names = [n.strip() for n in names if isinstance(n, str) and n.strip()]
    if len(names) < 3:
        return False
    tails = []
    for n in names:
        m = _SERIAL_TAIL.fullmatch(n)
        if m is None:
            return False
        tails.append(m.groups())
    prefix = tails[0][0]
    if any(p != prefix for p, _t in tails):
        return False
    first = tails[0][1]
    width = len(first) if len(first) > 1 and first.startswith("0") else 0
    start = int(first)
    return all(t == f"{start + i:0{width}d}" for i, (_p, t) in enumerate(tails))


def keep_name_ok(name, limit: int = MAX_KEEP_NAME) -> bool:
    """这个水平名能不能进「只画这几个水平」：非空字符串、不超过 `limit`（缺省 `MAX_KEEP_NAME`；横向排序点图用 `MAX_RANK_NAME`）个字符、没有控制字符、首尾没有空白（单元格比较前先 `strip`）。"""
    return (
        isinstance(name, str)
        and 0 < len(name) <= limit
        and name == name.strip()
        and not any(unicodedata.category(c).startswith("C") for c in name)
    )


def level_stats(columns, rows, group: str, y: str, name_limit: int = MAX_KEEP_NAME) -> list[dict]:
    """被点名的分组列每个水平的统计，**按缺省顺序**排好（「峰值最大的前 8 个」的唯一实现；父进程算默认选中与响应里的清单都读它）：
    `[{name, rows, peak, selectable}]`。`rows` = 该水平在表里的行数（分组格去首尾空白后相同的算同一水平；空格子不是水平）；`peak` = 该水平在 `y` 列上的
    最大**有限**数值（`parse_cell` 判，空 / NaN / 文字格不计；全是负数就是最不负的那个；一个有限值都没有 = None）；`selectable` = 水平名能进配方（`keep_name_ok`）。
    缺省顺序：有峰值的在前（峰值降序）→ 行数降序 → 水平名 `casefold` 字典序 → 原样字符串（决定性）；没有峰值的排在最后，同样按行数 / 名字。
    多个 y 时调用方传第一条 y。"""
    gi, yi = columns.index(group), columns.index(y)
    count: dict[str, int] = {}
    peak: dict[str, float | None] = {}
    for r in rows:
        name = r[gi].strip()
        if not name:
            continue
        count[name] = count.get(name, 0) + 1
        kind, v = parse_cell(r[yi])
        if kind == "numeric":
            cur = peak.get(name)
            peak[name] = v if cur is None or v > cur else cur
        else:
            peak.setdefault(name, None)
    out = [
        {
            "name": n,
            "rows": count[n],
            "peak": peak.get(n),
            "selectable": keep_name_ok(n, name_limit),
        }
        for n in count
    ]
    out.sort(
        key=lambda d: (
            d["peak"] is None,
            -(d["peak"] if d["peak"] is not None else 0.0),
            -d["rows"],
            d["name"].casefold(),
            d["name"],
        )
    )
    return out


def default_group_keep(stats: list[dict], limit: int = MAX_KEEP_LEVELS) -> list[str]:
    """缺省画哪几个水平：`level_stats` 的顺序里前 `limit` 个**有峰值、水平名能进配方**的（没有任何有限值的水平没东西可画，不进缺省选中）。"""
    return [d["name"] for d in stats if d["peak"] is not None and d["selectable"]][:limit]


#: 「单位列」的列名（去首尾空白与两端下划线、`casefold` 之后整词相等）：`level_stats` 之外判「各取值的量纲是否明显不同」的唯一依据（`mixed_units`）。
#: 只认名字明说自己是单位的列——不按取值猜（`K` / `eV` 这样的短文本与别的文字列分不开）
UNIT_COLUMN_NAMES = frozenset({"unit", "units", "uom", "单位", "计量单位"})


def unit_column(columns, skip=()) -> str | None:
    """表里名字明说自己是单位的列（`UNIT_COLUMN_NAMES`；`skip` 里的列——分组列 / 纵轴——不算），最左的那一个；没有 = None。"""
    for c in columns:
        if c not in skip and str(c).strip().strip("_").casefold() in UNIT_COLUMN_NAMES:
            return c
    return None


def mixed_units(columns, rows, group: str, y: str, keep) -> bool:
    """被点名的分组列（水平很多）里，缺省要画的那几个水平（`keep`）在**同一张图里是不是各用各的单位**：表里有名字明说是单位的列（`unit_column`），
    而这几个水平的行（`y` 有有限数值的）上写着的非空单位（去首尾空白、`casefold`）**至少两种不同**。单位格是空的不算（没写就不知道，不猜）；只有一种单位、
    没有单位列都是 False。**保守**：量级差得多（`1e4` 对 `1`）本身不算——同一种单位下各物种的计数也能差几十倍。只在用户还没点选水平时用（用户点名的水平照常画）。"""
    names = [c for c in columns if c not in (group, y)]
    unit = unit_column(names)
    if unit is None or group not in columns or y not in columns:
        return False
    gi, yi, ui = columns.index(group), columns.index(y), columns.index(unit)
    wanted = set(keep)
    seen: set[str] = set()
    for r in rows:
        if r[gi].strip() not in wanted or parse_cell(r[yi])[0] != "numeric":
            continue
        u = r[ui].strip().casefold()
        if u:
            seen.add(u)
            if len(seen) >= 2:
                return True
    return False


def apply_group_keep(header, rows, col, keep):
    """「只画分组列的这几个水平」读表后的处理：只留下 `col` 那一格（去首尾空白）在 `keep` 里的行，原来的顺序不变；空格子 / 别的水平的行都不留。
    只在这次读到的内存里的副本上做，不碰文件。**这是运行时函数**：父进程算期望值 / 校验与生成的脚本调用同一份源码。"""
    i = list(header).index(col)
    wanted = set(keep)
    return [r for r in rows if r[i].strip() in wanted]


#: 名字像编号的文字列当类别横轴：每个取值至少这么多行。2 行多半是配对（同一个体两个条件各一次），仍按编号处理。
ID_AXIS_MIN_ROWS = 3


def id_axis_columns(header, rows, groups, id_like) -> list[str]:
    """名字像编号（`Sample`）、其实装着分组名的文字列：是分组列（`groups`：2–`MAX_GROUP_LEVELS` 个取值），且每个取值都出现至少
    `ID_AXIS_MIN_ROWS` 行。只说明「被点名时可以当类别横轴」，规则自己从不拿它当横轴或分组。"""
    out = []
    for h in id_like:
        if h in groups:
            j = header.index(h)
            seen = Counter(v for r in rows if (v := r[j].strip()))
            if min(seen.values(), default=0) >= ID_AXIS_MIN_ROWS:
                out.append(h)
    return out


# --------------------------------------------------------------------------- 整数编码的类别列
def numcat_levels(header, rows, per, id_like) -> dict[str, int]:
    """整数编码、可当类别用的列 → 不同取值个数（**客观条件的唯一实现**：摘要、配方校验、列角色挑选、模型采纳都读 `DataSummary.numcat`）。

    条件（全部满足才算）：列 kind 是 `numeric`（有数、没有文字格；没有 `nan`；日期 / 混合列不算）、非空值**全是整数**（`3.0` 算、`1.5` 不算；
    负数可以：`-1 / 0 / 1` 的编码是常见的）、不同取值（按整数值，`1` / `1.0` / `01` 同一个）满足 `2 <= k <= NUMCAT_MAX_LEVELS`、
    非空格子数 > `k`（至少一个取值重复出现——每行都不同的是编号 / 测量值，不是类别）、不是 `id_like` 列（名字 / 结构像编号的整数列——批次、样本号——
    与文字编号一样不当分组）。空格子不算取值，那一行画图时跳过（同文字分组的空格子）。只看小表的行数据；大表没有行数据，得到空。"""
    out: dict[str, int] = {}
    if not rows:
        return out
    for j, h in enumerate(header):
        s = per[h]
        if s.kind != "numeric" or s.nan or h in id_like:
            continue
        seen: set[int] = set()
        n = 0
        ok = True
        for r in rows:
            cell = r[j]
            if not cell.strip():
                continue
            kind, v = parse_cell(cell)
            if kind != "numeric" or not v.is_integer() or abs(v) >= 1e15:
                ok = False
                break
            seen.add(int(v))
            n += 1
        if ok and 2 <= len(seen) <= NUMCAT_MAX_LEVELS and n > len(seen):
            out[h] = len(seen)
    return out


# --------------------------------------------------------------------------- 数值列：像条件 / 顺序，还是像测量
#: `levels`：不同取值个数的上限（剂量 / 时间点这样落在离散网格上的取值；再多更像测量值）、每个取值至少出现几次，以及平均每个取值至少对应几行
#: （`取值数 * DESIGN_LEVEL_AVG_REPEATS <= 行数`：连续测量值偶尔有重复，不会每个取值都反复出现）
DESIGN_MAX_LEVELS = 50
DESIGN_LEVEL_MIN_REPEATS = 2
DESIGN_LEVEL_AVG_REPEATS = 4
#: 缺格（空 / `nan`）占整列的比例超过它就不判（与 `numeric_like` 的文字格阈值同一个数）
DESIGN_MAX_MISSING = 0.2
#: `block`：够长的块（至少这么多行）里的行要占整列的这个比例以上；短块在随机数据里到处都是，个别个体少测一两次（ChickWeight 里有的小鸡只有 2 行）不该让整列失格
DESIGN_BLOCK_MIN_LEN = 3
DESIGN_BLOCK_LONG_SHARE = 0.9
#: `block`：够长的块里至少这么多个不同取值（块内按行不减；同一个时间点可以有几个重复测量）
DESIGN_BLOCK_MIN_DISTINCT = 3
#: `block`：够长的块里，从同一个值起头的块要占这个比例以上（每个个体都从时间 0 起；一个测量值（体重）逐个体随时间增长，起点各不相同）
DESIGN_BLOCK_SAME_START = 0.8
#: `block`：除第一块外，每个够长的块里至少这个比例的不同取值也在别的块里出现过（各个个体测的是同一套时间点；一个测量值只会巧合地撞上一两个值，起点那个 1.00 回落后再出现一次不算）。
#: 比例恰好等于它算过（边界归 block），低于它不是（ADR 0178 修订 2026-12-09）
DESIGN_BLOCK_SHARED = 0.5


def _same_start(blocks: list[list[float]]) -> bool:
    starts: dict[float, int] = {}
    for b in blocks:
        starts[b[0]] = starts.get(b[0], 0) + 1
    return max(starts.values()) >= DESIGN_BLOCK_SAME_START * len(blocks)


def design_kind(values: list[float]) -> str | None:
    """一列数值（按行序、全部有限）的取值结构 → `block` / `monotone_levels` / `levels` / None（像测量）。**只看取值，不看列名**：

    * `block`：把整列按「下降处」切成块（相邻两行后一个更小就另起一块，所以块内按行不减、允许同一个取值重复几行）：至少 2 块、够长的块（`DESIGN_BLOCK_MIN_LEN` 行以上）里的行占整列
      `DESIGN_BLOCK_LONG_SHARE` 以上、每个够长的块至少 `DESIGN_BLOCK_MIN_DISTINCT` 个不同取值、**同一个起点值**的块占够长的块的 `DESIGN_BLOCK_SAME_START` 以上
      （个体各自从时间 0 开始；测量值随时间增长，起点各不相同）、整列不同取值个数 < 行数、**且除第一块外每个够长的块里至少 `DESIGN_BLOCK_SHARED` 比例的不同取值在别的块里也出现**（块与块之间共享同一套取值——各个个体的同一套时间点；只有起点那一个值重复不算）。
    * `levels`：不同取值 2–`DESIGN_MAX_LEVELS` 个、平均每个取值至少对应 `DESIGN_LEVEL_AVG_REPEATS` 行、每个取值至少出现 `DESIGN_LEVEL_MIN_REPEATS` 次（几个剂量 / 时间点各做若干次）。
    * `monotone_levels`：满足 `levels` 且整列按行不减（按组排好序的编号 / 剂量）。

    **没有「整列单调就是条件」这一条**（2026-11-27 撤掉）：递增的测量值（累积量、按产率排过序的读数）与真正的递增横轴、递减的真横轴（红外波数）与随剂量下降的响应，
    单列上结构相同、分不开，宁可不判。"""
    n = len(values)
    if n < 2 * DESIGN_BLOCK_MIN_LEN:
        return None
    distinct = set(values)
    levels_ok = False
    if 2 <= len(distinct) <= DESIGN_MAX_LEVELS and len(distinct) * DESIGN_LEVEL_AVG_REPEATS <= n:
        counts: dict[float, int] = {}
        for v in values:
            counts[v] = counts.get(v, 0) + 1
        levels_ok = min(counts.values()) >= DESIGN_LEVEL_MIN_REPEATS
    kind = _ordered_kind(values)
    if kind == "block":
        return kind
    if kind == "monotone" and levels_ok:
        return "monotone_levels"  # 按组排好序的编号 / 剂量（每个取值连着出现好几行）
    return "levels" if levels_ok else None


def _ordered_kind(values: list[float]) -> str | None:
    """`design_kind` 里「按行递增」的两种（`block` / `monotone`）。"""
    n = len(values)
    distinct = set(values)
    cuts = [i for i in range(1, n) if values[i] < values[i - 1]]
    if not cuts:
        return "monotone" if len(distinct) >= 3 else None
    edges = [0, *cuts, n]
    blocks = [values[a:b] for a, b in zip(edges, edges[1:], strict=False)]
    long_blocks = [b for b in blocks if len(b) >= DESIGN_BLOCK_MIN_LEN]
    if (
        len(blocks) >= 2
        and len(distinct) < n
        and sum(len(b) for b in long_blocks) >= DESIGN_BLOCK_LONG_SHARE * n
        and all(len(set(b)) >= DESIGN_BLOCK_MIN_DISTINCT for b in long_blocks)
        and _same_start(long_blocks)
        and _blocks_share_values(blocks)
    ):
        return "block"
    return None


def _blocks_share_values(blocks: list[list[float]]) -> bool:
    """`block` 的「块间共享同一套取值」：除第一块外，每个够长的块里至少 `DESIGN_BLOCK_SHARED` 比例的不同取值，在**别的块**里也出现过。
    只有一个值重复（回落后又从同一个起点值起头）不够——那是测量值的巧合，不是各个个体的同一套时间点。"""
    for i, b in enumerate(blocks):
        if i == 0 or len(b) < DESIGN_BLOCK_MIN_LEN:
            continue
        mine = set(b)
        others: set[float] = set()
        for j, o in enumerate(blocks):
            if j != i:
                others.update(o)
        if len(mine & others) < DESIGN_BLOCK_SHARED * len(mine):
            return False
    return True


def design_kinds(header, rows, per, id_like, row_index) -> dict[str, str]:
    """每个「纯数值、不是编号 / 行号」的列的 `design_kind`（只收有结果的）。缺格 / `nan` 不参与（缺的那几行跳过，按剩下的行序判），缺得多（超过 `DESIGN_MAX_MISSING`）的列不判
    ——横轴上缺一格不该让整列失去「像条件」的资格（那一行本来就画不了）。只用小表 v2 的行数据；没有行数据得到空。"""
    out: dict[str, str] = {}
    if not rows:
        return out
    for j, h in enumerate(header):
        s = per[h]
        if s.kind != "numeric" or h in id_like or h in row_index:
            continue
        if (s.empty + s.nan) > DESIGN_MAX_MISSING * len(rows):
            continue
        vals = [v for kind, v in (parse_cell(r[j]) for r in rows) if kind == "numeric"]
        k = design_kind(vals)
        if k is not None:
            out[h] = k
    return out


#: 整个列名都在说「摆在哪里」（`pos_y`、`Well row`、`Plot no`、`孔位`）；`column temperature` 这类只是带到这个词的不算。
#: 光一个 `position` / `row` / `位置` 不算（按随机顺序测几个位置时它就是横轴）——宁可漏判
_PLACE_WORDS = frozenset(("pos", "position", "row", "col", "column", "well", "lane", "plot"))
_PLACE_AXES = frozenset(("x", "y", "no", "num", "number", "index"))
_PLACE_ALONE = frozenset(("well", "lane"))
_PLACE_COORD = re.compile(
    r"(?:pos|position)[\W_\d]*[xy]|[xy][\W_\d]*(?:pos|position)|位置[ _]*[xy]", re.I
)
_PLACE_CJK = re.compile(r"(?:孔位|排号|列号|行号)[ _]*[XYxy]?|位置[ _]*[XYxy]")
#: 计数列要列名里有这些**每条记录自己的次数 / 个数**才认：只看分布会认进剂量、时间，光凭 `count` / `number of …` 会认进层数、脉冲数、接种细胞数
_COUNT_WORDS = frozenset(
    "gravidity parity pregnancies births abortions miscarriages children siblings "
    "admissions hospitalizations relapses episodes comorbidities falls".split()
)
#: 名字里带这些词的是时间、剂量或安排好的处理次数，即使像计数也不认
_TREATMENT_WORDS = frozenset(
    "time times day days week weeks month months year years hour hours dose doses cycle cycles "
    "passage passages injection injections treatment treatments wash washes round rounds "
    "visit visits session sessions trial trials exposure exposures generation generations".split()
)
_COUNT_CJK = re.compile(r"孕次|产次|胎次|流产次数|住院次数|子女数|孩子数|兄弟姐妹数")
#: 像计数：至少这么多条记录、这么多个取值，最多的取值至少是最少的这么多倍（安排好的处理水平大体均衡）
TALLY_MIN_ROWS = 20
TALLY_MIN_LEVELS = 3
TALLY_SKEW = 4


def attribute_columns(header, rows, design, groups, layout) -> list[str]:
    """`levels`（无序的重复取值）里不是实验条件的列：摆放位置（看列名），或每条记录各自的计数（列名像计数，且从 0 / 1 起的整数、各取值条数很不均衡）。
    带轴的位置（`pos_x`、`位置X`）分不清是孔板位置还是扫描坐标：表里另有文字分组可比时才算摆放位置，否则它可能就是自变量。
    宽表的第一列不判：它按约定是横轴、其余是系列，去掉它只会剩下系列互画。"""
    out = []
    for j, h in enumerate(header):
        if design.get(h) != "levels" or (layout == "wide" and j == 0):
            continue
        words = {w for w in re.split(r"[\W_\d]+", h.lower()) if w}
        place = words & _PLACE_WORDS and words <= _PLACE_WORDS | _PLACE_AXES
        if (place and (len(words) > 1 or words <= _PLACE_ALONE)) or _PLACE_CJK.fullmatch(h):
            if groups or not _PLACE_COORD.fullmatch(h):
                out.append(h)
            continue
        named = words & _COUNT_WORDS or _COUNT_CJK.search(h)
        if not named or words & _TREATMENT_WORDS:
            continue
        seen = Counter(v for kind, v in (parse_cell(r[j]) for r in rows) if kind == "numeric")
        if (
            sum(seen.values()) >= TALLY_MIN_ROWS
            and len(seen) >= TALLY_MIN_LEVELS
            and min(seen) in (0, 1)
            and all(v == int(v) for v in seen)
            and max(seen.values()) >= TALLY_SKEW * min(seen.values())
        ):
            out.append(h)
    return out


#: 等距网格：至少这么多行（与趋势至少要有的不同 x 个数 `ai_data_recipe.MIN_X_TREND` 同一个数）；相邻差值与首个差值的相对误差上限
GRID_MIN_ROWS = 3
GRID_REL_TOL = 1e-9


def grid_values(values: list[float]) -> bool:
    """一列数值（按行序、全部有限）是不是等距网格：严格单调（升或降，所以每个取值只出现一次）、至少 `GRID_MIN_ROWS` 个、相邻差值恒定（与首个差值的差不超过 `GRID_REL_TOL` × |首个差值|）。
    **只看取值，不看列名**；等距的测量值（按固定步长排好的读数）同样满足——所以它只是证据，不单独成立。"""
    n = len(values)
    if n < GRID_MIN_ROWS:
        return False
    d0 = values[1] - values[0]
    if d0 == 0:
        return False
    up = d0 > 0
    tol = GRID_REL_TOL * abs(d0)
    for i in range(1, n):
        d = values[i] - values[i - 1]
        if (d > 0) != up or abs(d - d0) > tol:
            return False
    return True


def grid_columns(header, rows, per, id_like, row_index) -> list[str]:
    """每个「纯数值、不是编号 / 行号」的列里满足 `grid_values` 的（表里的列顺序）。缺格 / `nan` 不参与，缺得多（超过 `DESIGN_MAX_MISSING`）的列不判（与 `design_kinds` 同口径）；
    没有行数据得到空。"""
    out: list[str] = []
    if not rows:
        return out
    for j, h in enumerate(header):
        s = per[h]
        if s.kind != "numeric" or h in id_like or h in row_index:
            continue
        if (s.empty + s.nan) > DESIGN_MAX_MISSING * len(rows):
            continue
        vals = [v for kind, v in (parse_cell(r[j]) for r in rows) if kind == "numeric"]
        if grid_values(vals):
            out.append(h)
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


def apply_stack(
    header,
    rows,
    cols,
    value_name,
    cat_name,
    x=None,
    labels=None,
    x_name=None,
    errs=None,
    factors=None,
    keep_gaps=True,
):
    """「把这几列当分组」读表后的转换（宽表 → 长表，只在内存里的副本上做，不碰文件）：返回 `([value_name, cat_name], 行)`——一列「值」、一列「类别」（= 原来的列名原文）。
    **按列逐列**取（先 `cols[0]` 的全部、再 `cols[1]` 的……），所以类别的首次出现顺序恒等于 `cols` 的顺序，与哪一行先有值无关；只取数值格（空格子 / `nan` 不是观测，
    那一格不产生行），值保留去首尾空白的原文（之后与别的路径一样由 `parse_cell` 解析）。其余列不进结果。**这是运行时函数**：父进程算期望值与生成的脚本调用同一份源码。
    「几列是同一个条件的重复测量」时多两项：`labels`（与 `cols` 等长，每列属于哪个条件；只有一个条件时结果里不出现类别列）、`x`（横轴列，原样带在每行最前面）；
    有横轴时，一个条件在某一行的几次重复全空，那一行在长表里留一条空值（缺失照旧是缺失，线在那里断开）。
    并排、独立表段附带的占位空格不是共同时间轴的缺测（keep_gaps=False）。
    `errs`（与 `cols` 等长，每个系列自己的误差列）：每行一个 `[x, 值, 误差, 系列]`，误差列叫 `error`；值空着的格子不进长表。
    `factors`（与 `cols` 等长，列名写成「条件 | 组别」时的条件）：每行一个 `[条件, 值, 组别]`，条件列叫 `x_name`；
    这时 `x` 给了 = 组别不在列名里，取自表里的这一列（没写组别的行不进长表）。"""
    idx = {h: i for i, h in enumerate(header)}
    out = []
    if factors is not None:
        for col, factor, label in zip(cols, factors, labels):
            for r in rows:
                own = label if x is None else r[idx[x]].strip()
                if own and parse_cell(r[idx[col]])[0] == "numeric":
                    out.append([factor, r[idx[col]].strip(), own])
        return [x_name, value_name, cat_name], out
    if errs is not None:
        for col, err, label in zip(cols, errs, labels):
            for r in rows:
                if parse_cell(r[idx[col]])[0] == "numeric":
                    out.append([r[idx[x]].strip(), r[idx[col]].strip(), r[idx[err]].strip(), label])
        return [x, value_name, "error", cat_name], out
    if isinstance(x, (list, tuple)):
        # 每两列是一组 x / y（ADR 0178 修订 2026-12-13）：每个被转的列带自己的横轴列（`x[i]` 配 `cols[i]`），长表的横轴列叫 `x_name`。
        # 横轴那一格不是数的行不进长表（那个点画不到坐标里）；横轴有数、纵轴空着的留一行空值（线在那里断开）
        for col, xc, label in zip(cols, x, labels):
            for r in rows:
                if parse_cell(r[idx[xc]])[0] != "numeric":
                    continue
                yv = r[idx[col]].strip() if parse_cell(r[idx[col]])[0] == "numeric" else ""
                out.append([r[idx[xc]].strip(), yv, label])
        return [x_name, value_name, cat_name], out
    if labels is not None:
        split = len(set(labels)) > 1
        for col, label in zip(cols, labels):
            for r in rows:
                if parse_cell(r[idx[col]])[0] == "numeric":
                    out.append(
                        ([r[idx[x]]] if x is not None else [])
                        + [r[idx[col]].strip()]
                        + ([label] if split else [])
                    )
        if (
            x is not None and keep_gaps
        ):  # 某个条件在某个横轴位置上几次重复全空：留一行空值，折线 / 误差带在那里断开，不把两侧直接连起来
            for label in dict.fromkeys(labels):
                mine = [idx[c] for c, lab in zip(cols, labels) if lab == label]
                for r in rows:
                    if all(parse_cell(r[i])[0] != "numeric" for i in mine):
                        out.append([r[idx[x]]] + [""] + ([label] if split else []))
        head = ([x] if x is not None else []) + [value_name] + ([cat_name] if split else [])
        return head, out
    for col in cols:
        i = idx[col]
        for r in rows:
            if parse_cell(r[i])[0] == "numeric":
                out.append([r[i].strip(), col])
    return [value_name, cat_name], out


# --------------------------------------------------------------------------- 列映射
@dataclass(frozen=True)
class Mapping:
    x: str
    ys: tuple[str, ...]
    kind: str  # KINDS
    x_is_date: bool = False

    def to_dict(self) -> dict:
        return {"x": self.x, "y": list(self.ys), "kind": self.kind, "x_is_date": self.x_is_date}


@dataclass(frozen=True)
class NeedsInput:
    """决定科学含义的项推不出：不出图、问用户。`preview` 是中性的默认映射（只给用户看，不提交）。"""

    reason: str
    preview: Mapping | None = None


@dataclass(frozen=True)
class Unsupported:
    """v1 模板画不了（不是缺信息，是能力边界）：如实失败，不硬画。"""

    reason: str


def _mention_spans(instruction: str, columns: list[str]) -> list[tuple[int, int, str]]:
    """指令里**按词**提到的列名的每一处 `(起, 止, 列名)`，按位置排序（`ab` 不算提到 `a`）；某一处被**另一个更长列名**的命中区间完全覆盖就不算
    （`温度值` 里的 `温度`）。"""
    spans: dict[str, list[tuple[int, int]]] = {}
    for c in columns:
        for m in re.finditer(rf"(?<![A-Za-z0-9_]){re.escape(c)}(?![A-Za-z0-9_])", instruction):
            spans.setdefault(c, []).append((m.start(), m.end()))
    return sorted(
        (a, b, c)
        for c, ss in spans.items()
        for a, b in ss
        if not any(
            len(o) > len(c) and oa <= a and b <= ob for o, oss in spans.items() for oa, ob in oss
        )
    )


def _mentioned(instruction: str, columns: list[str]) -> list[str]:
    """指令里**按词**提到的列名，按（第一处未被更长列名覆盖的）出现位置排序、不重复。"""
    return list(dict.fromkeys(c for _a, _b, c in _mention_spans(instruction, columns)))


#: 以下几条都在空白折成一格之后的话上匹配（`_x_from_phrase`），所以写 ` ?` 而不是 `\s*`：没有回溯空间
#: 「横轴是 X」的说法：关键词后面**紧跟着**列名才算（中间只许空白 / 引号 / the）。先试这一组，再试 vs 一类（`drugA vs ctrl over time_h` 的横轴是 time_h）
_X_BEFORE = (
    r"随着?",
    r"横(?:轴|坐标) ?(?:是|为|用|取|[:：])",
    r"\bas a function of\b",
    r"\bover\b",
    r"\bacross\b",
)
_X_BEFORE_WEAK = (r"\b(?:vs\b\.?|versus\b|against\b)",)
#: 列名写在前面的说法：「以 X 为横轴」「X 作横坐标」
_X_AFTER = r" ?[\"'“”‘’「」`]? ?(?:作为|当作|为|作|做|当) ?横(?:轴|坐标)"
_X_GAP = r" ?(?:the )?[\"'“”‘’「」`]? ?"
#: `averaged over rep1` 说的是对谁求平均，不是横轴
_AVERAGED = re.compile(r"(?:\b(?:mean|means|average|averaged|averages|averaging)|平均) ?$", re.I)
#: 紧跟着又是一个列名（`across rep1, rep2 and rep3`）：在列举几列，不是在说横轴
_LIST_SEP = re.compile(r" ?(?:,|，|、|/|&|和|与|及|\band\b) ?(?:and |和)?", re.I)


def _x_from_phrase(instruction: str, columns: list[str]) -> str | None:
    """话里明说当横轴的那一列（只认逐字存在的列名，列名里可以有空格 / 括号）：「随 X 变化」「以 X 为横轴」「横轴是 X」「over / across / as a function of X」
    「vs / versus / against X」。说不准（`over` / `across` 后面是一串列名、`averaged over X`）= None。`by X` 不认：多半是分组（`colored by`）。"""
    # 连着的空白先折成一格（列名里的同样折）：免得一长串空白让说法正则反复回溯
    squeezed = {re.sub(r"\s+", " ", c): c for c in columns}
    found = _x_phrase_hit(re.sub(r"\s+", " ", instruction), list(squeezed))
    return squeezed.get(found) if found is not None else None


def _x_phrase_hit(instruction: str, columns: list[str]) -> str | None:
    """`_x_from_phrase` 的匹配部分（`instruction` 里没有连着的空白）。"""
    spans = _mention_spans(instruction, columns)
    for _a, b, c in spans:
        if re.match(_X_AFTER, instruction[b:]):
            return c
    starts = {a: (b, c) for a, b, c in spans}
    for pat in (*_X_BEFORE, *_X_BEFORE_WEAK):
        for m in re.finditer(pat + _X_GAP, instruction, re.I):
            hit = starts.get(m.end())
            if hit is None:
                continue
            if pat in (r"\bover\b", r"\bacross\b"):
                sep = _LIST_SEP.match(instruction, hit[0])
                if _AVERAGED.search(instruction[: m.start()]) or (sep and sep.end() in starts):
                    continue
            return hit[1]
    # 关键词与列名之间隔着别的字（`随实验时间 time_h 的变化`、`vs log(conc)`）
    _head, sep, tail = instruction.partition("随")
    loose = [tail[: tail.find("变化")]] if sep and "变化" in tail else []
    loose += [m.group(1) for m in re.finditer(r"\b(?:vs\.?|versus|against) (\S+)", instruction)][:1]
    for text in loose:
        found = _mentioned(text, columns)
        if found:
            return found[0]
    return None


def _descriptive(name: str) -> bool:
    """列名本身有没有语义：一两个字符的名字（`a` / `b` / `c1`）没有；`x` / `y` / `t` 是约定俗成的轴名，算有。"""
    return len(name) > 2 or name in ("x", "y", "t")


def plan_mapping(summary: DataSummary, instruction: str) -> Mapping | NeedsInput | Unsupported:
    """确定性列映射（不调模型）。规则：

    * x：指令里「随 X 的变化」/「vs X」→ X；否则唯一的日期列；否则第一列。
    * y：指令里提到的列（去掉 x，x 被点名不算 y）都必须可画（numeric / mixed）才画；点名的 y 里有任何一个画不了 →
      `Unsupported("requested_column_not_numeric")`，不打折、不静默换成别的列；一个 y 都没点名 → 其余全部可画列。
      纯文字列（备注）永不自动当 y。
    * 指令一个列都没提、列名又都没有语义（FB-D02 的 a/b/c）→ `needs_input`，带中性预览；
    * x 一个数都没有（纯文字类别）→ 柱图，只支持一个 y（多系列分组柱 v1 不画，`Unsupported`）；
      x 是数 / 日期 → 折线；
    * x 混有数和文字（`mixed`）→ `needs_input`（`x_column_mixed`，带按折线的中性预览）：分不清是数轴里混了坏值，还是
      类别名恰好像数字（`A, 2, C`），不猜。先算 y 并做完 `Unsupported` 判定，再判 mixed x；`x_column_mixed` 与
      `column_mapping_ambiguous` 同时成立时返回前者（它更具体）。
      折线上 x 为空 / NaN 的行仍由 `plotted_data` 与模板一起跳过并报告 `x_not_a_value`。"""
    cols = summary.columns
    per = summary.per_column
    plottable = [c for c in cols if per[c].kind in ("numeric", "mixed")]
    mentioned = _mentioned(instruction, cols)
    x = _x_from_phrase(instruction, cols)
    if x is None:
        dates = [c for c in cols if per[c].kind == "date"]
        x = dates[0] if len(dates) == 1 else cols[0]
    requested = [c for c in mentioned if c != x]
    if requested:
        if any(c not in plottable for c in requested):
            return Unsupported("requested_column_not_numeric")
        ys = requested
    else:
        ys = [c for c in plottable if c != x]
    if not ys:
        return Unsupported("no_numeric_column")
    xk = per[x].kind
    kind = "bar" if xk == "text" else "line"
    mapping = Mapping(x=x, ys=tuple(ys), kind=kind, x_is_date=xk == "date")
    if xk == "mixed" or 0 < per[x].dates < per[x].text_count:
        # 后一种：大部分是日期、夹着几个不是日期的值——当成文字类别画柱图同样会悄悄改掉坐标含义
        return NeedsInput("x_column_mixed", preview=mapping)
    if not mentioned and not any(_descriptive(c) for c in cols):
        return NeedsInput("column_mapping_ambiguous", preview=mapping)
    if kind == "bar" and len(ys) > 1:
        return Unsupported("grouped_bars_unsupported")
    return mapping


def axis_label(column: str, summary: DataSummary | None = None) -> str:
    """轴标题：列名 + 闭集单位后缀（`voltage_mV` → `voltage (mV)`；复合单位 `x_m2_g` 不拆，见 `unit_suffix`）；v2 也保留解析时确认的百分数单位，不把普通小数当百分数。"""
    m = unit_suffix(column)
    if m:
        return f"{m.group('name')} ({UNITS[m.group('unit')]})"
    stat = summary.per_column.get(column) if summary is not None else None
    if stat and stat.numeric > 0 and stat.percent_numeric == stat.numeric and "%" not in column:
        return f"{column} (%)"
    unit = row_unit(column, summary)
    return f"{column} ({unit})" if unit else column


#: 列名**最后一对**括号里的内容（`Time (min)`、`Load [N]`、`Mass (dry) (g)`）
_NAME_BRACKET = re.compile(r"[(（\[【]([^()（）\[\]【】]+)[)）\]】]\s*$")


def row_unit(column: str, summary: DataSummary | None) -> str | None:
    """**给轴标题补**的单位：这一列在单位行里的单位；列名自己已经写了单位（`voltage_mV`、`Time (min)`、`Load [N]`）时以列名为准、不再补 = None。
    「是不是同一个单位」别用它判（列名写了单位的列会变成「没有单位」），用 `column_unit`。"""
    # Δ[离子] 中的方括号属于量名。分段站点表另有逐列核验过的单位行。
    if getattr(summary, "sections", None) == "cited_pairs" and re.fullmatch(
        r"[Δ∆]?\[[^\[\]]+\]", column
    ):
        return summary.col_units.get(column)
    if (
        summary is None
        or unit_key(column)
        or _NAME_BRACKET.search(column)
        or conventions.signal_of(column)
    ):
        return None
    return summary.col_units.get(column)


_SUPERSCRIPT = str.maketrans("⁰¹²³⁴⁵⁶⁷⁸⁹⁻−µμ", "0123456789--uu")
_UNIT_PIECE = re.compile(r"([/·*.\s]*)([^/·*.\s\d^+\-][^/·*.\s\d^+\-]*)\^?([+-]?\d+)?")
_SAME_UNIT = {
    "℃": "°C",
    "degC": "°C",
    "℉": "°F",
    "degF": "°F",
    "\u212b": "Å",
    "sec": "s",
    "hr": "h",
}


def _unit_id(text: str) -> str:
    """单位的规范写法，只用来比「是不是同一个」：`mg/L` = `mg L-1` = `mg·L⁻¹`、`µM` = `uM`。不换算（`V` 与 `mV` 仍不同）。"""
    t = text.translate(_SUPERSCRIPT).strip()
    if "%" in t or "％" in t:
        return "%"
    if re.sub(r"[.\s]", "", t).casefold() in ("au", "arbu", "arbunits"):
        return "a.u."
    t = "/" + t[2:] if t.startswith("1/") else t
    parts: dict[str, int] = {}
    for sep, name, power in _UNIT_PIECE.findall(t):
        name = _SAME_UNIT.get(name, UNITS.get(name, name))
        parts[name] = parts.get(name, 0) + int(power or 1) * (-1 if "/" in sep else 1)
    if len(parts) == 1 and next(iter(parts.values())) == 1:
        return next(iter(parts))
    return " ".join(f"{k}{v if v != 1 else ''}" for k, v in sorted(parts.items(), key=str)) or t


def _sheet_letters(summary: DataSummary) -> dict[str, str]:
    """每一列在原表里的列号（`B`、`AA`）：重名列加的就是它（`_unique_names`）。只读一块的从那一块的首列数起，删掉的分隔列也占一个列号。"""
    start = re.match(r"[A-Z]+", summary.region or "")
    col0 = 0
    for ch in start.group() if start else "":
        col0 = col0 * 26 + ord(ch) - 64
    col0 = max(col0 - 1, 0)
    source = summary.columns[1:] if summary.indexed_traces else summary.columns
    names, drop = summary.header_layers[1:] if summary.header_layers else (source, ())
    kept = (k for k in itertools.count() if k not in drop)
    return {name: col_letter(col0 + k) for name, k in zip(names, kept)}


#: 列名末尾整对括号中写全的单位。只作为同轴比较的凭据，不会把数据行里的「米」「升」认成单位行。
_WRITTEN_UNIT = {
    "微米": "um",
    "毫米": "mm",
    "厘米": "cm",
    "米": "m",
    "千米": "km",
    "公里": "km",
    "平方米": "m2",
    "平方千米": "km2",
    "立方米": "m3",
    "毫升": "mL",
    "升": "L",
    "毫克": "mg",
    "克": "g",
    "千克": "kg",
    "公斤": "kg",
    "摄氏度": "°C",
    "华氏度": "°F",
}


def _bracket_unit(column: str, summary: DataSummary | None = None) -> str | None:
    """列名末尾括号里的单位（规范写法）；括号里不是单位 = None。同一个名字的几列，括号里写的是下面几种时不是单位：各自在原表里的列号
    （重名列由 `_unique_names` 加上的，`Signal (A)`、`Signal (C)`）；各一个字母、其中有一个不是单位（`A` / `B`）；恰好是 `M` 与 `F`（性别）。
    其余照单位算（`Duration (s)` 与 `Duration (h)`）。"""
    m = _NAME_BRACKET.search(column)
    inner = m.group(1).strip() if m else ""
    # 升有 L、l 两种符号。只在质量或物质的量浓度的分母里认小写，单独的列号不算单位。
    if re.fullmatch(r"(?:[kmunµμ]?g|[munµμ]?mol)/l", inner):
        inner = inner[:-1] + "L"
    if inner in _WRITTEN_UNIT:
        return _unit_id(_WRITTEN_UNIT[inner])
    if inner.startswith(("万", "亿")) and inner[1:] in _WRITTEN_UNIT:
        # 只认原量级。万、亿、无倍率是三种刻度，不能直接共用一根轴。
        return inner[0] + _unit_id(_WRITTEN_UNIT[inner[1:]])
    if not inner or not _unit_cell(inner):
        return None
    if summary is not None and len(inner) == 1:
        stem = column[: m.start()].strip().casefold()
        same = {
            c: o.group(1).strip()
            for c in summary.columns
            if (o := _NAME_BRACKET.search(c)) and c[: o.start()].strip().casefold() == stem
        }
        if len(set(same.values())) > 1:
            letters = _sheet_letters(summary)
            if all(letters.get(c) == x for c, x in same.items()):
                return None
            found = set(same.values())
            if all(len(x) == 1 for x in found) and (
                found == {"M", "F"} or not all(map(_unit_cell, found))
            ):
                return None
    return _unit_id(inner)


def column_unit(column: str, summary: DataSummary | None = None) -> str | None:
    """「这两列是不是同一个单位」用的键：列名后缀（`unit_key`）优先，再看列名末尾括号里的单位（`Mass (g)`，括号里不是单位的不算），
    最后是单位行里的；认不出 = None。"""
    key = unit_key(column)
    if key:
        return key
    if signal := conventions.signal_of(column):
        return _unit_id(signal[1])
    named = _bracket_unit(column, summary)
    if named or summary is None or not summary.col_units:
        return named
    unit = summary.col_units.get(column)
    return _unit_id(unit) if unit else None


def unit_shown(columns, summary: DataSummary | None) -> str:
    """几列写的是同一个单位（认不出的不算）→ 照表里的写法给出来（色条标题用）；没有 / 不止一种 = 空串。`column_unit` 是比较用的规范写法，不拿来显示。"""
    found = {u: c for c in reversed(list(columns)) if (u := column_unit(c, summary))}
    if len(found) != 1:
        return ""
    ((unit, col),) = found.items()
    if unit_key(col):
        return unit
    if signal := conventions.signal_of(col):
        return signal[1]
    m = _NAME_BRACKET.search(col)
    if m and _bracket_unit(col, summary):
        inner = m.group(1).strip()
        return UNITS.get(inner, inner)
    return summary.col_units.get(col, unit) if summary is not None else unit


def shared_row_unit(columns, summary: DataSummary | None) -> str | None:
    """几列在单位行里写的是同一个单位（每一列都有）→ 它；否则 None。"""
    units = {row_unit(c, summary) for c in columns}
    return next(iter(units)) if len(units) == 1 else None


#: 多条纵轴共用一个量名时，这个量名至少这么长（`x` / `v` 这类一个字母的共同后缀不是量名）
SHARED_NAME_MIN = 3
_NAME_WORD = re.compile(r"[^_\s]+")


def shared_axis_label(columns: list[str] | tuple[str, ...]) -> str | None:
    """几条纵轴**单位相同**（`unit_key` 相同且非空）时，轴标题用「共同的量名 + 单位」：`temperature_K` / `carbon_temperature_K` / `titanium_temperature_K`
    → `temperature (K)`——每条线叫什么本来就在图例里，不必再把列名罗列在竖着的标题上。共同的量名先找共同的结尾词（整词、按 `_` / 空格切），
    找不到再找共同的开头词；都没有（或不足 `SHARED_NAME_MIN` 个字符、全是数字）、单位认不出或不一样、复合单位（轴标题里本来就不拆）一律 `None`，
    由调用方退回逐列罗列。只看列名，不看数据。"""
    if len(columns) < 2:
        return None
    found = [unit_suffix(c) for c in columns]
    if (
        any(m is None for m in found)
        or len({unit_key(c) for c in columns}) != 1
        or unit_key(columns[0]) is None
    ):
        return None
    units = {UNITS[m.group("unit")] for m in found if m}
    if len(units) != 1:
        return None
    words = [[m.group(0) for m in _NAME_WORD.finditer(f.group("name"))] for f in found if f]
    names = [f.group("name") for f in found if f]
    for tail in (True, False):
        k = 0
        while (
            all(len(w) > k for w in words)
            and len({w[-1 - k if tail else k].casefold() for w in words}) == 1
        ):
            k += 1
        if not k:
            continue
        # 共同部分取自第一列的原文写法（保留它的下划线 / 空格与大小写）
        spans = list(_NAME_WORD.finditer(names[0]))
        part = names[0][spans[-k].start() :] if tail else names[0][: spans[k - 1].end()]
        if len(part) >= SHARED_NAME_MIN and not part.replace("_", "").isdigit():
            return f"{part} ({next(iter(units))})"
    return None


# --------------------------------------------------------------------------- 期望数据（父进程算）
@dataclass(frozen=True)
class Plotted:
    """按映射「应当画出来的」数据与未画的行。`series` 的每项是 `(label, part, values, shape)`——与 manifest 的
    `data_fingerprint.parts[part]` 同一口径（`engine/manifest.py::_fingerprint_parts`）。"""

    series: tuple[tuple[str, str, tuple[float, ...], tuple[int, ...]], ...]
    not_plotted: tuple[dict, ...]
    missing: int


def plotted_data(summary: DataSummary, mapping: Mapping) -> Plotted:
    xi = summary.columns.index(mapping.x)
    not_plotted: list[dict] = []
    missing = 0
    series = []
    if mapping.kind == "line":
        xs: list[float] = []
        cols: dict[str, list[float]] = {y: [] for y in mapping.ys}
        for n, row in enumerate(summary.rows, start=2):  # 行号按文件行（表头是第 1 行）
            if mapping.x_is_date:
                d = parse_date(row[xi])
                xv = date_number(d) if d is not None else None
            else:
                cls, xv = legacy_parse_cell(row[xi])
                if cls != "numeric":
                    xv = None
            if xv is None:
                not_plotted.append({"row": n, "column": mapping.x, "reason": "x_not_a_value"})
                continue
            xs.append(xv)
            for y in mapping.ys:
                cls, v = legacy_parse_cell(row[summary.columns.index(y)])
                if cls == "text":
                    not_plotted.append({"row": n, "column": y, "reason": "not_a_number"})
                    v = math.nan
                elif cls in ("empty", "nan"):
                    missing += 1
                cols[y].append(v)
        for y in mapping.ys:
            flat = tuple(v for pair in zip(xs, cols[y]) for v in pair)
            series.append((y, "xy", flat, (len(xs), 2)))
    else:  # bar：一个 y；不是数的行整行不画
        (y,) = mapping.ys
        yi = summary.columns.index(y)
        heights: list[float] = []
        for n, row in enumerate(summary.rows, start=2):
            cls, v = legacy_parse_cell(row[yi])
            if cls != "numeric":
                not_plotted.append(
                    {
                        "row": n,
                        "column": y,
                        "reason": "not_a_number" if cls == "text" else "missing",
                    }
                )
                continue
            heights.append(v)
        flat = tuple(c for h in heights for c in (0.0, h))
        series.append((y, "bars", flat, (len(heights), 2)))
    return Plotted(series=tuple(series), not_plotted=tuple(not_plotted), missing=missing)


def digest(values, shape: tuple[int, ...]) -> dict:
    """`engine/manifest.py::canonical_digest` 的标准库镜像（同一规则：形状头 + 小端 float64 字节，NaN 统一位型）。"""
    vals = [math.nan if math.isnan(float(v)) else float(v) for v in values]
    head = ("x".join(str(n) for n in shape) + ":").encode()
    return {
        "sha256": hashlib.sha256(head + struct.pack(f"<{len(vals)}d", *vals)).hexdigest(),
        "shape": list(shape),
        "finite": sum(1 for v in vals if math.isfinite(v)),
    }


def expected_fingerprints(plotted: Plotted) -> list[dict]:
    """`[{label, part, digest}]`：改后 manifest 里 label 相同的数据元素，其 `data_fingerprint.parts[part]` 应当等于 digest。"""
    return [
        {"label": label, "part": part, "digest": digest(values, shape)}
        for label, part, values, shape in plotted.series
    ]


# --------------------------------------------------------------------------- 模板
def stem_for(csv_name: str) -> str:
    """CSV 文件名 → 图的 stem（也是脚本名的主干）：只留 `[A-Za-z0-9_-]`，空了就用 `data_figure`。"""
    base = _STEM_SAFE.sub("_", Path(csv_name).stem).strip("_-")
    return f"{base}_figure" if base else "data_figure"


_TEMPLATE = '''\
"""由 Tavotto 根据数据生成的图（data_to_figure v1）。之后就是一份普通的绘图脚本，可以随意修改。"""
# tavotto-source: {source}

import csv
import math
from pathlib import Path

import matplotlib.pyplot as plt

DATA = Path(__file__).resolve().parent / {data_rel!r}
X = {x!r}
YS = {ys!r}


def _cell(s):
    """空 / NaN → 缺失（NaN，折线在这里断开）；有限数 → 数；其余（含 inf、文字）→ None（不画）。"""
    t = s.strip()
    if not t:
        return math.nan
    try:
        v = float(t)
    except ValueError:
        return None
    if math.isinf(v):
        return None
    return v


{x_parser}

def main():
{setup}    with open(DATA, newline="", encoding="utf-8-sig") as fh:
        rows = [r for r in csv.reader(fh) if any(c.strip() for c in r)]
    header = [h.strip() for h in rows[0]]
    body = rows[1:]
    xi = header.index(X)
    fig, ax = plt.subplots(figsize=(4.0, 3.0))
{plot_body}
    ax.set_xlabel({xlabel!r})
    ax.set_ylabel({ylabel!r})
    fig.tight_layout()
    fig.savefig(Path(__file__).resolve().parent / {out!r})
'''

_X_NUMBER = """\
def _x(s):
    v = _cell(s)
    return None if v is None or math.isnan(v) else v
"""

_X_DATE = """\
def _x(s):
    import datetime
    import re

    t = s.strip()
    if not re.fullmatch(r"\\d{4}-\\d{2}-\\d{2}", t):
        return None
    try:
        return datetime.date.fromisoformat(t)
    except ValueError:
        return None
"""

_EPOCH_SETUP = """\
    import matplotlib.dates

    try:  # 日期数值按 1970 纪元算（与 Tavotto 的期望值一致）；本进程已用过别的纪元时 matplotlib 会拒绝，保持原状
        matplotlib.dates.set_epoch("1970-01-01T00:00:00")
    except RuntimeError:
        pass
"""

_LINE_BODY = """\
    xs = []
    cols = {y: [] for y in YS}
    for r in body:
        xv = _x(r[xi])
        if xv is None:
            continue
        xs.append(xv)
        for y in YS:
            v = _cell(r[header.index(y)])
            cols[y].append(math.nan if v is None else v)
    for y in YS:
        ax.plot(xs, cols[y], marker="o", label=y)
    if len(YS) > 1:
        ax.legend()"""

_BAR_BODY = """\
    (y,) = YS
    yi = header.index(y)
    cats, heights = [], []
    for r in body:
        v = _cell(r[yi])
        if v is None or math.isnan(v):
            continue
        cats.append(r[xi].strip())
        heights.append(v)
    ax.bar(range(len(heights)), heights, tick_label=cats, label=y)  # 按行位置画：同名类别不叠在一起"""


def render_script(summary: DataSummary, mapping: Mapping, *, data_rel: str, stem: str) -> str:
    """由映射生成脚本文本。CSV 里来的字符串（列名、文件名）只经 `repr()` 进字符串字面量；来源行是 ASCII JSON。

    `data_rel` 是数据文件相对**脚本所在目录**的 POSIX 路径（调用方保证不出项目）；`stem` 决定输出 `<stem>.pdf`。"""
    if mapping.kind not in KINDS:
        raise ValueError(mapping.kind)
    source = json.dumps(
        {
            "data": data_rel,
            "sha256": summary.sha256,
            "mapping": mapping.to_dict(),
            "generator": "data_to_figure/v1",
        },
        ensure_ascii=True,
        sort_keys=True,
    )
    # 多系列：y 轴标题只在有共同量名 + 单位时写，否则留空（图例给每条线的 label）；不编一个「value」出来
    ylabel = (
        (shared_axis_label(mapping.ys) or "") if len(mapping.ys) > 1 else axis_label(mapping.ys[0])
    )
    return _TEMPLATE.format(
        source=source,
        data_rel=data_rel,
        x=mapping.x,
        ys=list(mapping.ys),
        x_parser=_X_DATE if mapping.x_is_date else _X_NUMBER,
        setup=_EPOCH_SETUP if mapping.x_is_date else "",
        plot_body=_LINE_BODY if mapping.kind == "line" else _BAR_BODY,
        xlabel=axis_label(mapping.x),
        ylabel=ylabel,
        out=f"{stem}.pdf",
    )
