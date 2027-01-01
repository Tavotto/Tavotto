"""TAF 数据出图 v2 的「配方 → 脚本」模板（ADR 0178，批次 1 的前两族：comparison、trend）与期望数据指纹。

纯标准库，Flask 父进程 import；**不执行**任何东西、不写任何文件、不渲染。被执行的脚本完全由这里的模板生成：
配方（`ai_data_recipe.FigureRecipe`，闭集）里的列名 / 工作表名 / 数据文件名只以 `repr()` 字符串字面量进入脚本，
不会成为标识符或代码，也不进注释正文（来源注释是 ASCII JSON）。调用方先 `ai_data_recipe.validate_recipe`；这里对不认识的
组合直接抛 `TemplateError`，**不静默画个近似的**。

**一份实现，两处使用；脚本形态 = 短脚本 + 旁边一个公共模块**（用户 2026-11-11 拍板）。读表、单元格解析、汇总、确定性抖动、
箱线 / 核密度 / 拟合的数值全是本模块里的普通函数（`RUNTIME_FUNCTIONS`）；它们的**源码**（`inspect.getsource`）连同 `xlsxread` 的
源码原文被收进一个公共模块（`runtime_module()`：`tavotto_plot_<内容 sha256 前 8 位>.py`，对所有图逐字节相同、不含任何数据、
一个模块覆盖 CSV / TSV / XLSX 三种数据源），生成的脚本只剩 docstring、来源注释、`import tavotto_plot_xxxxxxxx as tp`、常量和
`main()`；父进程算期望指纹调用的就是同一批函数，不是抄第二份。**落盘规则**（下一个 PR 实现；本模块不写任何文件）：脚本与公共模块
都只新建，永不覆盖；公共模块已存在且字节相同就复用，存在但字节不同按损坏报错、不覆盖；内容变了名字就变，老脚本继续 import 它们当时的
那一版。脚本不自己改 `sys.path`：safe worker 与 native bridge 都把脚本所在目录放在 `sys.path[0]`（与 `python 脚本.py` 相同），
真 worker 与真 native bridge 两条入口各有用例钉住（cwd 与脚本目录不同的情形也钉了）。
`tests/test_ai_data_template.py` 用真 safe worker 对拍：manifest 的数据指纹与这里算的期望逐字节相等。

**哪些层能核**（`engine/manifest.py::data_fingerprint` 的覆盖面 × `figureverify.data_matches_expected` 按 label 匹配）：
manifest 给指纹的是 Line2D（`xy`）、Collection（`offsets` / `paths`）、柱组（`bars` = 底 + 高；位置与宽另在 `bar_spans`）、误差棒（`points` / `bars`），
散点、线和柱组按 label 唯一匹配。模板画出的误差棒虽没有可编辑的 label，容器仍保存了初始 label 的身份摘要（ADR 0083）。
将它与坐标区一起核对，逐条比两个端点。误差带与分峰的填充用同样的办法找到，逐个顶点核对。
box 与 violin 也核（`_box_entry`、`_fill_entry`）；通用脚手架里的仍不核，不折算成 verified。
同一图元以不同 role 叠两层时 label 写成 `图元@role`（`_layer_tags`），保证整张图里每个可核层的 label 唯一。
"""

from __future__ import annotations

import ast
import bisect
import datetime
import functools
import hashlib
import inspect
import io
import itertools
import json
import math
import re
import sys
import threading
import tokenize
from dataclasses import dataclass, replace

from . import (
    ai_data_conventions as conventions,
    ai_data_figure as adf,
    ai_data_recipe as recipe_mod,
    ai_data_signif as signif_mod,
    ai_data_special as special_mod,
    xlsxread,
)
from .ai_data_figure import (
    ColumnTagger,
    JsonlError,
    NamelessTailData,
    NumberCell,
    NumCat,
    SemicolonCell,
    SurveyPart,
    UnscaledCell,
    _channel_names,
    _numbered_axes,
    _percent_tagged_columns,
    _region_column,
    _register_column,
    _survey_columns,
    _tagged,
    _tagged_table,
    _trim_tail,
    apply_cells,
    apply_group_keep,
    apply_numcat,
    apply_stack,
    apply_tags,
    bin_counts,
    bin_error_columns,
    bin_error_geometry,
    bin_error_names,
    captioned_groups,
    channel_table,
    check_analytes,
    checked_described,
    checked_stats,
    cited_pairs,
    clip_merges,
    clock_columns,
    clock_table,
    col_letter,
    cut_tail,
    date_number,
    delimited_records,
    depth_profile,
    drop_stat_rows,
    fill_groups,
    fill_header,
    followup_intervals,
    frequency_table,
    header_cells,
    interleaved_series,
    interval_cell_patterns,
    interval_profiles,
    invalid_log_axis,
    iter_records,
    iter_table,
    jsonl_text,
    kinetic_sections,
    km_curves,
    layered_table,
    measured_sections,
    nameless_tail,
    nested_replicates,
    normalized_readings,
    outside_region,
    paired_clock_table,
    paired_curves,
    panel_reading,
    parallel_sections,
    parse_cell,
    parse_date,
    parse_when,
    percent_mixed_columns,
    percent_named,
    percent_scale_mismatch,
    picked_cells,
    qualified_error_geometry,
    qualified_records,
    qualified_sources,
    recorded_runs,
    referenced_percentages,
    region_cells,
    repeated_panels,
    repeated_rows,
    replicate_panels,
    reported_means,
    resolve_header,
    same_spans,
    sample_columns,
    sample_profiles,
    sample_totals,
    settle_percent_scale,
    signed_error_sources,
    sparse_series,
    split_interval_cells,
    station_profiles,
    summary_label,
    table_from_text,
    tag_columns,
    text_grid,
    timed_samples,
    treatment_headings,
    treatment_means,
    treatment_rows,
    validation_runs,
    wrap_name,
    ws_cells,
    xvg_label,
    xvg_text,
)

# --------------------------------------------------------------------------- 错误
TEMPLATE_ERROR_CODES = (
    "template_family_unsupported",  # 这一族还没有模板
    "template_mark_unsupported",  # 这一族允许、但本模板没有的图元组合
    "template_recipe_mismatch",  # 配方指的表 / 列与传进来的条目对不上
    "template_option_unsupported",  # 坐标 / 轴刻度等选项在这一族没有实现
)


class TemplateError(ValueError):
    """配方不能被渲染成脚本。`code` 在 `TEMPLATE_ERROR_CODES` 里（内部错误：调用方应先 `validate_recipe`，不是用户可见码）。"""

    def __init__(self, code: str, detail: str = ""):
        if code not in TEMPLATE_ERROR_CODES:
            raise ValueError(f"未登记的 TemplateError 码：{code}")
        super().__init__(f"{code}: {detail}" if detail else code)
        self.code = code


class LargeRuleError(ValueError):
    """大表上数据相关的资格判据没过（折线的 x 有重复 / 没排序、系列不够多个 x……）：`code` 是 `ai_data_recipe.REJECTIONS` 里的稳定码
    （与小表上 `validate_recipe` 对同一条规则报的码一致，前端已有文案）。小表的这些规则读行数据判，大表要把整表流过一遍才知道，所以在缩减那一遍里判。"""

    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


# =========================================================================== 内嵌运行时（这一段的函数源码会原样进脚本）
# 约束：只用 math / csv / re / datetime 与彼此，不引用本模块的任何别的名字；Python 3.10 可跑。
_ISO_DATE_PREAMBLE = 'import datetime as _dt\n_ISO_DATE = re.compile(r"\\d{4}-\\d{2}-\\d{2}")\n_EPOCH = _dt.date(1970, 1, 1)\n'


def read_delimited(path, delimiter, header_row=None, units_row=False, no_header=False):
    """文本表格 → `(表头, 数据行)`：UTF-8（可带 BOM）；全空行不算数据行；表头去首尾空白。`delimiter` 是 `,` / `\t` / `;` / `ws`（连续空白）；
    `header_row`（1 起的物理行号）不给 = 第一条非空记录是表头，给了 = 跳过它之前的说明行；`units_row` 真 = 表头后紧跟的单位行不是数据、切掉
    （读法全文在 `table_from_text`，Tavotto 读出来的是同一张表）。"""
    with open(path, newline="", encoding="utf-8-sig") as fh:
        text = fh.read()
    header, rows, _lines = table_from_text(text, delimiter, header_row, units_row, no_header)
    return header, rows


def read_xlsx(path, sheet, header_row=None, units_row=False, layers=None, region=None, guard=None):
    """XLSX 一张表 → `(表头, 数据行)`：读法就是内嵌的 `XlsxBook`（与 Tavotto 的 `xlsxread` 同一份源码）。`header_row`（工作表里的行号，1 起）不给 =
    第一条非空行是表头，给了 = 跳过它之前的行（标题行）；Tavotto 只在真的跳过了行时才把它写进脚本。`units_row` 真 = 列名行后紧跟的
    那一行是单位（`min | a.u.`），不是数据、切掉。`layers` = `(层数, 列名, 删掉的列下标)`：表头有两三层 / 夹着整列为空的分隔列（ADR 0246），
    照 Tavotto 定下的读（`layered_table`），只在这种表上写进脚本。`region`（`"B5:F11"`）= 只读工作表里的这一块（ADR 0247 P1：旁边是标题 /
    统计结论），先裁再找表头；只在这种表上写进脚本。"""
    # 列数放到 `WIDE_COLUMNS`：整理脚本可能挑列，问卷脚本要重算分类比例。整张宽表不直接用于出图。
    with XlsxBook(path, WIDE_COLUMNS) as book:  # noqa: F821 - 由内嵌的 xlsxread 源码提供
        cells = book.read(sheet, percent_cell=NumberCell)
        numbers = book.row_numbers  # 与 `cells` 逐项对应的工作表行号（全空行已丢掉）
    return grid_table(numbers, cells, header_row, units_row, layers, region, guard=guard)


def read_sections_xlsx(path, sheet, mode, details=None, region=None, columns=None):
    """按原行号重新核对重复的表段，表结构或数值关系变了就拒绝沿用旧图。"""
    with XlsxBook(path) as book:  # noqa: F821 - 同源内嵌
        table = book.read(sheet, percent_cell=NumberCell)
        if region is not None:
            picked = picked_cells(book.row_numbers, table, book.merges, region)
            result = (
                timed_samples(*picked, book.merges, region)
                if mode == "visits"
                else panel_reading(*picked, selected=True, region=region)
            )
        else:
            result = measured_sections(table, book.row_numbers, book.merges)
    if (
        not result
        or result[0] != mode
        or (details is not None and result[-1] != details)
        or (columns is not None and tuple(result[1]) != tuple(columns))
    ):
        raise ValueError("data_header_invalid")
    return result[1:3]


def read_spatial_xlsx(path, sheet):
    """与预览相同的坐标解析、格子数和内存约束。"""
    with XlsxBook(path) as book:  # noqa: F821 - 同源内嵌
        return book.read_spatial(sheet, percent_cell=NumberCell)


def grid_table(numbers, cells, header_row, units_row, layers, region, delimiter=None, guard=None):
    """格子（工作表读出来的，或 `text_grid` 切开的文本）→ `(表头, 数据行)`：先裁 `region`，再从 `header_row` 起找表头（各参数见 `read_xlsx`）。
    `delimiter` 给了 = 文本表：百分号 / 小数逗号按整列写法认。"""
    if region is not None:
        if guard is not None and outside_region(numbers, cells, region) != guard:  # noqa: F821
            raise ValueError("data_header_invalid")  # 这一块之外多了或少了格子：固定范围可能漏数
        numbers, cells = region_cells(numbers, cells, region)  # noqa: F821 - 公共模块里同源的那一份
    table = [
        r
        for n, r in zip(numbers, cells)
        if any(c.strip() for c in r) and (header_row is None or n >= header_row)
    ]
    if layers is not None:
        if len(layers) > 4:
            checked_described(table, layers[1], *layers[4:])  # noqa: F821
        header, body = layered_table(table, *layers[:4])  # noqa: F821 - 公共模块里同源的那一份
        if delimiter:
            body = tag_columns(header, body, delimiter)  # noqa: F821
        return split_interval_cells(header, body)  # noqa: F821
    named = [" ".join(c) for c in zip(*table[: 2 if units_row else 1])]
    if units_row:
        del table[1]
    header, body = _trim_tail(
        fill_header([h.strip() for h in table[0]]), ((0, r) for r in table[1:])
    )
    body = [r for _, r in body]
    if delimiter:
        body = tag_columns(header, body, delimiter)  # noqa: F821
    else:
        body = settle_percent_scale(body, named)
    return (header, body) if units_row else split_interval_cells(header, body)  # noqa: F821


def read_grid(
    text, delimiter, header_row=None, units_row=False, layers=None, region=None, guard=None
):
    """文本表里的一块 / 有几层表头的文本表 → `(表头, 数据行)`：切成格子后与工作表同一套读法（`grid_table`）；只在这种表上写进脚本。"""
    numbers, cells = text_grid(text, delimiter)  # noqa: F821 - 公共模块里同源的那一份
    return grid_table(numbers, cells, header_row, units_row, layers, region, delimiter, guard)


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
    if percent_scale_mismatch(out):
        raise ValueError("tables_percent_scale_mismatch")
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


def scott_bandwidth(vals):
    """核密度的带宽规则（全产品只有这一条）：Scott 规则 `带宽 = 样本标准差 × n^(-1/5)`；标准差为 0（或 n < 2）时退到
    `|均值| × 0.05`，均值也是 0 就取 1。"""
    n = len(vals)
    sd = sd_of(vals)
    return sd * n ** (-0.2) if sd == sd and sd > 0 else (abs(mean_of(vals)) * 0.05 or 1.0)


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


# ---- 比较各组（comparison）
def comparison_data(header, rows, x, y, group, facet, order, err=None, unit=None, every_row=False):
    """每个（分面, 类别, 分组）格子里的有效 y 值（行序）。没有 x（`x` 为 None，distribution 的一种形态）时只有一个类别 `""`。
    给了 x / 分组 / 分面但格子为空的行不画；y 不是数（空、NaN、文字）的行不画。
    类别顺序：`as_given` = 首次出现；`value_desc` / `value_asc` = 按该类别全部有效值的均值排。
    `err`（误差列名，配方的 `err`）：另给 `d["errs"]`——与 `cells` 同键、同序、逐项对应的误差值（同一份行过滤：画进去的行才有；
    这一行的误差格是空 / NaN / 文字 / 负数 = NaN，即「这个点没有误差线」）。不给 `err` 时返回的字典里没有 `errs`。
    `unit`（确认过的个体编号列）：另给 `d["unit_cells"]`——与 `cells` 同键，每个个体一个数（它在这一格里各次测量的均值）；个体为空的行不画，
    类别按值排序时每个个体也只算一次。
    `every_row`：类别、分面的先后按整张表首次出现算，缺读数的行也算。"""
    xi, yi = (header.index(x) if x else None), header.index(y)
    gi = header.index(group) if group else None
    fi = header.index(facet) if facet else None
    ei = header.index(err) if err else None
    ui = header.index(unit) if unit else None
    cats, groups, panels, cells, errs, by_unit = [], [], [], {}, {}, {}
    for r in rows:
        c = r[xi].strip() if xi is not None else ""
        g = r[gi].strip() if gi is not None else ""
        p = r[fi].strip() if fi is not None else ""
        if (xi is not None and not c) or (gi is not None and not g) or (fi is not None and not p):
            continue
        u = r[ui].strip() if ui is not None else ""
        if ui is not None and not u:
            continue
        kind, v = parse_cell(r[yi])
        if kind != "numeric":
            continue
        cats.append(c)
        groups.append(g)
        panels.append(p)
        cells.setdefault((p, c, g), []).append(v)
        by_unit.setdefault((p, c, g), {}).setdefault(u, []).append(v)
        if ei is not None:
            ek, ev = parse_cell(r[ei])
            errs.setdefault((p, c, g), []).append(ev if ek == "numeric" and ev >= 0 else math.nan)
    if every_row:
        cats = [r[xi].strip() for r in rows] if x else cats
        panels = [r[fi].strip() for r in rows] if facet else panels
    cats, groups, panels = distinct(cats), distinct(groups) or [""], distinct(panels) or [""]
    unit_cells = {k: [mean_of(vs) for vs in us.values()] for k, us in by_unit.items()}
    if order != "as_given":
        src = cells if ui is None else unit_cells
        pooled = {c: [v for (p, cc, g), vs in src.items() if cc == c for v in vs] for c in cats}
        means = {c: mean_of(vs) for c, vs in pooled.items()}
        cats = sorted(cats, key=lambda c: means[c], reverse=(order == "value_desc"))
    out = {"cats": cats, "groups": groups, "panels": panels, "cells": cells}
    if ei is not None:
        out["errs"] = errs
    if ui is not None:
        out["unit_cells"] = unit_cells
    return out


def comparison_unit_cells(d, p, g):
    """同 `comparison_cells`，但每个个体只有一个数：均值、误差线、箱线、小提琴按个体等权（ADR 0178 修订 2026-12-26）。"""
    return comparison_cells({"cats": d["cats"], "cells": d["unit_cells"]}, p, g)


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


def start_at_zero(axes):
    """纵轴从 0 起；误差线伸到 0 以下时下限跟着放下去，不切掉那一截。要等每一格都画完再调：共用纵轴的几格里，
    先画完的一格一旦定了范围，后面更高的就会被切顶。"""
    for ax in axes:
        low = min(a.dataLim.y0 for a in ax.get_shared_y_axes().get_siblings(ax))
        ax.set_ylim(bottom=1.05 * low if low < 0 else 0)


def zero_floor(axes, readings):
    """读数全部非负的面板，纵轴不出现负刻度：下限从 0 起，零值点不被坐标区裁掉。`readings` 按面板给。"""
    for ax in axes:
        shared = ax.get_shared_y_axes().get_siblings(ax)
        values = [v for a, vs in zip(axes, readings) if a in shared for v in vs]
        if not values or min(values) < 0:
            continue
        lo, hi = ax.get_ylim()
        if max(values) == 0:
            ax.set_ylim(0, 1)
            ax.set_yticks([0])
        elif any(lo <= t < 0 for t in ax.get_yticks()):
            ax.set_ylim(0, hi)
        else:
            continue
        for art in [*ax.collections, *ax.lines]:
            art.set_clip_on(False)


def keep_panels_tall(fig):
    """图例、字号定下之后，绘图区的高度仍不小于 25 mm：不够就把图加高（不超过 230 mm）。
    组名太长的图例这时放到整张图上方，图相应加高，绘图区大小不变。"""
    top = 230 / 25.4
    for _ in range(4):
        fig.draw_without_rendering()
        short = 25.2 / 25.4 * fig.dpi - min(ax.bbox.height for ax in fig.axes)
        rows = fig.axes[0].get_gridspec().nrows
        height = min(top, fig.get_figheight() + short * rows / fig.dpi)
        if short <= 0 or height <= fig.get_figheight():
            break
        fig.set_figheight(height)
        fig.tight_layout()
    if not hasattr(fig, "_tavotto_key"):
        return
    handles, labels, size, frame = fig._tavotto_key
    for ncols in range(len(labels), 0, -1):
        legend = fig.legend(
            handles, labels, loc="upper center", ncol=ncols, fontsize=size, frameon=frame
        )
        fig.draw_without_rendering()
        box = legend.get_window_extent()
        if ncols == 1 or box.width <= fig.bbox.width - 2:
            break
        legend.remove()
    taken = box.height / fig.dpi + 0.08
    height = min(top, fig.get_figheight() + taken)
    fig.set_figheight(height)
    fig.tight_layout(rect=(0, 0, 1, 1 - taken / height))


def fit_panel_grid(fig, smallest):
    """分面的物质名、组名长时：按量到的宽度换行（组名不斜排，不拆单词）。整词放不下先缩字号到 `smallest`，再减列（3 → 2 → 1）。
    同一列下方各格的组名和 n 完全相同时，只在最下一格写。名称都放得下一行、各格短边不小于 25 mm 的图一个字不改。"""
    import warnings

    with warnings.catch_warnings():  # 试某个列数时版面放不下：这里只是在量，不留告警
        warnings.filterwarnings("ignore", "Tight layout not applied")
        _fit_panel_grid(fig, smallest)


def _fit_panel_grid(fig, smallest):
    axes = list(fig.axes)
    least = 25.5 / 25.4 * fig.dpi  # 收尾排版还会挤掉一点，多留半毫米
    titles = [ax.get_title() for ax in axes]
    labels = [
        [t.get_text().partition("\n(n = ") for t in ax.get_xticklabels()]
        if type(ax.xaxis.get_major_formatter()).__name__ in ("FixedFormatter", "FuncFormatter")
        else []
        for ax in axes
    ]
    probe = fig.text(0, 0, "")

    def measure(size):
        def width(text):
            probe.set_text(text)
            probe.set_fontsize(size)
            return probe.get_window_extent().width

        return width

    title_size = axes[0].title.get_fontsize()
    tick_size = next(
        (ax.get_xticklabels()[0].get_fontsize() for ax, names in zip(axes, labels) if names), 9
    )
    title_width, name_width = measure(title_size), measure(tick_size)
    # 位置散点图的组名在图例里。先不让它参与排版：一行长组名会把绘图区挤成一条缝
    legend = axes[0].get_legend()
    entries = [t.get_text() for t in legend.get_texts()] if legend else []
    if entries:
        legend.set_in_layout(False)
        key_width = measure(legend.get_texts()[0].get_fontsize())

    def long_key(ax):
        """图例有一项比一格还宽：改放到整张图上方（`keep_panels_tall`），不挤也不裁。"""
        room = ax.bbox.width - 4.5 * legend.get_texts()[0].get_fontsize() * fig.dpi / 72
        return any(key_width(e) > room for e in entries)

    def place_key():
        if not entries:
            return
        if not long_key(axes[0]):
            legend.set_in_layout(True)
            return
        size = legend.get_texts()[0].get_fontsize()
        room = fig.bbox.width - 6 * size * fig.dpi / 72
        labels = [wrap_name(e, room, key_width) for e in entries]
        handles = getattr(legend, "legend_handles", None) or legend.legendHandles
        fig._tavotto_key = handles, labels, size, legend.get_frame_on()
        legend.remove()

    line = tick_size * fig.dpi / 72

    def slot(ax, names):
        return ax.bbox.width / (len(names) + 0.2) - line / 2

    def wrap(groups, size, lines):
        """`groups`：`[(名称, 可用宽度, [不换行的附注])]`。有整词放不下就一起缩字号，缩到下限仍不行 = None。"""
        while True:
            width = measure(size)
            if all(
                wrap_name(n, room, width, 99) is not None and all(width(t) <= room for t in tails)
                for n, room, tails in groups
            ):
                out = [wrap_name(n, room, width, lines) for n, room, _ in groups]
                return (None if None in out else out), size
            if size <= smallest:
                return None, size
            size = max(smallest, size - 0.5)

    before = {k: getattr(fig.subplotpars, k) for k in ("left", "right", "bottom", "top")}
    before.update(wspace=fig.subplotpars.wspace, hspace=fig.subplotpars.hspace)
    fig.tight_layout()
    if all(
        title_width(title) <= ax.bbox.width + line
        and all(
            max(name_width(name), name_width("(n = " + n if n else "")) <= slot(ax, names)
            for name, _, n in names
        )
        and min(ax.bbox.width, ax.bbox.height) >= least
        for ax, title, names in zip(axes, titles, labels)
    ) and not (entries and long_key(axes[0])):
        place_key()
        probe.remove()
        fig.subplots_adjust(**before)
        return

    width, start = fig.get_size_inches()
    ylabel, xlabel = axes[0].get_ylabel(), axes[0].get_xlabel()
    shared = len(axes) > 1 and axes[1] in axes[0].get_shared_y_axes().get_siblings(axes[0])
    for ncols in range(axes[0].get_gridspec().ncols, 0, -1):
        rows = (len(axes) + ncols - 1) // ncols
        grid = fig.add_gridspec(rows, ncols)
        for i, (ax, names) in enumerate(zip(axes, labels)):
            ax.set_subplotspec(grid[i // ncols, i % ncols])
            first = not shared or i % ncols == 0
            ax.tick_params(axis="y", labelleft=first)
            ax.set_ylabel(ylabel if first else "")
            ax.set_title("x")
            if names:
                ax.set_xticklabels(["x"] * len(names))
                ax.tick_params(axis="x", labelbottom=True)
            ax.set_xlabel(xlabel)
        fig.set_size_inches(width, start)
        fig.tight_layout()
        room = min(ax.bbox.width for ax in axes)
        limit = None if ncols == 1 else 3
        heads, head_size = wrap([(t, room + line / 2, []) for t in titles], title_size, limit)
        flat = [
            (name, slot(ax, names), ["(n = " + n] if n else [])
            for ax, names in zip(axes, labels)
            for name, _, n in names
        ]
        ticks, size = wrap(flat, tick_size, limit and 4)
        if ncols > 1 and (room < least or heads is None or ticks is None):
            continue
        # 只有数据换过、缩到下限仍有整词放不下时走到这里：整词原样留着
        if heads is None:
            heads = [wrap_name(t, room, measure(head_size)) for t in titles]
        if ticks is None:
            ticks = [wrap_name(n, w, measure(size)) for n, w, _ in flat]
        queue = iter(ticks)
        full = [[next(queue) + sep + n for _, sep, n in names] for names in labels]
        for i, ax in enumerate(axes):
            ax.set_title(heads[i])
            ax.title.set_fontsize(head_size)
            if full[i]:
                ax.tick_params(axis="x", labelsize=size)
            if not full[i]:
                continue
            ax.set_xticklabels(full[i])
            below = full[i + ncols :: ncols]
            if below and all(other == full[i] for other in below):
                ax.tick_params(axis="x", labelbottom=False)
                ax.set_xlabel("")
        for _ in range(8):
            short = 30 / 25.4 * fig.dpi - min(ax.bbox.height for ax in axes)
            if short < 2 or fig.get_figheight() >= 230 / 25.4:
                break
            fig.set_figheight(min(230 / 25.4, fig.get_figheight() + short * rows / fig.dpi))
            fig.tight_layout()
        if min(min(ax.bbox.width, ax.bbox.height) for ax in axes) >= least:
            break
    place_key()
    probe.remove()


def cell_counts(d):
    return sorted({len(v) for v in d.get("unit_cells", d["cells"]).values()})


def category_labels(d, p, with_n, *, wrap=0):
    """横轴刻度文字：类别名；各格 n 不一样时再加一行 n（有分组时按组的顺序用 / 隔开）。确认过个体的表，n 是个体数。"""
    cells = d.get("unit_cells", d["cells"])
    out = []
    for c in d["cats"]:
        label = c
        if wrap:
            import textwrap

            label = textwrap.fill(c, wrap, break_long_words=False, break_on_hyphens=False)
        if with_n:
            n = "/".join(str(len(cells.get((p, c, g), []))) for g in d["groups"])
            out.append(f"{label}\n(n = {n})")
        else:
            out.append(label)
    return out


# ---- 变化趋势（trend）
def trend_data(
    header,
    rows,
    x,
    ys,
    group,
    facet,
    unit,
    x_is_date,
    err=None,
    by_row=False,
    negate=False,
    base=None,
    endpoints=False,
):
    """每个（分面, 分组, y 列, 个体）一条序列 `(xs, vals)`，按 x 稳定排序（同 x 保持行序）。x 不是值（日期格式不对 / 非数）、
    分组 / 分面 / 个体为空的行不画；y 不是数 → NaN（折线在这里断开，不插值不填 0）。
    `err`（误差列名，配方的 `err`：单个 y 是一个列名，多个 y 是与 `ys` 等长的列名数组，每个 y 配各自的）：另给 `d["errs"]`——每个（分面, 分组, y 列）一条 `(xs, ys, 误差)`，只含 x 与 y 都有值的行，按 x 稳定排序；
    误差格是空 / NaN / 文字 / 负数 = NaN（这个点没有误差线）。不给 `err` 时返回的字典里没有 `errs`。
    `endpoints`：误差列另有对应的上下界时，用中心值减下界、上界减中心值，保留不对称的两侧。
    `by_row`：横轴来回扫描的曲线，序列按行的先后、不按 x 排序。`negate`：每个 y 取负（阻抗谱按惯例画 −Z″，轴标题写明负号）。
    `base`（`(背景列, 从第几个 y 起)`）：分峰图里峰列不含背景时，把这几个 y 逐行加上背景列的值；背景缺的那一点不画。"""
    xi = header.index(x)
    bi = header.index(base[0]) if base else None
    yis = [header.index(y) for y in ys]
    gi = header.index(group) if group else None
    fi = header.index(facet) if facet else None
    ui = header.index(unit) if unit else None
    eis = None
    if err:
        eis = [header.index(e) for e in ([err] if isinstance(err, str) else err)]
        if endpoints:
            limits = [
                (header.index(header[e] + " lower"), header.index(header[e] + " upper"))
                for e in eis
            ]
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
            if negate and kind == "numeric":
                v = 0.0 - v
            if bi is not None and k >= base[1] and kind == "numeric":
                bkind, bv = parse_cell(r[bi])
                kind, v = (kind, v + bv) if bkind == "numeric" else ("missing", None)
            series.setdefault((p, g, y, u), []).append((xv, v if kind == "numeric" else math.nan))
            if eis is not None and kind == "numeric":
                ek, ev = parse_cell(r[eis[k]])
                spread = ev if ek == "numeric" and ev >= 0 else math.nan
                if endpoints:
                    a, b = limits[k]
                    _, low = parse_cell(r[a])
                    _, high = parse_cell(r[b])
                    if not low <= v <= high:
                        raise ValueError("data_header_invalid")
                    spread = (v - low, high - v)
                epoints.setdefault((p, g, y), []).append((xv, v, spread))
    out = {}
    for key, pairs in series.items():
        if not by_row:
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


def trend_unit_pool(d, p, g, y):
    """同 `trend_pool`，但每个个体在每个 x 上只有一个数（它在那里各次测量的均值）：汇总线与误差带按个体等权，测量次数多的个体不多占分量
    （ADR 0178 修订 2026-12-26）。"""
    pairs = []
    for _, xs, vals in trend_units(d, p, g, y):
        at = {}
        for a, b in zip(xs, vals):
            at.setdefault(a, [])
            if b == b:
                at[a].append(b)
        pairs += [(a, mean_of(vs) if vs else math.nan) for a, vs in at.items()]
    pairs.sort(key=lambda t: t[0])
    return [a for a, _ in pairs], [b for _, b in pairs]


def trend_error_points(d, p, g, y):
    """误差线取自现成的误差列：这一条（分面 p、分组 g、y 列）里每个有误差值的点 `(x, y, 误差)`；误差是空 / NaN 的点不出现在这里（点仍由点 / 线那一层画出来）。"""
    xs, ys, errs = d["errs"].get((p, g, y), ([], [], []))
    keep = [(a, b, c) for a, b, c in zip(xs, ys, errs) if c == c]
    widths = [k[2] for k in keep]
    if widths and isinstance(widths[0], tuple):
        widths = [list(side) for side in zip(*widths)]
    return [k[0] for k in keep], [k[1] for k in keep], widths


def finite_pairs(xs, vals):
    keep = [(a, b) for a, b in zip(xs, vals) if b == b]
    return [a for a, _ in keep], [b for _, b in keep]


def dots_apart(xs, ax, diameter=3.0):
    """折线图里「点」那一层要不要画出圆点：这一条序列沿横轴的**不同位置**一个挨一个排开，每个占 `diameter`（pt，= `scatter(s=9)` 的圆点直径）；
    排不进坐标区的物理宽度（图宽 × 子图占比，pt）就说明圆点已经相互叠住——叠成一条粗色带，线反而看不清——此时返回 False，调用方不画圆点、只留线。
    数的是不同的横轴位置而不是行数：同一位置上的重复测量（上下错开）不横向挤占。判一次、画图时的版面为准。"""
    width = ax.get_position().width * ax.figure.get_figwidth() * 72.0
    return bool(len({x for x in xs if x == x}) * diameter <= width)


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
    widths = [k[2] for k in keep]
    if widths and isinstance(widths[0], tuple):
        widths = [list(side) for side in zip(*widths)]
    return [k[0] for k in keep], [k[1] for k in keep], widths, [k[3] for k in keep]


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


# ---- 看两个量的关系（relationship）
def relationship_data(header, rows, x, y, group, facet, every_row=False):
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
    if every_row:  # 同 `comparison_data`：缺读数的行也定先后
        groups = [r[gi].strip() for r in rows] if group else groups
        panels = [r[fi].strip() for r in rows] if facet else panels
    return {"panels": distinct(panels) or [""], "groups": distinct(groups) or [""], "pairs": pairs}


def relationship_pairs(d, p, g):
    return d["pairs"].get((p, g), ([], []))


def identity_limits(d):
    """y = x 参考线与两根轴共用的范围：整张图里全部 x、y 的最小到最大，两头各留 4%（全部值相同时留 0.5）。"""
    vs = [v for xs, ys in d["pairs"].values() for v in xs + ys]
    if not vs:
        return [0.0, 1.0]
    lo, hi = min(vs), max(vs)
    pad = (hi - lo) * 0.04 or 0.5
    return [lo - pad, hi + pad]


# ---- 构成图（composition 族：每行是一个整体，几列是它的组成部分）
def composition_data(header, rows, x, ys):
    """构成图的数据：类别那一格不空的行（行序）→ `{cats, parts: {部分列: [值…]}}`。部分那一格不是数（空 / 文字 / NaN）记 0——那一段没有高度，
    整行不丢（类别还在横轴上）。"""
    xi = header.index(x)
    yis = [header.index(y) for y in ys]
    cats, parts = [], {y: [] for y in ys}
    for r in rows:
        name = r[xi].strip()
        if not name:
            continue
        cats.append(name)
        for y, yi in zip(ys, yis):
            kind, v = parse_cell(r[yi])
            parts[y].append(v if kind == "numeric" and v == v else 0.0)
    return {"cats": cats, "parts": parts}


def share_data(header, rows, x, y, whole, one_whole):
    """占比图的数据（ADR 0178 修订 2026-12-15）：换算成百分比，形状同 `composition_data`，另带 `order`（各段的名字，按叠的顺序）。
    `one_whole`：只有一根柱（名字 = 计数列名），每个类别（行序）一段 = 计数 / 合计 × 100；`whole`：每行一根柱，两段 = 部分 / 整体 × 100 与
    （整体 − 部分）/ 整体 × 100，第二段的名字是「整体列名 − 部分列名」。类别那一格为空、取值不是数、整体不是正数的行不画（校验通过的表里没有这种行）。"""
    xi, yi = header.index(x), header.index(y)
    wi = header.index(whole) if whole else None
    good = []
    for r in rows:
        name = r[xi].strip()
        kind, v = parse_cell(r[yi])
        if not name or kind != "numeric" or v != v:
            continue
        w = None
        if wi is not None:
            kw, w = parse_cell(r[wi])
            if kw != "numeric" or w != w or w <= 0:
                continue
        good.append((name, v, w))
    if one_whole:
        total = sum(v for _n, v, _w in good)
        parts = {n: [100.0 * v / total if total > 0 else 0.0] for n, v, _w in good}
        return {"cats": [y], "parts": parts, "order": [n for n, _v, _w in good]}
    rest = f"{whole} \u2212 {y}"
    return {
        "cats": [n for n, _v, _w in good],
        "parts": {
            y: [100.0 * v / w for _n, v, w in good],
            rest: [100.0 * (w - v) / w for _n, v, w in good],
        },
        "order": [y, rest],
    }


def composition_bars(d, ys, stacked):
    """每个部分一组柱 `(位置, 底, 高, 宽)`：堆叠 = 同一位置按部分的顺序依次往上叠；并排 = 每个位置里各部分左右排开、底都是 0。"""
    n, k = len(d["cats"]), len(ys)
    out = {}
    base = [0.0] * n
    for j, y in enumerate(ys):
        hs = list(d["parts"][y])
        if stacked:
            out[y] = ([float(i) for i in range(n)], list(base), hs, 0.7)
            base = [b + h for b, h in zip(base, hs)]
        else:
            w = 0.8 / k
            out[y] = ([i - 0.4 + w * (j + 0.5) for i in range(n)], [0.0] * n, hs, w)
    return out


# ---- 配对（paired 族：同一批对象在两个条件下各测一次）
def paired_data(header, rows, x, y, unit):
    """配对的数据：条件（横轴那一列的取值，按第一次出现的顺序）与每个对象在各条件下的值（对象按第一次出现的顺序）。
    条件 / 对象那一格为空、值不是数（空 / 文字 / NaN）的行不算。"""
    xi, yi, ui = header.index(x), header.index(y), header.index(unit)
    levels, order, vals = [], [], {}
    for r in rows:
        lv, u = r[xi].strip(), r[ui].strip()
        kind, v = parse_cell(r[yi])
        if not lv or not u or kind != "numeric" or v != v:
            continue
        if lv not in levels:
            levels.append(lv)
        if u not in vals:
            order.append(u)
            vals[u] = {}
        vals[u][lv] = v
    return {"levels": levels, "units": [(u, vals[u]) for u in order]}


def paired_points(d):
    """每个对象在每个条件下的点 `(位置, 值)`（位置 = 条件的序号；只缺一个条件的对象也画它那一个点）。"""
    xs, ys = [], []
    for i, lv in enumerate(d["levels"]):
        for _u, m in d["units"]:
            if lv in m:
                xs.append(float(i))
                ys.append(m[lv])
    return xs, ys


def paired_segments(d):
    """两个条件都有值的对象各一条连线 `(对象, [0, 1], [前, 后])`。"""
    if len(d["levels"]) < 2:
        return []
    a, b = d["levels"][:2]
    return [(u, [0.0, 1.0], [m[a], m[b]]) for u, m in d["units"] if a in m and b in m]


def paired_cells(d):
    """每个条件的全部值（给 `comparison_hlines` 画均值短线）。"""
    return [(i, [m[lv] for _u, m in d["units"] if lv in m]) for i, lv in enumerate(d["levels"])]


# ---- 平面分布图（relationship 族的 field_map：两个坐标是位置，颜色表示每个位置的数值）
def field_data(header, rows, x, y, c):
    """三列都是有限数的行（行序）：`{xs, ys, cs}`；任何一列是空 / NaN / 文字的行不画（缺失就是缺失，不补、不插值）。
    位置写了、数值空着的行另记在 `{gap_xs, gap_ys}`：那里没有测到，网格要把它留白（`field_grid`）。"""
    xi, yi, ci = header.index(x), header.index(y), header.index(c)
    xs, ys, cs, gap_xs, gap_ys = [], [], [], [], []
    for r in rows:
        kx, vx = parse_cell(r[xi])
        ky, vy = parse_cell(r[yi])
        kc, vc = parse_cell(r[ci])
        if kx != "numeric" or ky != "numeric":
            continue
        if kc == "numeric":
            xs.append(vx)
            ys.append(vy)
            cs.append(vc)
        else:
            gap_xs.append(vx)
            gap_ys.append(vy)
    return {"xs": xs, "ys": ys, "cs": cs, "gap_xs": gap_xs, "gap_ys": gap_ys}


def field_key(v):
    """同一个格点的坐标被浮点噪声拆开时合并它们：保留 9 位有效数字（只用来判「是不是同一个位置 / 同一行同一列」，画出来的是原值）。"""
    return float(f"{v:.9g}")


def field_edges(centers):
    """一条轴上各格的边界（`len + 1` 个）；间距看不出规则时回 None。格子会涂满到边界，所以只有两种间距这样画：

    * 差不多均匀：至少 3 个位置，相邻两段间距相差不超过 1.5 倍，边界取中点、两端各外推半格
      （均匀网格里整行整列没测，那一段至少是旁边的 2 倍；时间戳抖动仍算均匀）；
    * 等比（1、2、4、8…，稀释系列）：至少 4 个正数，每一步的倍数都不小于 1.5、彼此相差不超过 1.3 倍（容得下 1、3、10 与 1、2、5、10
      这类取整），边界取几何中点；缺一步，那一步的倍数就是旁边的平方。前面可以多一个 0（不加药），它的格子到第一个剂量的下边界为止。"""
    steps = [b - a for a, b in zip(centers, centers[1:])]
    if len(steps) >= 2 and all(max(p, q) <= 1.5 * min(p, q) for p, q in zip(steps, steps[1:])):
        mids = [a + d / 2 for a, d in zip(centers, steps)]
        return [centers[0] - steps[0] / 2, *mids, centers[-1] + steps[-1] / 2]
    doses = centers[1:] if centers[0] == 0 else centers
    if len(doses) < 4 or doses[0] <= 0:
        return None
    folds = [b / a for a, b in zip(doses, doses[1:])]
    if min(folds) < 1.5 or max(folds) > 1.3 * min(folds):
        return None
    mids = [a * math.sqrt(f) for a, f in zip(doses, folds)]
    low = doses[0] / math.sqrt(folds[0])
    return [*([-low] if centers[0] == 0 else []), low, *mids, doses[-1] * math.sqrt(folds[-1])]


def field_grid(xs, ys, cs, gap_xs=(), gap_ys=()):
    """位置恰好铺满一张规则网格（横坐标的取值 × 纵坐标的取值，每个组合恰好一个值，两个方向间距都规则）时回
    `{x, y, x_edges, y_edges, z}`（`z[纵][横]`，原值，不插值；`gap_xs` / `gap_ys` 是写了位置但没有数值的格子，记 NaN、留白）；
    否则（交错的晶格、缺格点、同一位置多行、间距不规则）回 None，调用方改画按点距定大小的散点，不把色块涂到没测的地方。"""
    cells = {}
    for x, y, c in zip(xs, ys, cs):
        key = (field_key(x), field_key(y))
        if key in cells:
            return None
        cells[key] = c
    for x, y in zip(gap_xs, gap_ys):
        cells.setdefault((field_key(x), field_key(y)), math.nan)
    ux = sorted({x for x, _y in cells})
    uy = sorted({y for _x, y in cells})
    if len(ux) * len(uy) != len(cells):
        return None
    x_edges, y_edges = field_edges(ux), field_edges(uy)
    if x_edges is None or y_edges is None:
        return None
    z = [[cells[x, y] for x in ux] for y in uy]
    return {"x": ux, "y": uy, "x_edges": x_edges, "y_edges": y_edges, "z": z}


def field_limits(cs):
    """色阶的两端 `(下, 上, 以 0 为中心)`：数值有正有负（以 0 为参考的量，如相对均值的高度）时两端对称、用发散色图，否则取数据的最小 / 最大、用顺序色图。
    不裁剪、不取分位数（极端值照样占一个颜色）；全部相同的值把两端各拉开一点，免得色条退化。"""
    lo, hi = min(cs), max(cs)
    if lo < 0 < hi:
        m = max(-lo, hi)
        return -m, m, True
    if lo == hi:
        pad = abs(lo) * 0.5 or 1.0
        return lo - pad, hi + pad, False
    return lo, hi, False


def matrix_data(header, rows, x, ys):
    """热图的数据（ADR 0178 修订 2026-12-15）：每行一个对象（名字在 `x` 列）、每列一个样本，格子里是原值——不聚类、不标准化、不改行列次序。
    不是数的格子记 NaN（规则只对完整的矩阵给热图）。→ `{"names": 行名, "cols": 列名, "z": 行 × 列, "lo" / "hi": 色阶两端}`；
    色阶取数据的最小 / 最大（sciviz G-023：不凭有负数就用发散色图），全部相同时两端各拉开一点。"""
    xi = header.index(x)
    idx = [header.index(c) for c in ys]
    names, z = [], []
    for r in rows:
        names.append(r[xi].strip())
        line = []
        for i in idx:
            kind, v = parse_cell(r[i])
            line.append(v if kind == "numeric" else float("nan"))
        z.append(line)
    flat = [v for line in z for v in line if v == v]
    lo, hi = (min(flat), max(flat)) if flat else (0.0, 1.0)
    if lo == hi:
        pad = abs(lo) * 0.5 or 1.0
        lo, hi = lo - pad, hi + pad
    return {"names": names, "cols": list(ys), "z": z, "lo": lo, "hi": hi}


def interval_data(header, rows, x, ys):
    """森林图的数据：每行一个对象（名字在 `x` 列）、`ys` = 估计值 / 下限 / 上限，按表里的先后从上到下。
    → `{"names", "est", "pos", "seg_x", "seg_y"}`；`seg_*` 是全部区间线连成的一条折线，两条之间以 NaN 断开。"""
    xi = header.index(x)
    ei, li, hi = (header.index(c) for c in ys)
    out = {"names": [], "est": [], "pos": [], "seg_x": [], "seg_y": []}
    for r in rows:
        got = [parse_cell(r[i]) for i in (ei, li, hi)]
        if any(kind != "numeric" for kind, _v in got):
            continue
        p = float(len(out["pos"]))
        out["names"].append(r[xi].strip())
        out["est"].append(got[0][1])
        out["pos"].append(p)
        out["seg_x"] += [got[1][1], got[2][1], math.nan]
        out["seg_y"] += [p, p, math.nan]
    return out


def constant_value(header, rows, col):
    """整列同一个数的那个数（`ref_lines`）：取第一个有数的格子；整列没有数 = None。"""
    i = header.index(col)
    for r in rows:
        kind, v = parse_cell(r[i])
        if kind == "numeric":
            return v
    return None


def field_spacing(xs, ys, w, h, xlim, ylim):
    """点与它最近的邻点的距离的中位数，量的是**画出来的**尺寸（pt）：坐标区 `w` × `h` pt、范围 `xlim` / `ylim`。用格子哈希找最近邻，近线性；
    重合的点（距离 0）不算；点太多时只抽一部分点当「查询点」（邻点仍从全部点里找）。不到两个有效点回 0。"""
    n = len(xs)
    if n < 2 or not (w > 0 and h > 0) or xlim[1] == xlim[0] or ylim[1] == ylim[0]:
        return 0.0
    sx = w / (xlim[1] - xlim[0])
    sy = h / (ylim[1] - ylim[0])
    px = [(x - xlim[0]) * sx for x in xs]
    py = [(y - ylim[0]) * sy for y in ys]
    cell = max(math.sqrt(w * h / n), 1e-6)
    buckets = {}
    for i, (a, b) in enumerate(zip(px, py)):
        buckets.setdefault((int(a // cell), int(b // cell)), []).append(i)
    reach = int(max(w, h) // cell) + 2
    found = []
    for i in range(0, n, max(1, n // 4000)):
        a, b = px[i], py[i]
        cx, cy = int(a // cell), int(b // cell)
        best = math.inf
        k = 0
        while k <= reach:
            if k == 0:
                ring = [(cx, cy)]
            else:
                ring = [(gx, gy) for gx in range(cx - k, cx + k + 1) for gy in (cy - k, cy + k)]
                ring += [(gx, gy) for gy in range(cy - k + 1, cy + k) for gx in (cx - k, cx + k)]
            for key in ring:
                for j in buckets.get(key, ()):
                    if j != i:
                        dd = math.hypot(px[j] - a, py[j] - b)
                        if 0 < dd < best:
                            best = dd
            if best <= k * cell:
                break
            k += 1
        if best < math.inf:
            found.append(best)
    if not found:
        return 0.0
    found.sort()
    mid = len(found) // 2
    return found[mid] if len(found) % 2 else (found[mid - 1] + found[mid]) / 2


def field_figsize(xs, ys, width, height):
    """等比例的场图按数据的长宽比定画布高度：坐标区约占画布宽度的六成（其余给纵轴标题 / 刻度与色条），高度随之，再加横轴标题 / 刻度的固定留白；
    窄长或宽扁的区域把高度限制在 `width` 的 0.3–1.3 倍内。`width` / `height` 是缺省画布（英寸），数据范围量不出来就用缺省。"""
    xr, yr = max(xs) - min(xs), max(ys) - min(ys)
    if not (xr > 0 and yr > 0):
        return width, height
    tall = 0.62 * width * yr / xr + 0.75
    return width, min(max(tall, 0.3 * width), 1.3 * width)


def fit_field_markers(fig, ax, art, xs, ys):
    """场图散点的标记大小：直径 = 最近邻点距（pt）的中位数，点铺得开又不互相糊住；坐标范围各向外多留半个标记，边上的点不被切掉。
    要在排版收尾（`tight_layout` / `fit_fonts`）之后调用——大小取决于坐标区最后画出来的尺寸。点距量不出来（不到两个点）就保持原大小。"""
    ppi = 72.0 / fig.dpi
    for rnd in range(2):  # 留白会让等比例的坐标区略微缩小：量两轮，第二轮按留白之后的尺寸定大小
        ax.apply_aspect()
        box = ax.get_window_extent()
        w, h = box.width * ppi, box.height * ppi
        xlim, ylim = ax.get_xlim(), ax.get_ylim()
        d = field_spacing(xs, ys, w, h, xlim, ylim)
        if d <= 0:
            return
        if rnd == 0:
            px, py = d / 2 / (w / (xlim[1] - xlim[0])), d / 2 / (h / (ylim[1] - ylim[0]))
            ax.set_xlim(min(xs) - px, max(xs) + px)
            ax.set_ylim(min(ys) - py, max(ys) + py)
    art.set_sizes([d * d])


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


# ---- 大表缩减（ADR 0178 修订·大表）：流式一遍，内存只与「箱数 × 系列数」有关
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
    x 或 y 不是有限数的行不画）。每个系列留下 **均匀抽样 + 四个极值点**：第 i 个有效点的 `i × 黄金分割` 的小数部分小于 1/K 就留（K 是 2 的幂，留下的
    超过 `spec["points"]` 就翻倍并丢掉不再满足的，一遍扫完、不要先知道行数）。不用「每 K 个取一个」：按 8 孔、16 通道循环写的表里，
    那样会只剩其中一个孔（ADR 0178 修订 2026-12-30）；极值点 = x 与 y 各自的最小 / 最大所在行（并列取先出现的），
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
        turn = i * 2654435769 % 2**32  # i × 黄金分割的小数部分，放大 2³² 倍
        if turn * st["k"] < 2**32:
            st["kept"].append((turn, row))
            while len(st["kept"]) > cap:
                st["k"] *= 2
                st["kept"] = [t for t in st["kept"] if t[0] * st["k"] < 2**32]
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


def signif_marks(fig, ax, d, marks, size, width):
    """显著性标注：`marks` 每一处是 `(类别, 分组, 类别, 分组, 文字)`，画成括号加文字。括号压在它跨过的数据之上，跨得近的在下、远的在上，
    互相错开；纵轴只往上放宽，下限不动。间距按磅算（与图多高无关），数据区被挤到不足一半时把图加高（到 9 英寸为止）。
    调用前图要先排过版；可以重复调用（先撤掉上一次画的），排版变了就再摆一次。"""
    from matplotlib.collections import PathCollection
    from matplotlib.patches import PathPatch
    from matplotlib.path import Path

    for old in getattr(ax, "_tavotto_signif", []):
        old.remove()
    scale = ax.transScale
    lo, hi = (scale.transform((0.0, v))[1] for v in ax.get_ylim())
    first = getattr(ax, "_tavotto_signif_top", None)
    if first is None:
        first = ax._tavotto_signif_top = hi
    fig.draw_without_rendering()

    # 画出来的东西各占哪一段横轴、多高（纵向换成刻度变换之后的值，之后改纵轴上限不影响它）
    box = ax.bbox
    x_lo, x_hi = ax.get_xlim()

    def piece(points):
        points = [(x, y) for x, y in points if x == x and y == y]
        if points:
            xs = [x_lo + (x - box.x0) / box.width * (x_hi - x_lo) for x, _ in points]
            top = max(lo + (y - box.y0) / box.height * (hi - lo) for _, y in points)
            pieces.append((min(xs), max(xs), top))

    pieces = []
    for line in ax.lines:
        if line.get_transform() == ax.transData:
            pts = ax.transData.transform(line.get_xydata())
            for k in range(len(pts)):
                piece(pts[k : k + 2])
                piece(pts[k : k + 1])
    for col in ax.collections:
        if isinstance(col, PathCollection):
            for xy in ax.transData.transform(col.get_offsets()):
                piece([xy])
        else:
            for path in col.get_paths():
                piece(col.get_transform().transform(path.vertices))
    for patch in ax.patches:
        ext = patch.get_window_extent()
        piece([(ext.x0, ext.y0), (ext.x1, ext.y1)])

    ng = len(d["groups"])
    todo = []
    for ca, ga, cb, gb, text in marks:
        a, b = sorted(
            cell_pos(d["cats"].index(c), d["groups"].index(g), ng) for c, g in ((ca, ga), (cb, gb))
        )
        art = ax.text((a + b) / 2, ax.get_ylim()[0], text, ha="center", va="bottom", fontsize=size)
        art._tavotto_signif = True
        ext = art.get_window_extent(fig.canvas.get_renderer())
        half = ext.width / box.width * (x_hi - x_lo) / 2
        pad = 0.4 / ng
        left = min(a - pad, (a + b) / 2 - half)
        right = max(b + pad, (a + b) / 2 + half)
        todo.append((b - a, a, b, left, right, art, ext.height * 72 / fig.dpi))
    todo.sort(key=lambda t: t[:2])
    gap, tick, step = 4.0, 2.5, 2.0  # 磅：离数据多远、两端短线多长、上下两处之间留多少

    def place(top):
        """纵轴上限是 `top` 时每一处的高度，与装得下它们要的上限。"""
        pt = (top - lo) / (ax.bbox.height * 72 / fig.dpi)
        done, need = [], first
        for _, _, _, left, right, _, tall in todo:
            y = (
                max([t for x0, x1, t in pieces if x1 >= left and x0 <= right], default=lo)
                + gap * pt
            )
            for x0, x1, t in done:
                if x1 > left and x0 < right:
                    y = max(y, t + step * pt)
            done.append((left, right, y + (tick + tall) * pt))
            need = max(need, done[-1][2] + step * pt)
        return [t - (tick + it[6]) * pt for (_, _, t), it in zip(done, todo)], need, pt

    while True:
        top, fits = first, False
        for _ in range(80):
            ys, need, pt = place(top)
            if need <= top * (1 + 1e-9) + 1e-12 * abs(top - lo):
                fits = True
                break
            if (first - lo) < 0.5 * (need - lo):
                break
            top = need + 1e-6 * (need - lo)
        w, h = fig.get_size_inches()
        if fits or h >= 9.0:
            break
        fig.set_size_inches(w, min(9.0, h + 0.2))
        fig.tight_layout()
        fig.draw_without_rendering()
    if not fits:  # 图已经最高还放不下：照放，数据区让出来
        for _ in range(400):
            ys, need, pt = place(top)
            if need <= top or (first - lo) < 0.2 * (need - lo):
                break
            top = need
        top = max(top, need)
    back = scale.inverted()

    def value(v):
        return back.transform((0.0, v))[1]

    ax.set_ylim(top=value(top))
    drawn = []
    for (_, a, b, _, _, art, _), y in zip(todo, ys):
        low, high = value(y), value(y + tick * pt)
        # 形状而不是曲线：换配色、数系列时不会被当成一条数据
        mark = PathPatch(
            Path([(a, low), (a, high), (b, high), (b, low)]),
            facecolor="none",
            edgecolor="black",
            linewidth=width,
            joinstyle="miter",
            clip_on=False,
        )
        ax.add_patch(mark)
        art.set_position(((a + b) / 2, high))
        drawn += [mark, art]
    ax._tavotto_signif = drawn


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
        if b.width > 0 or b.height > 0  # 线段示意是平的（高 0），也会盖住曲线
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
    for text in ax.texts:  # 显著性标注的星号 / P 值也不许压
        if getattr(text, "_tavotto_signif", False):
            t = text.get_window_extent()
            if any(t.overlaps(b) for b in boxes):
                return True
    return False


def build_legend(ax, loc=None, outside=False, fontsize=None, ncol=None):
    """照原来的条目重建这个坐标区的图例（色块、间距跟着字号走）。`outside`：放到坐标区外，摆法取 `ax._tavotto_legend`（没有就是 `above`）：
    `above` = 正上方，列数取「宽度不超过坐标区」的最大值；`right` = 坐标区右侧、顶端对齐，一列（`ncol` 给了就用它；加宽画布由 `relieve_legend` 做，这里只摆图例）。"""
    old = ax.get_legend()
    handles = getattr(old, "legend_handles", None) or old.legendHandles
    labels = [t.get_text() for t in old.get_texts()]
    size = fontsize if fontsize is not None else old.get_texts()[0].get_fontsize()
    frame = old.get_frame_on()
    if not outside:
        return ax.legend(handles, labels, loc=loc or "best", fontsize=size, frameon=frame)
    if getattr(ax, "_tavotto_legend", None) == "right":
        return ax.legend(
            handles,
            labels,
            loc="upper left",
            bbox_to_anchor=(1.0, 1.0),
            borderaxespad=0.8,
            ncol=ncol or getattr(ax, "_tavotto_legend_cols", 1),
            fontsize=size,
            frameon=frame,
        )
    # 分格图的格名（子图标题）也在坐标区正上方：图例从标题的上沿起摆。锚点仍写成坐标区分数（编辑器里图例位置照样能改）；
    # 标题高度是固定的磅数，坐标区高度变了分数要重算（`seat_above_titles`）
    y, rise = 1.02, None
    if ax.get_title():
        ax.figure.draw_without_rendering()
        rise = (ax.title.get_window_extent().y1 - ax.bbox.y1) / ax.figure.dpi + 2 / 72
        y = 1.0 + rise * ax.figure.dpi / ax.bbox.height
    leg = None
    for cols in range(len(labels), 0, -1):
        leg = ax.legend(
            handles,
            labels,
            loc="lower left",
            bbox_to_anchor=(0.0, y),
            borderaxespad=0.0,
            ncol=cols,
            fontsize=size,
            frameon=frame,
        )
        ax.figure.draw_without_rendering()
        if leg.get_window_extent().width <= ax.bbox.width + 1:
            break
    leg._tavotto_rise = rise
    return leg


def seat_above_titles(fig):
    """挪到子图标题之上的图例：按此刻的坐标区高度重写锚点。改了锚点要再排版，排版又改高度，收敛到不再动为止；最后一次只写锚点。"""
    for again in (True, True, True, False):
        fig.draw_without_rendering()
        moved = False
        for ax in fig.axes:
            leg = ax.get_legend()
            rise = getattr(leg, "_tavotto_rise", None)
            if rise is None:
                continue
            y = 1.0 + rise * fig.dpi / ax.bbox.height
            was = leg.get_bbox_to_anchor().transformed(ax.transAxes.inverted()).y0
            if abs(y - was) > 1e-3:
                leg.set_bbox_to_anchor((0.0, y))
                moved = True
        if not (moved and again):
            return
        fig.tight_layout()


def plot_share(fig, ax):
    """排完版（`tight_layout`）之后，绘图区占画布的比例：高度占画布高度的比例，与（每个坐标区的）宽度占画布宽度 / 坐标区个数的比例，取小的那个——
    图例太宽把坐标区挤窄，同样算挤扁。放在上方的图例比坐标区还宽 = 0：它左对齐在坐标区上，
    每排一次版坐标区就再让出一截，几次就缩成一条，第一次量到的大小不算数。只是量：量完把子图边距还原，图不因为这一问而变。"""
    names = ("left", "right", "bottom", "top", "wspace", "hspace")
    saved = {k: getattr(fig.subplotpars, k) for k in names}
    fig.tight_layout()
    fig.draw_without_rendering()
    share = min(ax.bbox.height / fig.bbox.height, ax.bbox.width * len(fig.axes) / fig.bbox.width)
    leg = ax.get_legend()
    if (
        leg is not None
        and getattr(ax, "_tavotto_legend", None) in (None, "above")
        and leg.get_window_extent().width > ax.bbox.width + 1
    ):
        share = 0.0
    fig.subplots_adjust(**saved)
    return share


def relieve_legend(fig, ax, floor=None, least=0.40, max_width=None):
    """挪到图外的图例把绘图区挤扁了（`plot_share` 不到 `least`：坐标区高度不到画布高度、或宽度不到画布宽度 / 坐标区个数的四成）才动，够高的一个字不改。动法：图例挪到**最右边那个坐标区的右侧**、顶端对齐
    （一列；比坐标区高才加列），再把画布加宽一个图例的宽度——坐标区大小不变，图例不再占竖向的地方。图例本身宽过原画布宽度的六成（名字很长）
    才把它的字号一次 0.5 pt 往下退，不低于 max(期刊字号下限, 6 pt)。返回图例现在所在的坐标区。
    `max_width`（英寸，只有请求带了期刊规范、且规范写了图宽时才给）：画布加宽后的总宽度不超过它——在上限内尽量加宽，剩下的由坐标区让出，让出之后 `plot_share`
    仍到不了 `least` 或图例伸出画布，就退回「图例在上方」那一档，再把图例字号一次 0.5 pt 往下退（不低于 max(期刊字号下限, 6 pt)）。不给 = 不设上限。"""
    if plot_share(fig, ax) >= least:
        return ax
    lowest = 6.0 if floor is None else max(6.0, floor)
    old = ax.get_legend()
    handles = getattr(old, "legend_handles", None) or old.legendHandles
    labels = [t.get_text() for t in old.get_texts()]
    size0, frame = old.get_texts()[0].get_fontsize(), old.get_frame_on()
    size = size0
    target = max(fig.axes, key=lambda a: a.get_position().x1)
    if target is not ax:  # 多个子图：图例随最右边那一格走，不压在别的子图上
        old.remove()
        target.legend(handles, labels, fontsize=size, frameon=frame)
    target._tavotto_legend = "right"
    width, height = fig.get_size_inches()
    cap = None if max_width is None else max(max_width, width)
    while True:
        fits = False
        for cols in range(1, len(labels) + 1):
            fig.set_size_inches(width, height)
            target._tavotto_legend_cols = cols
            leg = build_legend(target, outside=True, fontsize=size)
            fig.draw_without_rendering()
            wide = width + leg.get_window_extent().width / fig.dpi
            fig.set_size_inches(wide if cap is None else min(wide, cap), height)
            fig.tight_layout()
            fig.draw_without_rendering()
            # 图例不比坐标区高、也没伸出画布：一列够就一列，不够才加列（画布跟着再宽一点）
            fits = (
                leg.get_window_extent().height <= target.bbox.height + 1
                and leg.get_window_extent().x1 <= fig.bbox.x1 + 1
            )
            if fits and cap is not None:  # 有宽度上限：坐标区让出之后还得够宽、够高
                fits = plot_share(fig, target) >= least
            if fits:
                break
        if leg.get_window_extent().width <= 0.6 * width * fig.dpi or size - 0.5 < lowest - 1e-9:
            break
        size -= 0.5
    if cap is None or fits:
        return target
    # 加宽到上限、坐标区让出之后仍放不下：退回图例在上方，再按原有顺序退字号
    fig.set_size_inches(width, height)
    target.get_legend().remove()
    target._tavotto_legend = "above"
    ax.legend(handles, labels, fontsize=size0, frameon=frame)
    ax._tavotto_legend = "above"
    size = size0
    build_legend(ax, outside=True, fontsize=size)
    while plot_share(fig, ax) < least and size - 0.5 >= lowest - 1e-9:
        size -= 0.5
        build_legend(ax, outside=True, fontsize=size)
    return ax


def place_legends(fig, floor=None, max_width=None):
    """每个坐标区的图例：**图内放得下就放图内**（现在的位置不压数据就不动；压了就把图内几个位置挨个试，第一个不压的就用），
    **都放不下才挪到图外**——坐标区正上方排成一行（一行排不下就换行，宽度不超过坐标区），之后的 `tight_layout()` 会给它让出地方。
    挪到图外后绘图区被挤得不到画布高度的四成时再换摆法（`relieve_legend`）。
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
            box = leg.get_window_extent()
            # 脚本先摆到上方的（几列并排的比较图）：不压数据，但比坐标区还宽，同样要换摆法
            if box.y0 >= ax.bbox.y1 - 1 and box.width > ax.bbox.width + 1:
                outside.append(ax)
            continue
        for loc in inside:
            leg = build_legend(ax, loc=loc)
            fig.draw_without_rendering()
            if not legend_hits_data(ax, leg):
                break
        else:
            build_legend(ax, outside=True)
            outside.append(ax)
    return [relieve_legend(fig, ax, floor, 0.40, max_width) for ax in outside]


def ticks_touch(labels, gap=1 / 3, room=0.0):
    """相邻两个刻度文字是不是碰到了。横着摆的：两个框之间不足 `gap` 个行高（按单行算，2 行的文字不因为行数多而加大留白）就算碰。
    斜放 / 竖放的：外接框天然会相交，量的是相邻两行字之间垂直于字的距离（刻度步长 × sin 转角）够不够文字的高度——一行 = 字号
    （沿用排序图的判据），斜排多行时另计实际行高和行距；`room` 是再要求的净空（0.5 = 半个字高）。"""
    for a, b in zip(labels, labels[1:]):
        turn = abs(math.sin(math.radians(a.get_rotation())))
        box, nxt = a.get_window_extent(), b.get_window_extent()
        lines = a.get_text().count("\n") + 1
        if turn < 1e-6:
            if box.x1 + gap * box.height / lines > nxt.x0:
                return True
            continue
        if turn == 1.0 and box.overlaps(nxt):
            return True  # 竖排时外框就是实际行高，混排文字的行高可能大于字号
        step = abs(
            b.get_transform().transform(b.get_position())[0]
            - a.get_transform().transform(a.get_position())[0]
        )
        em = a.get_fontsize() * a.figure.dpi / 72
        height = em * lines
        if lines > 1 and turn < 1.0:
            # 45° 时外接框的宽和高都混入了字串长度。只转副本，量出垂直于文字方向的实际厚度。
            from copy import copy

            flat = copy(a)
            flat.set_rotation(0)
            height = max(height, flat.get_window_extent().height)
        if step * turn < height + em * room:
            return True
    return False


def fit_category_ticks(fig, floor=None):
    """横轴类别名（固定位置、写死文字的刻度）：先画、量相邻名字，**相碰才动**，不碰的图一个字不改。所有带类别刻度的子图一起判、一起动
    （分面时各格同一个转角、同一个字号、同样并不并 n）。相碰时依次：① 转——不多于 12 个斜放 45°（右对齐、绕锚点），更多的竖放并把字号收到
    「一个类别的宽度放得下一行字」；② 斜放的长名字先只并入末行样本量，仍相碰再并成一行。并行后相邻名字的净空不足半个字高再退至多 1 pt；
    ③ 还相碰就一次 0.5 pt 往下退字号，不低于 `floor`（没给 = 5 pt；给了期刊的字号下限就不低于它）；④ 斜放退到下限仍相碰才改竖放。
    转过之后：斜放的名字顶端离轴线至少 2.5 pt（调 `pad`，按量到的包围盒定）并向右挪 0.25 个字号让末端对准刻度线；坐标区高度不足图高 45%
    或旋转后文字出界时再退字号（不低于下限）。单图并入样本量后仍太矮，缩字时复查分行能否放下。到了下限仍放不下，按量到的底部留白加高，保持图宽和标签全文。返回动没动过。"""
    lowest = 5.0 if floor is None else max(5.0, floor)
    axes = []
    for ax in fig.axes:
        if ax.name == "polar":  # 名字绕着圆排，没有「相邻的一行」可言
            continue
        # 固定位置 + 写死的文字（`set_xticks` + `set_xticklabels`；matplotlib 3.11 起后者是 FuncFormatter，更早是 FixedFormatter）：类别名。
        # 数值轴（自动定位器、或 set_xticks 之后还是默认的数字格式）不是
        if type(ax.xaxis.get_major_locator()).__name__ == "FixedLocator" and type(
            ax.xaxis.get_major_formatter()
        ).__name__ in ("FixedFormatter", "FuncFormatter"):
            if sum(1 for t in ax.get_xticklabels() if t.get_text()) >= 2:
                axes.append(ax)

    def shown():
        return [[t for t in ax.get_xticklabels() if t.get_text()] for ax in axes]

    def touching(room=0.0):
        fig.draw_without_rendering()
        return any(ticks_touch(labels, room=room) for labels in shown())

    def turn(deg):
        for ax in axes:
            for t in ax.get_xticklabels():
                t.set_rotation(deg)
                t.set_ha("right")
                t.set_va("center" if deg == 90 else "top")
                t.set_rotation_mode("anchor")
        fig.tight_layout()  # 转过之后让出高度；坐标区也随之变宽——相碰要按这时的步长量，不按转之前的

    def size(value=None):
        if value is not None:
            for ax in axes:
                ax.tick_params(axis="x", labelsize=value)
            fig.tight_layout()
        return shown()[0][0].get_fontsize()

    def settle():
        # 斜放的名字别贴住轴线：顶端（外接框）离轴线 ≥ 2.5 pt，按量到的包围盒调 pad；再整体向右挪 0.25 个字号，让末端对准刻度线
        from matplotlib.transforms import ScaledTranslation

        for _ in range(4):
            fig.draw_without_rendering()
            gap = min(
                (ax.bbox.y0 - max(t.get_window_extent().y1 for t in labels)) * 72 / fig.dpi
                for ax, labels in zip(axes, shown())
            )
            if gap >= 2.5:
                break
            for ax in axes:
                ax.tick_params(axis="x", pad=ax.xaxis.majorTicks[0].get_pad() + 2.55 - gap)
            fig.tight_layout()
        if shown()[0][0].get_rotation() != 90:
            for ax in axes:
                for t in ax.get_xticklabels():
                    if getattr(t, "_tavotto_shifted", None) is not t.get_transform():
                        shift = ScaledTranslation(
                            0.25 * t.get_fontsize() / 72, 0, fig.dpi_scale_trans
                        )
                        t.set_transform(t.get_transform() + shift)
                        t._tavotto_shifted = t.get_transform()

    if not axes or not touching():
        return False
    many = max(len(labels) for labels in shown()) > 12
    turn(90 if many else 45)
    if many:
        room = min(ax.get_window_extent().width / len(labels) for ax, labels in zip(axes, shown()))
        size(min(size(), max(lowest, 0.8 * room * 72 / fig.dpi)))
    separate_counts = None
    if touching() and any("\n" in t.get_text() for labels in shown() for t in labels):
        deg = shown()[0][0].get_rotation()

        def join_lines(count_only):
            for ax in axes:
                labels = [t.get_text() for t in ax.get_xticklabels()]
                ax.set_xticklabels(
                    [
                        s.replace("\n(n = ", " (n = ") if count_only else s.replace("\n", " ")
                        for s in labels
                    ]
                )
            turn(deg)

        # 把已折行的长名称全铺平会把更多空间挤到轴下方，进而触发大幅缩字。
        wrapped = not many and any(
            t.get_text().count("\n") > 1 and "\n(n = " in t.get_text()
            for labels in shown()
            for t in labels
        )
        if not many and len(fig.axes) == 1:
            # 记住原本独占一行的样本量。并入组名后有时会把绘图区挤得很矮。
            names = [t.get_text() for t in axes[0].get_xticklabels()]
            if all(name.count("\n") == 1 and "\n(n = " in name for name in names):
                separate_counts = names
        if wrapped:
            join_lines(True)
        if not wrapped or touching():
            join_lines(False)
        start = size()
        while touching(0.5) and size() - 0.5 >= max(lowest, start - 1) - 1e-9:
            size(size() - 0.5)
    while touching() and size() - 0.5 >= lowest - 1e-9:
        size(size() - 0.5)
    if not many and touching():
        turn(90)

    def measure():
        # tight_layout 放不下时保留了旋转前的坐标区，须直接量类别名和横轴标题的边界。
        settle()
        boxes = [
            t.get_window_extent()
            for ax, labels in zip(axes, shown())
            for t in [*labels, ax.xaxis.label]
            if t.get_text()
        ]
        bottom = min(b.y0 for b in boxes)
        sideways = any(b.x0 < 0 or b.x1 > fig.bbox.width for b in boxes)
        return bottom, sideways

    bottom, sideways = measure()
    while size() - 0.5 >= lowest - 1e-9 and (
        bottom < 0 or sideways or min(ax.bbox.height for ax in axes) < 0.45 * fig.bbox.height
    ):
        size(size() - 0.5)
        if separate_counts and axes[0].bbox.height < 0.45 * fig.bbox.height:
            # 同行还要继续缩字时，再量一次这个字号下的两行。文字和数据都不变。
            joined = [t.get_text() for t in axes[0].get_xticklabels()]
            axes[0].set_xticklabels(separate_counts)
            turn(45)
            if touching() or axes[0].bbox.height < 0.45 * fig.bbox.height:
                axes[0].set_xticklabels(joined)
                turn(45)
            else:
                separate_counts = None
        bottom, sideways = measure()
    if len(fig.axes) == 1:
        # 单图到了字号下限，按实测底边留位，不改栏宽或截去文字。
        if sideways or (bottom < 0 and touching()):
            turn(90)
            bottom, _ = measure()
        for _ in range(3):
            occupied = fig.bbox.height - axes[0].bbox.height
            if bottom >= 0 and occupied <= 0.55 * fig.bbox.height:
                break
            padding = max(0, size() * fig.dpi / 72 - bottom)
            # 重排后字框可能略变，给 45% 的绘图区另留 1% 余量。
            height = min(_LABEL_HEIGHT_INCHES, (occupied + padding) / (0.54 * fig.dpi))
            if height <= fig.get_figheight():
                break
            fig.set_size_inches(fig.get_figwidth(), height)
            fig.tight_layout()
            bottom, _ = measure()
    return True


def fit_ylabels(fig, floor=None):
    """纵轴标题放不下才动，放得下的一个字不改。「放不下」= 竖排的标题比坐标区高 5% 以上（共用 y 的几个子图取最矮的那个），或伸出了画布。
    依次：几列罗列的标题在逗号处折成 2–3 行（不拆列名）；单个长列名在下划线、再在空格处折成 2–4 行（不拆「(单位)」）；折行取各行字数最均衡的断法，
    行距 1.18；折了还放不下就一次 0.5 pt 往下退字号，不低于 max(期刊字号下限, 6 pt)；退到下限仍比坐标区长就保持下限（允许略超坐标区），
    但伸出画布的继续退（不低于 3 pt），绝不截断。折行都从原文重来，所以可以再调用一次（刻度转向改变坐标区高度之后）。返回动没动过。"""
    lowest = 6.0 if floor is None else max(6.0, floor)
    moved = False

    for ax in fig.axes:
        label = ax.yaxis.label
        again = hasattr(label, "_tavotto_text")  # 第二次调用才需要先还原成原文
        text = getattr(label, "_tavotto_text", None) or label.get_text()
        if not text:
            continue
        label._tavotto_text = text
        base = getattr(label, "_tavotto_size", None) or label.get_fontsize()
        label._tavotto_size = base
        # `Text.get_linespacing` 是 matplotlib 3.11 才有的；更早的版本只有私有属性（默认 1.2）
        spacing = getattr(label, "_tavotto_spacing", None) or (
            label.get_linespacing()
            if hasattr(label, "get_linespacing")
            else getattr(label, "_linespacing", 1.2)
        )
        label._tavotto_spacing = spacing

        def fits(strict):
            fig.draw_without_rendering()
            box = label.get_window_extent()
            inside = box.y0 >= fig.bbox.y0 - 1 and box.y1 <= fig.bbox.y1 + 1
            high = min(
                a.get_window_extent().height for a in ax.get_shared_y_axes().get_siblings(ax)
            )
            return inside and (not strict or box.height <= 1.05 * high)

        if again:
            label.set_text(text)
            label.set_fontsize(base)
            label.set_linespacing(spacing)
        if fits(True):
            continue
        moved = True
        best = (None, text)
        # 几列罗列的标题只在逗号处折（折下划线会把列名拆碎）；单个长列名才在下划线、空格处折
        by_column = len(re.split(r"(?<=, )", text)) > 1
        for pattern in (r"(?<=, )",) if by_column else (r"(?<=_)", r"(?<=\s)(?!\()"):
            # 片段保留自己的分隔符（空格、「, 」）：同一行里的词之间不能粘在一起；只在折出来的每一行行尾去空白
            pieces = [p for p in re.split(pattern, text) if p.strip()]
            for lines in range(2, min(3 if by_column else 4, len(pieces)) + 1):
                cuts = min(
                    itertools.combinations(range(1, len(pieces)), lines - 1),
                    key=lambda c: sum(
                        len("".join(pieces[i:j]).rstrip()) ** 2
                        for i, j in zip((0, *c), (*c, len(pieces)))
                    ),
                )
                wrapped = "\n".join(
                    "".join(pieces[i:j]).rstrip() for i, j in zip((0, *cuts), (*cuts, len(pieces)))
                )
                label.set_text(wrapped)
                label.set_linespacing(1.18)
                if fits(True):
                    break
                height = label.get_window_extent().height
                if best[0] is None or height < best[0]:
                    best = (height, wrapped)
            else:
                continue
            break
        else:
            label.set_text(best[1])
            label.set_linespacing(1.18 if "\n" in best[1] else spacing)
            while not fits(True) and label.get_fontsize() - 0.5 >= lowest - 1e-9:
                label.set_fontsize(label.get_fontsize() - 0.5)
            while not fits(False) and label.get_fontsize() - 0.5 >= 3.0:
                label.set_fontsize(label.get_fontsize() - 0.5)
    return moved


def fit_xlabels(fig, floor=None):
    """横轴标题越过画布左右边界时才折行。纵轴标题较宽时中心偏右，即使总宽小于图宽也可能被裁掉。
    优先保留单词和单位。按实际字框判定，不假设英文字母和汉字等宽。
    """
    changed = False
    for ax in fig.axes:
        label = ax.xaxis.label
        text = label.get_text()
        if not text or not label.get_visible() or label.get_rotation() % 180:
            continue

        box = label.get_window_extent()
        if box.x0 >= fig.bbox.x0 + 1 and box.x1 <= fig.bbox.x1 - 1:
            continue

        def fits():
            # 折行会改变坐标区高度，纵轴标题可能随之再折一行并将中心推向右侧。
            # 用当前坐标区的宽度限制新行，同时给重排和不同导出分辨率留一个字的余量。
            box = label.get_window_extent()
            pad = label.get_fontsize() * fig.dpi / 72
            return (
                box.width <= ax.bbox.width
                and box.x0 >= fig.bbox.x0 + pad
                and box.x1 <= fig.bbox.x1 - pad
            )

        changed = True
        # 同一行内的空格和下划线不丢。原有的换行照旧，数学片段和括号里的单位不拆。
        parts = text.split("\n")
        choices = []
        for part in parts:
            protected = set()
            for match in re.finditer(r"\$[^$]*\$|[(（][^()（）]*[)）]", part):
                protected.update(range(match.start() + 1, match.end()))
            valid = [i for i in range(1, len(part)) if i not in protected]
            natural = [i for i in valid if part[i - 1] in " _" and part[i] not in " (（"]
            choices.append((natural, valid))

        best = (label.get_window_extent().width, text)
        for mode in (0, 1):
            for lines in range(2, 5):
                rows = []
                for part, cuts in zip(parts, choices):
                    places = cuts[mode]
                    # 取距等分点最近的词界，限制在四行内，避免枚举长列名的所有断法。
                    selected = {
                        min(places, key=lambda pos: abs(pos * lines - k * len(part)))
                        for k in range(1, lines)
                        if places
                    }
                    edges = [0, *sorted(selected), len(part)]
                    rows.extend(part[i:j].rstrip() for i, j in zip(edges, edges[1:]))
                proposed = "\n".join(rows)
                label.set_text(proposed)
                width = label.get_window_extent().width
                if width < best[0]:
                    best = (width, proposed)
                if fits():
                    break
            if fits():
                break
        if not fits():
            label.set_text(best[1])
            while not fits() and label.get_fontsize() - 0.5 >= (floor or 6.0):
                label.set_fontsize(label.get_fontsize() - 0.5)
    return changed


def fit_vertical_labels(fig, max_width=None):
    """竖排到字号下限仍有相邻标签重叠时，量实际字框再加宽。受期刊图宽限制，未指定时至多两倍。"""
    width, height = fig.get_size_inches()
    cap = max_width if max_width is not None else 2 * width
    if cap <= width:
        return
    fig.draw_without_rendering()
    factor = 1.0
    for ax in fig.axes:
        if any(type(art).__name__ == "QuadMesh" for art in ax.collections):
            continue  # 热图按格子间距隔列显示标签
        labels = [t for t in ax.get_xticklabels() if t.get_text()]
        if len(labels) < 2 or not all(t.get_rotation() == 90 for t in labels):
            continue
        boxes = [t.get_window_extent() for t in labels]
        for a, b in zip(boxes, boxes[1:]):
            if a.overlaps(b):
                distance = abs(a.x0 + a.x1 - b.x0 - b.x1) / 2
                if distance:
                    factor = max(factor, (a.width + b.width) * 0.55 / distance)
    if factor > 1:
        fig.set_size_inches(min(cap, factor * width), height)
        fig.tight_layout()


def fit_fonts(fig, floor=None, step=0.5, max_width=None):
    """排完版后的收尾：先摆图例（`place_legends`：图内放得下就图内，放不下挪到图外），再在给了 `floor`（期刊的字号下限）时，
    让**同一类文字一起**往下退字号，直到互不干涉或退到下限为止。三类各自一个字号：刻度数字、轴标题（含子图标题）、图例。
    图例摆定之后、退字号之前，先处理两件靠版面就能解决的事（都是「放不下 / 相碰才动」，不放不碰就一个字不改）：纵轴标题伸出图外 → 折行（`fit_ylabels`）；
    类别名相碰 → 转向 / 并 n / 缩字（`fit_category_ticks`，不低于 `floor`）。再由下面的循环按类退字号（斜放 / 竖放的刻度按行距判相碰，不按外接框）。
    判「干涉」：相邻刻度数字的框相交；轴标题 / 图例伸出了图的边界；图外的图例比坐标区还宽，或高过坐标区的四分之一。退的是整类（所有子图一起），
    所以同一类对象的字号始终一致；一类退到下限还干涉就不再动它。每退一步重新 `tight_layout()`。"""
    outside = place_legends(fig, floor, max_width)
    if outside:
        fig.tight_layout()
    # 放不下的纵轴标题、相碰的类别名：先于「退字号」处理（它们靠折行 / 转向解决，字号是最后一步），也在图例摆定之后量（图例挪到图外会改坐标区宽度）
    moved = fit_ylabels(fig, floor)
    if moved:
        fig.tight_layout()
    if fit_category_ticks(fig, floor):
        fig.tight_layout()
        if fit_ylabels(fig, floor):  # 刻度转了、坐标区矮了：标题按新的高度再量一次
            fig.tight_layout()
        fit_vertical_labels(fig, max_width)
    if fit_xlabels(fig, floor):
        fig.tight_layout()
        if fit_ylabels(fig, floor):
            fig.tight_layout()
    if floor is None:
        seat_above_titles(fig)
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
                shown = [t for t in axis.get_ticklabels() if t.get_visible() and t.get_text()]
                if any(
                    t.get_rotation() % 180 for t in shown
                ):  # 斜放 / 竖放的外接框天然相交，另按行距量
                    if ticks_touch(shown, 0.0):
                        bad.add("tick")
                    continue
                boxes = [t.get_window_extent() for t in shown]
                if any(a.overlaps(b) for a, b in zip(boxes, boxes[1:])):
                    bad.add("tick")
            for t in (ax.xaxis.label, ax.yaxis.label, ax.title):
                if t.get_text() and beyond(t.get_window_extent(), whole):
                    bad.add("label")
            leg = ax.get_legend()
            if leg is not None:
                b = leg.get_window_extent()
                above = ax in outside and getattr(ax, "_tavotto_legend", None) in (None, "above")
                tall = above and b.height > 0.25 * ax.bbox.height  # 图外的图例把坐标区挤扁了
                if beyond(b, whole) or tall or (above and b.width > ax.bbox.width + 1):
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
    # 图例在上方、比坐标区宽：坐标区先前被它挤窄过，`tight_layout` 每排一次只还回一截（一次还多少，matplotlib 各版本不同）。
    # 排到不再变宽为止，结果不取决于前面碰巧排了几次
    for _ in range(40):
        fig.draw_without_rendering()
        narrow = [
            ax
            for ax in outside
            if ax.get_legend() is not None
            and getattr(ax, "_tavotto_legend", None) in (None, "above")
            and ax.get_legend().get_window_extent().width > ax.bbox.width + 1
        ]
        if not narrow:
            break
        before = [ax.bbox.width for ax in narrow]
        fig.tight_layout()
        if all(ax.bbox.width <= was + 1 for ax, was in zip(narrow, before)):
            break
    seat_above_titles(fig)


def rank_more_cells(header, rows, x, ys, cats):
    """排序点图的第 2、3 个数值列（同一行多个颜色的点）：每列一份 `[(类别序号, [值])]`——类别序号按第一个数值列定下的 `cats`（值降序）；这一列在某个名字上没有数就没有这个点。
    名字不在 `cats` 里（第一个数值列在那一行没有数）的行不画：排序按第一列，没有排序依据的名字没有位置。"""
    out = []
    for y in ys:
        cells = comparison_data(header, rows, x, y, None, None, "as_given")["cells"]
        out.append([(ci, cells[("", c, "")]) for ci, c in enumerate(cats) if ("", c, "") in cells])
    return out


def fit_rank_rows(fig, max_height, wide_width=None):
    """横向排序点图（名字在左、一行一个点）的收尾：行距按**量到的名字高度**定——相邻两个名字之间留 1/3 个行高（与 `ticks_touch` 同一口径，所以名字不会碰），
    图高随行数加减，不超过 `max_height`（英寸）（到了上限还放不下，名字的字号才按比例退，不低于 5 pt）；名字很长（最长的占去图宽的 45% 以上）时先把图加宽到 `wide_width`（英寸，没给 = 不加宽）。
    名字不省略、不截断：加宽后最长的名字仍占去图宽一半以上就把名字折成几行（按字符数折）；坐标区让出的位置由 `tight_layout` 按量到的名字宽度留。每改一次尺寸重新量一次（`tight_layout` 的留白是按点数定的，一两轮就稳）。返回动没动过。"""
    ax = fig.axes[0]
    rows = len(ax.get_yticks())
    if rows < 2:
        return False

    def measure():
        import warnings

        with (
            warnings.catch_warnings()
        ):  # 加宽之前版面放不下的那一轮：这里只是在量，不是出图，不留告警
            warnings.simplefilter("ignore", UserWarning)
            fig.tight_layout()
        fig.draw_without_rendering()
        boxes = [t.get_window_extent() for t in ax.get_yticklabels() if t.get_text()]
        return max(b.height for b in boxes), max(b.width for b in boxes)

    width, height = fig.get_size_inches()
    line, wide = measure()
    moved = False
    if wide_width is not None and wide_width > width and wide > 0.45 * width * fig.dpi:
        width = wide_width
        fig.set_size_inches(width, height)
        moved = True
        line, wide = measure()
    if wide > 0.55 * width * fig.dpi:
        # 加宽到上限仍放不下（最长的名字占去图宽一半以上）：名字折成两三行（按字符数折，不省略一个字），行距随之按折后的行高定
        import textwrap

        texts = [t.get_text() for t in ax.get_yticklabels()]
        limit = max(len(s) for s in texts)
        for _ in range(4):
            limit = max(8, int(limit * 0.5 * width * fig.dpi / wide))
            ax.set_yticklabels(
                [
                    "\n".join(
                        textwrap.wrap(s, limit, break_long_words=True, break_on_hyphens=False)
                    )
                    or s
                    for s in texts
                ]
            )
            moved = True
            line, wide = measure()
            if wide <= 0.55 * width * fig.dpi:
                break
    for _ in range(8):
        need = rows * (4 / 3) * line * 1.02  # 坐标区要这么高（像素）
        target = height + (need - ax.bbox.height) / fig.dpi
        size = ax.get_yticklabels()[0].get_fontsize()
        if target > max_height + 1e-3 and size > 5.0:
            # 到了图高上限还放不下（名字折成了好几行）：名字的字号按放得下的比例退，不低于 5 pt；行不碰比字号大小重要
            moved = True
            if height < max_height - 1e-3:  # 先把图拉到上限，量了再退
                height = max_height
                fig.set_size_inches(width, height)
            else:
                ax.tick_params(axis="y", labelsize=max(5.0, size * ax.bbox.height / need))
            line, wide = measure()
            continue
        target = max(1.0, min(target, max_height))
        if abs(target - height) < 1e-3:
            break
        height = target
        fig.set_size_inches(width, height)
        moved = True
        line, wide = measure()
    return moved


RUNTIME_FUNCTIONS = (
    SemicolonCell,
    NumberCell,
    UnscaledCell,
    ColumnTagger,
    apply_tags,
    NumCat,
    parse_cell,
    parse_date,
    parse_when,
    _percent_tagged_columns,
    percent_mixed_columns,
    percent_named,
    percent_scale_mismatch,
    settle_percent_scale,
    date_number,
    ws_cells,
    iter_records,
    delimited_records,
    resolve_header,
    xvg_label,
    xvg_text,
    JsonlError,
    jsonl_text,
    fill_header,
    header_cells,
    layered_table,
    col_letter,
    _numbered_axes,
    _channel_names,
    check_analytes,
    wrap_name,
    start_at_zero,
    zero_floor,
    _fit_panel_grid,
    fit_panel_grid,
    keep_panels_tall,
    checked_described,
    outside_region,
    summary_label,
    _register_column,
    _survey_columns,
    fill_groups,
    bin_error_columns,
    bin_error_geometry,
    bin_error_names,
    qualified_sources,
    qualified_records,
    qualified_error_geometry,
    signed_error_sources,
    invalid_log_axis,
    channel_table,
    clock_columns,
    clock_table,
    col_letter,
    drop_stat_rows,
    SurveyPart,
    frequency_table,
    normalized_readings,
    recorded_runs,
    checked_stats,
    repeated_rows,
    replicate_panels,
    repeated_panels,
    treatment_rows,
    validation_runs,
    treatment_headings,
    treatment_means,
    reported_means,
    measured_sections,
    bin_counts,
    interval_profiles,
    timed_samples,
    captioned_groups,
    sample_columns,
    sample_totals,
    kinetic_sections,
    sample_profiles,
    depth_profile,
    sparse_series,
    cited_pairs,
    station_profiles,
    panel_reading,
    picked_cells,
    clip_merges,
    _region_column,
    nested_replicates,
    followup_intervals,
    same_spans,
    paired_curves,
    referenced_percentages,
    paired_clock_table,
    parallel_sections,
    text_grid,
    region_cells,
    interleaved_series,
    interval_cell_patterns,
    split_interval_cells,
    NamelessTailData,
    nameless_tail,
    cut_tail,
    _trim_tail,
    _tagged,
    _tagged_table,
    iter_table,
    tag_columns,
    table_from_text,
    read_delimited,
    grid_table,
    read_xlsx,
    read_spatial_xlsx,
    read_sections_xlsx,
    read_grid,
    apply_cells,
    apply_numcat,
    apply_stack,
    km_curves,
    apply_group_keep,
    group_key,
    merge_tables,
    distinct,
    make_label,
    mean_of,
    sd_of,
    quantile,
    t_crit95,
    summarize,
    jitter,
    cell_pos,
    box_stats,
    kde_curve,
    linear_fit,
    comparison_data,
    comparison_cells,
    comparison_unit_cells,
    comparison_points,
    comparison_hlines,
    comparison_bars,
    comparison_errors,
    comparison_error_points,
    comparison_boxes,
    comparison_violins,
    cell_counts,
    category_labels,
    trend_data,
    trend_units,
    trend_pool,
    trend_unit_pool,
    trend_error_points,
    finite_pairs,
    dots_apart,
    line_xy,
    isolated_idx,
    trend_centers,
    band_xy,
    error_xy,
    fit_segment,
    hline_segment,
    scott_bandwidth,
    relationship_data,
    relationship_pairs,
    identity_limits,
    composition_data,
    share_data,
    composition_bars,
    paired_data,
    paired_points,
    paired_segments,
    paired_cells,
    field_data,
    matrix_data,
    interval_data,
    *special_mod.SPECIAL_FUNCTIONS,
    constant_value,
    field_key,
    field_edges,
    field_grid,
    field_limits,
    field_spacing,
    field_figsize,
    fit_field_markers,
    all_values,
    pooled_values,
    hist_edges,
    hist_counts,
    hist_heights,
    density_curve,
    ecdf_xy,
    bin_update,
    bin_merge,
    bin_rows,
    reduce_trend,
    reduce_relationship,
    tick_rows,
    reduce_file,
    read_reduced,
    pick_fonts,
    legend_hits_data,
    build_legend,
    seat_above_titles,
    plot_share,
    relieve_legend,
    place_legends,
    ticks_touch,
    fit_category_ticks,
    fit_ylabels,
    fit_xlabels,
    fit_vertical_labels,
    fit_fonts,
    signif_marks,
    fit_rank_rows,
    rank_more_cells,
)
#: 只有 XLSX 数据源的脚本才内嵌 `read_xlsx` 与 xlsxread；CSV / TSV 的脚本里没有它们

# =========================================================================== 样式（出处：出版规范 profile）
#: Okabe & Ito（2008）的色盲安全分类色（公开发表的调色板，无许可证限制）；去掉对比弱的黄色。仓库里没有批准的分类色表
#: （profile 推荐的 Crameri batlowS 不随 matplotlib 提供，装了才有）——要换由用户拍板。
#: 第 8 种是中性灰（2026-11-28 维护者同意加）：颜色分组与点名的多条线上限都是 8，只有 7 种颜色时第 8 个会与第 1 个同色。
#: 加在**末尾**：前 7 个的顺序不变，已有的图重新生成颜色不变
PALETTE = (
    "#0072B2",
    "#D55E00",
    "#009E73",
    "#E69F00",
    "#56B4E9",
    "#CC79A7",
    "#000000",
    "#7F7F7F",
)
LINESTYLES = (
    "-",
    "--",
    ":",
    (0, (6, 2)),  # 长划
    (0, (4, 1.5, 1, 1.5, 1, 1.5)),  # 划－点－点
    (0, (1, 1.25, 1, 3.25)),  # 双点
    (0, (4, 1.5, 2, 1.5)),  # 长短交替
    (0, (2, 3.5)),  # 疏短划
)
# 分组用颜色、测量列用线型；前 3 个线型保持不变，也不占用拟合线的点划线。
assert len(set(LINESTYLES)) == len(LINESTYLES) >= recipe_mod.MULTI_Y_MAX
#: 拟合线的专用线型，不与趋势数据线共用。
FIT_LINESTYLE = "-."
#: y = x 参考线的颜色：中灰，退在数据点后面
IDENTITY_COLOR = "#7F7F7F"
assert FIT_LINESTYLE not in LINESTYLES
SUMMARY_TEXT = {
    "mean_sd": "mean ± SD",
    "mean_sem": "mean ± SEM",
    "mean_ci95": "mean with 95% CI",
    "median_iqr": "median with IQR",
}


def _num(v) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def style_from_profile(
    profile: dict | None = None,
    font_range: tuple[float | None, float | None] | None = None,
    journal: bool = False,
) -> dict:
    """出版规范 profile → 模板要的数字。取不到的项才用具名默认（`_STYLE_DEFAULTS`）。

    `font_range`（期刊自己规定的字号 `(下限, 上限)`，没规定的一端是 None）：有它时字号的首要条件是落在这个范围里，并且取范围内最大的
    （只规定了下限就取默认字号与下限中较大的）；刻度、轴标题、图例三类都从这个字号起，画完后由脚本里的 `fit_fonts` 在互相干涉时
    整类往下退（`fit_floor_pt`，不低于下限）。没有它 = 从前的读法（默认字号夹进规范范围、图例用小一号），脚本逐字不变。"""
    from . import profiles

    explicit = (
        journal  # 请求带了出版规范（`propose(spec=)`；不是内置默认）：只有它才给 `max_width_mm`
    )
    if profile is None:
        profile = profiles.load()
    d = dict(_STYLE_DEFAULTS)

    def pick(key, value):
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            d[key] = float(value)

    w = profile.get("widths_mm") or {}
    pick("width_single_mm", w.get("single"))
    pick("width_double_mm", w.get("double"))
    if not (_num(w.get("single")) and _num(w.get("double"))):
        # 期刊只写了栏位（`page_columns`）或只规定了一档：栏宽按规范的唯一读法 `profiles.derive_page_columns` 取——最窄的一档当单栏、
        # 最宽的一档当双栏；只有一档就两处都用它。一档都没规定才落到具名默认（期刊没写就是没写，ADR 0155 §2）
        from . import profiles

        cols = sorted(
            float(c["width_mm"])
            for c in profiles.derive_page_columns(profile)
            if _num(c.get("width_mm")) and c["width_mm"] > 0
        )
        if cols:
            if not _num(w.get("single")):
                d["width_single_mm"] = cols[0]
            if not _num(w.get("double")):
                d["width_double_mm"] = cols[-1]
    if explicit:
        # 期刊自己写了的图宽（`widths_mm` 或栏位）里最大的一档 = 图例换到右侧加宽画布时的上限；规范一个宽度都没写（中性底）= 不设上限
        written = [float(v) for v in (w.get("single"), w.get("double")) if _num(v) and v > 0]
        written += [
            float(c["width_mm"])
            for c in profiles.derive_page_columns(profile)
            if _num(c.get("width_mm")) and c["width_mm"] > 0
        ]
        if written:
            d["max_width_mm"] = max(written)
    pick("font_pt", profile.get("default_font_size_pt"))
    # 规范不一定规定「默认字号」（期刊只给上下限）：正文字号夹进规范允许的范围；下限 0 = 没规定（期刊中性底），不当成数字用
    lo, hi = profile.get("min_effective_font_size_pt"), profile.get("max_font_size_pt")
    if _num(lo) and lo > 0:
        d["min_font_pt"] = float(lo)
        d["font_pt"] = max(d["font_pt"], float(lo))
    if _num(hi) and hi > 0:
        d["font_pt"] = min(d["font_pt"], float(hi))
    d["min_font_pt"] = min(d["min_font_pt"], d["font_pt"])
    if font_range is not None and (font_range[0] is not None or font_range[1] is not None):
        lo_j, hi_j = font_range
        d["font_pt"] = float(hi_j) if hi_j is not None else max(d["font_pt"], float(lo_j))
        d["min_font_pt"] = d["font_pt"]  # 图例与正文同一起点；挤的时候各类自己退
        # 没规定下限：最多退到从前的小字字号，不无限缩小
        d["fit_floor_pt"] = (
            float(lo_j) if lo_j is not None else min(d["font_pt"], _STYLE_DEFAULTS["min_font_pt"])
        )
        d["font_range"] = [lo_j, hi_j]
    lws = [v for v in (profile.get("line_widths_pt") or []) if isinstance(v, (int, float))]
    if lws:
        d["line_widths_pt"] = [float(v) for v in sorted(lws)]
    axis = profile.get("axis_policy") or {}
    frame = axis.get("frame_linewidth_pt")
    if isinstance(frame, list) and frame and isinstance(frame[0], (int, float)):
        d["frame_lw_pt"] = float(frame[0])
    if axis.get("tick_direction") in ("in", "out", "inout"):
        d["tick_direction"] = axis["tick_direction"]
    # `enclosed_spines` 是判据（预检 `spines-not-enclosed`）：True = 要求四周边框，False = 不要求（期刊底 / 自由排版）。
    # 「不要求」不是「要去掉」——只有 True 才覆盖；False 时沿用具名默认（四周边框），选了期刊不会把上、右边框拿掉。
    if axis.get("enclosed_spines") is True:
        d["enclosed_spines"] = True
    legend = profile.get("legend_policy") or {}
    if isinstance(legend.get("frame"), bool):
        d["legend_frame"] = legend["frame"]
    ratios = {
        r.get("id"): r for r in profile.get("allowed_aspect_ratios") or [] if isinstance(r, dict)
    }
    for key, rid in (("ratio_single", "4:3"), ("ratio_multi", "16:9")):
        r = ratios.get(rid) or next(iter(ratios.values()), None)
        if (
            r
            and isinstance(r.get("w"), (int, float))
            and isinstance(r.get("h"), (int, float))
            and r["w"] > 0
        ):
            d[key] = float(r["h"]) / float(r["w"])
    fam = profile.get("font_family") or {}
    latin = [n for n in (fam.get("latin_accepted") or []) if isinstance(n, str)]
    if latin:
        d["latin_fonts"] = latin
    cjk = (profile.get("cjk_fallback") or {}).get("accepted")
    if isinstance(cjk, list) and cjk:
        d["cjk_fonts"] = [n for n in cjk if isinstance(n, str)]
    weights = profile.get("text_weight_policy") or {}
    if weights.get("axis_label") in ("normal", "bold"):
        d["axis_label_weight"] = weights["axis_label"]
    return d


#: profile 里取不到时的具名默认（与 `lab-publication-v1` 同值，仅作后备）
_STYLE_DEFAULTS = {
    "width_single_mm": 80.0,
    "width_double_mm": 150.0,
    "font_pt": 9.0,
    "min_font_pt": 8.0,
    "line_widths_pt": [0.5, 0.75, 1.0, 1.5],
    "frame_lw_pt": 0.75,
    "tick_direction": "in",
    "enclosed_spines": True,
    "legend_frame": False,
    "ratio_single": 0.75,
    "ratio_multi": 9 / 16,
    "latin_fonts": ["Times New Roman", "Liberation Serif", "Tinos", "STIXGeneral"],
    "cjk_fonts": ["Noto Sans CJK SC", "Microsoft YaHei", "PingFang SC", "SimHei"],
    "axis_label_weight": "bold",
}

_MM = 25.4
#: 横向排序点图的图高上限（毫米）：`journals.json` 里写了图高上限的期刊最小约 210 mm（`info.max_height_mm` 是展示项、不进 `style`），缺省 20 行 / 最多 30 行在缺省字号下远低于它；
#: 取这个最小值当一律的上限，字号很大时宁可行挤也不超出任何一家期刊的图高
RANK_MAX_HEIGHT_MM = 210.0
_LABEL_HEIGHT_INCHES = RANK_MAX_HEIGHT_MM / _MM


# =========================================================================== 渲染
def _check(entry: adf.TableEntry, recipe: recipe_mod.FigureRecipe) -> None:
    if recipe.family not in RENDERERS:
        raise TemplateError("template_family_unsupported", recipe.family)
    if recipe.table != entry.path or recipe.sheet != entry.sheet:
        raise TemplateError("template_recipe_mismatch", "table")
    if entry.summary.large is not None and (
        recipe.family not in ("trend", "relationship") or recipe.unit is not None or recipe.cells
    ):
        raise TemplateError(
            "template_option_unsupported", "large"
        )  # 大表只有趋势的缩减实现（见 `recipe_mod.LARGE_MARKS`）
    cols = entry.summary.per_column
    if not recipe_mod.valid_panel_scales(recipe):
        raise TemplateError("template_option_unsupported", "panel_scales")
    if recipe.stack:  # 把列当分组：被转的列在原表里，作图用的列在转换后的长表里（`stack_view`）
        if (
            (
                recipe.family not in ("comparison", "distribution")
                and recipe.stack_x is None
                and not recipe.stack_xs
            )
            or recipe.cells
            or recipe.numcat
            or recipe.unit is not None
            or entry.summary.large is not None
            or _merge_of(entry) is not None
            or any(c not in cols for c in (*recipe.stack, *recipe.stack_xs))
        ):
            raise TemplateError("template_option_unsupported", "stack")
        cols = recipe_mod.stack_view(
            entry.summary,
            recipe.stack,
            recipe.stack_x,
            recipe.stack_labels,
            recipe.stack_xs,
            recipe.stack_err,
            recipe.stack_factors,
        ).per_column
    if recipe.orient == "h" and not recipe_mod._horizontal_ok(recipe):
        raise TemplateError("template_option_unsupported", "orient")
    if recipe.family == "paired" and (
        recipe.unit is None
        or recipe.x is None
        or len(recipe.y) != 1
        or any(v is not None for v in (recipe.group, recipe.facet, recipe.err, recipe.keep_column))
        or recipe.stack
        or recipe.numcat
        or recipe.cells
        or recipe.scale != "linear"
        or entry.summary.large is not None
        or _merge_of(entry) is not None
    ):  # 配对只有长表（对象、条件、值）一种实现
        raise TemplateError("template_option_unsupported", "paired")
    if recipe.panels and (
        recipe_mod._panel_problems(recipe)
        or recipe.cells
        or entry.summary.large is not None
        or _merge_of(entry) is not None
    ):  # 上下分格只有小表、不分组的趋势图实现
        raise TemplateError("template_option_unsupported", "panels")
    if recipe.keep_levels and (
        recipe.stack
        or recipe.numcat
        or entry.summary.large is not None
        or _merge_of(entry) is not None
        or recipe.keep_column not in cols
        or recipe.keep_column not in (recipe.group, recipe.x)
    ):
        raise TemplateError("template_option_unsupported", "keep")
    named = [
        recipe.x,
        *recipe.y,
        recipe.color,
        recipe.group,
        recipe.facet,
        recipe.unit,
        *recipe.err_cols,
    ]
    if any(c is not None and c not in cols for c in named):
        raise TemplateError("template_recipe_mismatch", "column")
    if recipe.err is not None and (
        recipe.family not in ("comparison", "trend")
        or len(recipe.err_cols) != len(recipe.y)
        or (len(recipe.y) > 1 and recipe.family != "trend")
        or recipe.unit is not None
        or (recipe.stack and not recipe.stack_err)
        or entry.summary.large is not None
    ):
        raise TemplateError(
            "template_option_unsupported", "err"
        )  # 现成误差列只有比较 / 趋势、单个 y、小表的实现
    allowed = MARKS_RENDERED[recipe.family]
    for layer in recipe.layers:
        if layer.mark not in allowed:
            raise TemplateError("template_mark_unsupported", layer.mark)
    if recipe_mod.is_field_recipe(
        recipe
    ):  # 平面分布图：一层、有颜色列、不分组 / 分面、线性直角坐标（`validate_recipe` 同一口径）
        if (
            len(recipe.layers) != 1
            or recipe.color is None
            or recipe.family != "relationship"
            or recipe.group
            or recipe.facet
            or recipe.unit
            or recipe.err is not None
            or recipe.scale != "linear"
            or recipe.stack
            or recipe.numcat
            or recipe.keep_levels
        ):
            raise TemplateError("template_option_unsupported", "field_map")
    elif recipe.color is not None:
        raise TemplateError("template_option_unsupported", "color")
    if recipe.coord != "cartesian":
        raise TemplateError("template_option_unsupported", "coord")
    share = recipe.whole is not None or recipe.one_whole
    if (
        share
        and (
            recipe.family != "composition"
            or recipe.layers[0].mark != "stacked_bar"
            or len(recipe.y) != 1
            or recipe.x is None
            or (recipe.whole is not None and recipe.one_whole)
        )
    ):  # 占比图只有「类别列 + 一个计数 / 部分列（+ 整体列）」叠成 100% 柱这一种写法（`validate_recipe` 同一口径）
        raise TemplateError("template_option_unsupported", "composition")
    if recipe.family == "composition" and (
        len(recipe.layers) != 1
        or len(recipe.y) < (1 if share else 2)
        or recipe.scale != "linear"
        or recipe.group
        or recipe.facet
        or recipe.unit
        or recipe.stack
        or recipe.err is not None
        or recipe.numcat
        or recipe.keep_levels
        or recipe.orient == "h"
    ):  # 构成图只有宽表这一种写法：一层、一个类别列 + 几个部分列（`validate_recipe` 同一口径）
        raise TemplateError("template_option_unsupported", "composition")
    if recipe.family == "matrix" and (
        len(recipe.layers) != 1
        or recipe.layers[0].mark != "heatmap"
        or recipe.x is None
        or len(recipe.y) < 2
        or recipe.scale != "linear"
        or recipe.group
        or recipe.facet
        or recipe.unit
        or recipe.stack
        or recipe.err is not None
        or recipe.numcat
        or recipe.keep_levels
        or recipe.cells
        or recipe.orient == "h"
        or _merge_of(entry) is not None
    ):  # 热图只有「名字列 + 几个数值列、原值上色」这一种写法（`heatmap_columns` 同一口径）
        raise TemplateError("template_option_unsupported", "matrix")
    if recipe.family == "interval" and (
        recipe.x is None
        or len(recipe.y) != 3
        or recipe.scale != "linear"
        or any(layer.summary != "none" for layer in recipe.layers)
        or any(v is not None for v in (recipe.group, recipe.facet, recipe.unit, recipe.err))
        or recipe.stack
        or recipe.numcat
        or recipe.keep_levels
        or recipe.cells
        or recipe.orient == "h"
        or entry.summary.large is not None
        or _merge_of(entry) is not None
    ):  # 森林图只有「名字列 + 估计值、下限、上限」这一种写法（`interval_columns` 同一口径）
        raise TemplateError("template_option_unsupported", "interval")
    if recipe.ref_lines and (
        recipe.family != "relationship"
        or recipe_mod.is_field_recipe(recipe)
        or recipe.scale != "linear"
        or recipe.group
        or recipe.facet
        or recipe.cells
        or any(c not in cols for c in recipe.ref_lines)
        or entry.summary.large is not None
        or _merge_of(entry) is not None
    ):  # 水平参考线只有小表、不分组的散点图实现（`agreement_columns` 同一口径）
        raise TemplateError("template_option_unsupported", "ref_lines")
    if recipe.paired != (
        recipe.family == "paired"
    ):  # 配对标记只属于配对族（`validate_recipe` 同一口径）
        raise TemplateError("template_option_unsupported", "paired")
    marks = {layer.mark for layer in recipe.layers}
    if recipe.family == "comparison" or (
        recipe.family == "distribution" and not marks & VALUE_ON_X
    ):
        if recipe.scale not in ("linear", "log_y"):
            raise TemplateError("template_option_unsupported", "scale")
    if recipe.family == "distribution":
        if marks & VALUE_ON_X and marks - VALUE_ON_X:
            raise TemplateError(
                "template_option_unsupported", "orientation"
            )  # 值在横轴的图元不与值在纵轴的叠
        if "ecdf" in marks and marks & {"hist", "density"}:
            raise TemplateError("template_option_unsupported", "ecdf_with_hist")  # 纵轴含义不同
        if marks & VALUE_ON_X and (recipe.scale != "linear" or recipe.x is not None):
            raise TemplateError("template_option_unsupported", "scale_or_x")
    if (
        recipe.family == "trend"
        and recipe.scale in ("log_x", "log_xy")
        and cols[recipe.x].kind == "date"  # 成对坐标的横轴在转换后的长表里
    ):
        raise TemplateError("template_option_unsupported", "scale")


def _layer_tags(recipe: recipe_mod.FigureRecipe) -> list[str]:
    """每层进 label 的图元名：同一图元只出现一次就是图元名本身；以不同 role 出现多次（`validate_recipe` 允许）就写成
    `图元@role`——（图元, role）在配方里唯一，所以每个可核层的 label 在整张图里唯一。图例显示的文字另行构造，不受影响。"""
    count: dict[str, int] = {}
    for layer in recipe.layers:
        count[layer.mark] = count.get(layer.mark, 0) + 1
    return [
        f"{layer.mark}@{layer.role}" if count[layer.mark] > 1 else layer.mark
        for layer in recipe.layers
    ]


#: 逐位置汇总（每个 x 位置一个汇总值）的图元；其余带汇总的（`hline_summary`）汇总整条序列
_PER_POINT_MARKS = ("line", "step", "band", "errorbar")


def _summary_layers(recipe: recipe_mod.FigureRecipe) -> list[str]:
    return [layer.summary for layer in recipe.layers if layer.summary != "none"]


def _footer(recipe, style) -> list[str]:
    """图的收尾排版。**图里不写任何自动加的脚注**（2026-11-17 用户决定：没画的行、汇总 / 拟合的定义、n 都不进图；这些在界面右栏与响应字段里给）。
    `tight_layout()` 之后交给公共模块的 `fit_fonts` 收尾，不为脚注留白。"""
    # 图例：图内放得下就图内，文字或色块压到数据才挪到图外（2026-11-23 用户决定）；按期刊字号范围出图时（`fit_floor_pt`）
    # 另从范围内最大的字号起，挤了才整类往下退
    floor = style.get("fit_floor_pt")
    if floor is None and recipe.convention == "analytes":
        # 多行面板各自的高度本来就小于整张图的一半。按版式字号下限排字，避免一直缩到 5 pt。
        # 名称靠换行和减列放下，字号不低于 7 pt
        floor = min(style["font_pt"], max(7.0, style["min_font_pt"]))
    call = f"fit_fonts(fig, {floor!r})" if floor is not None else "fit_fonts(fig)"
    cap = style.get("max_width_mm")
    if (
        cap is not None
    ):  # 带期刊规范且规范写了图宽：图例换到右侧加宽画布不超过它（不带 = 脚本文本逐字不变）
        call = f"fit_fonts(fig, {floor!r}, max_width={cap / _MM!r})"
    return ["    fig.tight_layout()", f"    {call}"]


#: 脚本头的来源注释：生产（`_source_comment`、`_header`）与解析（`parse_source_comment`）共用这两个常量
SOURCE_COMMENT_PREFIX = "# tavotto-source: "
SOURCE_GENERATOR = "data_to_figure/v2"
#: 合画（几份数据拼成一张图）的脚本用另一个 `generator`：`parse_source_comment` 只认 `SOURCE_GENERATOR`，所以合画脚本不会被当成「来自某一份数据」
SOURCE_GENERATOR_MERGE = "data_to_figure/v2-merge"
#: 解析来源注释只看脚本开头这么多行 / 字符，注释本身最长这么多字符（脚本是不可信输入）
SOURCE_SCAN_LINES = 64
SOURCE_SCAN_CHARS = 16 * 1024
SOURCE_COMMENT_MAX = 4096
_SHA256_HEX = re.compile(r"[0-9a-f]{64}")


def _source_comment(entry: adf.TableEntry, recipe: recipe_mod.FigureRecipe, data_rel: str) -> str:
    body = {
        k: v for k, v in recipe.to_dict().items() if k != "why"
    }  # why 只显示给用户，不进脚本（ADR 0178）
    if recipe.orient == "h":
        # 横向排序点图的名字最多 30 个、每个可到 `MAX_RANK_NAME` 个字符，ASCII 转义后会撑破来源注释的 4096 上限；名字清单在脚本顶部的 `KEEP` 字面量里，注释只留个数
        body.pop("keep_levels", None)
        body["keep_count"] = len(recipe.keep_levels)
    # 标注可以有很多处、名字可以很长，会撑破注释上限；它们在脚本顶部的 `MARKS` 字面量里
    body.pop("signif", None)
    body.pop("signif_as", None)
    merge = _merge_of(entry)
    if merge is not None:
        body["tables"] = [s.data_rel for s in merge.sources]
    return json.dumps(
        {
            "data": data_rel,
            "sha256": entry.summary.sha256,
            "recipe": body,
            "generator": SOURCE_GENERATOR if merge is None else SOURCE_GENERATOR_MERGE,
        },
        ensure_ascii=True,
        sort_keys=True,
    )


def parse_source_comment(head: str) -> dict | None:
    """从一个脚本的开头文字里读出来源注释：`{"data": <脚本里写的数据路径，相对脚本所在目录>, "sheet": <工作表名 | None>}`；**格式不对一律回 None**。

    注释内容是不可信输入（任何脚本都能写一行一样的），所以严格：只看开头 `SOURCE_SCAN_LINES` 行；必须是 tokenize 认得的**真注释**
    （不是字符串 / docstring 里的一行字）、从第 0 列起、以 `SOURCE_COMMENT_PREFIX` 开头；整行纯 ASCII 且不超过 `SOURCE_COMMENT_MAX`；
    只认**第一条**（它不合格就是没有，不往后找）；JSON 对象的键恰好是 `data` / `sha256` / `recipe` / `generator`，`generator` 等于
    `SOURCE_GENERATOR`，`sha256` 是 64 位小写十六进制，`recipe` 是对象且其 `sheet` 缺省 / null / 1–255 字符不含控制字符的字符串，
    `data` 是 1–1024 字符、不含 NUL 与反斜杠的字符串。只返回路径与工作表名：配方、哈希都不外传。**不碰文件系统**。"""
    lines = head.splitlines(keepends=True)[:SOURCE_SCAN_LINES]
    comment = None
    try:
        for tok in tokenize.generate_tokens(io.StringIO("".join(lines)).readline):
            if (
                tok.type == tokenize.COMMENT
                and tok.start[1] == 0
                and tok.string.startswith(SOURCE_COMMENT_PREFIX.rstrip())
            ):
                comment = tok.string
                break
    except (tokenize.TokenError, SyntaxError):
        pass  # 开头之后读不下去了：之前已经找到的照用，没找到就是没有
    if (
        comment is None
        or not comment.startswith(SOURCE_COMMENT_PREFIX)
        or len(comment) > SOURCE_COMMENT_MAX
        or not comment.isascii()
    ):
        return None
    try:
        meta = json.loads(comment[len(SOURCE_COMMENT_PREFIX) :])
    except (ValueError, RecursionError):
        return None
    if not isinstance(meta, dict) or set(meta) != {"data", "sha256", "recipe", "generator"}:
        return None
    data, sha, rec = meta["data"], meta["sha256"], meta["recipe"]
    if (
        meta["generator"] != SOURCE_GENERATOR
        or not isinstance(sha, str)
        or not _SHA256_HEX.fullmatch(sha)
        or not isinstance(rec, dict)
        or not isinstance(data, str)
        or not 0 < len(data) <= 1024
        or "\x00" in data
        or "\\" in data
    ):
        return None
    sheet = rec.get("sheet")
    if sheet is not None and (
        not isinstance(sheet, str)
        or not 0 < len(sheet) <= 255
        or any(ord(c) < 32 or ord(c) == 127 for c in sheet)
    ):
        return None
    return {"data": data, "sheet": sheet}


#: 公共模块的源码取自这几个模块的 `.py` 原文（`RUNTIME_FUNCTIONS` 的定义处 + `xlsxread`，`inspect.getsource`）。
#: **冻结产物里它们必须连 `.py` 一起收**：PyInstaller 默认只把字节码编进 PYZ，`getsource` 就报
#: `OSError: could not get source code`，数据出图一出备选就失败（1.0 beta，macOS 安装包实测；源码树与 CI 都测不出）。
#: `packaging/tavotto.spec` 按这一份名单给它们 `module_collection_mode="pyz+py"`（照字面读，不 import 本模块）；
#: 名单与 `RUNTIME_FUNCTIONS` 的实际来源一致由 `tests/test_frozen_runtime_source.py` 看护。
RUNTIME_SOURCE_MODULES = (
    "tavotto.engine.ai_data_figure",
    "tavotto.engine.ai_data_template",
    "tavotto.engine.ai_data_special",
    "tavotto.engine.xlsxread",
)

XLSX_BEGIN = "# ---- begin xlsxread（Tavotto 的 XLSX 读取，原文内嵌）"
XLSX_END = "# ---- end xlsxread"


def _xlsx_source() -> str:
    """`xlsxread` 的源码原文，去掉模块 docstring 与 `from __future__` 行（脚本自己在顶部写 `__future__`）。"""
    src = inspect.getsource(xlsxread)
    tree = ast.parse(src)
    lines = src.splitlines()
    drop = set()
    first = tree.body[0]
    if isinstance(first, ast.Expr) and isinstance(getattr(first, "value", None), ast.Constant):
        drop |= set(range(first.lineno, first.end_lineno + 1))
    for node in tree.body:
        if isinstance(node, ast.ImportFrom) and node.module == "__future__":
            drop |= set(range(node.lineno, node.end_lineno + 1))
    return "\n".join(ln for i, ln in enumerate(lines, start=1) if i not in drop).strip("\n") + "\n"


RUNTIME_PREFIX = "tavotto_plot_"
RUNTIME_ALIAS = "tp"
_RUNTIME_DOC = (
    '"""Tavotto 生成的绘图公共模块：读表（CSV / TSV / XLSX）、单元格解析、汇总、布局、抖动、箱线 / 核密度 / 拟合的数值函数。\n\n'
    "由 Tavotto 生成，被**同目录里 Tavotto 生成的绘图脚本**共用；请不要修改它——文件名里的 8 位十六进制是本文件全部字节的\n"
    "sha256 前缀，内容变了名字就对不上。Tavotto 只新建、不覆盖：以后版本换了实现会生成另一个名字的文件，现有脚本继续用\n"
    "它们当时 import 的这一份。模块里不含任何数据。\n"
    '"""\n'
)


def _runtime_source() -> str:
    """公共模块的全文：说明 + 全部运行时函数的源码（`inspect.getsource`，与父进程算期望值调用的是同一批）+ `xlsxread` 的源码原文。
    对所有图逐字节相同，不含任何数据。"""
    parts = [
        _RUNTIME_DOC.rstrip("\n"),
        "from __future__ import annotations",
        "",
        "import bisect",
        "import csv",
        "import hashlib",
        "import io",
        "import itertools",
        "import json",
        "import math",
        "import re",
        "",
        f"_LABEL_HEIGHT_INCHES = {_LABEL_HEIGHT_INCHES!r}",
        f"MAX_COLUMNS = {adf.MAX_COLUMNS!r}",
        f"ANSWER_PAIRS = {adf.ANSWER_PAIRS!r}",
        _ISO_DATE_PREAMBLE.rstrip("\n"),
        "",
        "",
    ]
    for f in RUNTIME_FUNCTIONS:
        parts.append(inspect.getsource(f).rstrip("\n"))
        parts.append("")
        parts.append("")
    parts += [XLSX_BEGIN, _xlsx_source().rstrip("\n"), XLSX_END, ""]
    return "\n".join(parts)


@functools.lru_cache(maxsize=1)
def runtime_module() -> tuple[str, bytes]:
    """`(文件名, 字节)`：与生成的脚本放在同一目录的公共模块。文件名按内容寻址 `tavotto_plot_<sha256 前 8 位>.py`
    （合法的模块名）。**落盘规则**（下一个 PR 实现，本模块不写任何文件）：脚本与公共模块都只新建；公共模块已存在且字节相同
    → 复用；存在但字节不同 → 按损坏报错，**不覆盖**；内容变了名字就变，老脚本继续 import 它当时的那一版。"""
    data = _runtime_source().encode("utf-8")
    return f"{RUNTIME_PREFIX}{hashlib.sha256(data).hexdigest()[:8]}.py", data


def _read_lines(recipe, reader: str, *, sections=None) -> list[str]:
    """`main()` 里读表那几行。配方带了「夹着文字格的数值列」的处理规则时，读完紧接着套规则（内存里的副本；文件不改）；图里不写说明（2026-11-17）。"""
    out = [f"    header, rows = {reader}"]
    # 先核对原始读数。若重跑时 NA 变成了 <0.2 或带单位的文本，不能沿用 skip 略过。
    out += _sample_check(recipe)
    if recipe.cells:
        out.append("    rows, _cell_notes, _cell_stats = apply_cells(header, rows, CELLS)")
    if recipe.numcat:
        out.append("    rows = apply_numcat(header, rows, NUMCATS)")
    if recipe.keep_levels:  # 只画分组列的几个水平（ADR 0178 修订 2026-12-03）：别的水平的行不画，没画的行数在响应里如实报（`group_not_selected`）
        out.append("    rows = apply_group_keep(header, rows, KEEP_COLUMN, KEEP)")
    if recipe.stack:  # 把列当分组：宽表转长表（只剩 值 / 类别 两列），之后与别的长表一样画
        more = (
            ", STACK_XS, STACK_LABELS, STACK_X_NAME"
            if recipe.stack_xs
            else (", STACK_X, STACK_LABELS" if recipe.stack_labels else "")
        )
        if sections in adf.GROUP_SECTIONS:
            more += ", keep_gaps=False"
        if recipe.stack_err:
            more += ", errs=STACK_ERRS"
        if recipe.stack_factors:
            more += ", factors=STACK_FACTORS, x_name=X"
        if recipe.indexed_pairs and (recipe.panel_scales or recipe.scale != "linear"):
            out += [
                "    if invalid_log_axis(header, rows, STACK_XS, STACK, STACK_SCALES):",
                '        raise ValueError("nonpositive value on logarithmic axis")',
            ]
        out.append(f"    header, rows = apply_stack(header, rows, STACK, *STACK_NAMES{more})")
    return out


def _merge_of(entry):
    """合画的条目（`ai_data_merge.MergedEntry`）带 `merge`；单份条目没有这个属性。"""
    return getattr(entry, "merge", None)


def _entry_is_xlsx(entry) -> bool:
    """这份数据是工作簿吗：后缀在 `XLSX_SUFFIXES` 里，或父进程读它时认出它是工作簿（`DataSummary.kind == "xlsx"`，后缀不是 `.xlsx` 而内容是
    工作簿的文件）。**脚本里不嗅探**：读法由父进程读表时定下，这里只照抄；父进程读到的和脚本读到的因此是同一种读法。"""
    return entry.path.lower().endswith(adf.XLSX_SUFFIXES) or entry.summary.kind == "xlsx"


def _is_xlsx(entry) -> bool:
    return _merge_of(entry) is None and _entry_is_xlsx(entry)


def _data_lines(entry, data_rel) -> list[str]:
    merge = _merge_of(entry)
    if merge is None:
        return [f"DATA = Path(__file__).resolve().parent / {data_rel!r}"]
    return [
        "DATAS = [",
        *[f"    Path(__file__).resolve().parent / {s.data_rel!r}," for s in merge.sources],
        "]",
        f"SHEETS = {[s.entry.sheet for s in merge.sources]!r}",
        f"LABELS = {[s.label for s in merge.sources]!r}",
        f"FILE_COLUMN = {merge.column!r}",
    ]


def _header(entry, recipe, data_rel, title, is_xlsx):
    name = runtime_module()[0][: -len(".py")]
    cells = [f"CELLS = {[c.args() for c in recipe.cells]!r}"] if recipe.cells else []
    if recipe.convention == "analytes":
        axes = adf.analyte_columns(entry.summary)
        if not axes:
            raise ValueError("Expected a sample and analyte table.")
        cells.append(
            "# 样本编号、比较条件、被测物、读数、可选的位置。重跑时按表头查列，按现有组名作图。"
        )
        cells.append(f"SAMPLE_COLUMNS = {axes!r}")
    if recipe.numcat:  # 整数编码的类别列（读表后规范成整数写法，类别按数值升序）
        cells.append(f"NUMCATS = {list(recipe.numcat)!r}")
    if recipe.keep_levels:  # 只画这几个水平（要改画哪几个，改这里的 KEEP；写的是分组列里的原文）
        cells.append(f"KEEP_COLUMN = {recipe.keep_column!r}")
        cells.append(f"KEEP = {list(recipe.keep_levels)!r}")
    if (
        recipe.stack
    ):  # 把这几列当分组：被转成长表的列（顺序 = 类别顺序）与转换后「值 / 类别」两列的名字
        cells.append(f"STACK = {list(recipe.stack)!r}")
        cells.append(f"STACK_NAMES = {list(recipe_mod.stack_names(recipe.stack))!r}")
        if (
            recipe.stack_xs
        ):  # 每两列是一组 x / y：每个纵轴列配的横轴列（顺序与 STACK 一一对应）与转换后横轴列的名字
            cells.append(f"STACK_XS = {list(recipe.stack_xs)!r}")
            cells.append(f"STACK_LABELS = {list(recipe.stack_labels)!r}")
            cells.append(f"STACK_X_NAME = {recipe.x!r}")
            if recipe.indexed_pairs and (recipe.panel_scales or recipe.scale != "linear"):
                scales = recipe.panel_scales or (recipe.scale,) * len(recipe.stack)
                cells.append(f"STACK_SCALES = {list(scales)!r}")
        elif recipe.stack_labels:  # 几列是重复测量：每列属于哪个条件，以及一起带过去的横轴列
            cells.append(f"STACK_X = {recipe.stack_x!r}")
            cells.append(f"STACK_LABELS = {list(recipe.stack_labels)!r}")
            if recipe.stack_err:  # 每个系列自己的误差列（与 STACK 一一对应）
                cells.append(f"STACK_ERRS = {list(recipe.stack_err)!r}")
            if recipe.stack_factors:  # 列名「条件 | 组别」拆出来的条件（与 STACK 一一对应）
                cells.append(f"STACK_FACTORS = {list(recipe.stack_factors)!r}")
    return [
        f'"""由 Tavotto 根据数据生成的图（data_to_figure v2：{title}）。之后就是一份普通的绘图脚本，可以随意修改。\n\n'
        f'读表、汇总、布局的函数在同目录的 {name}.py 里（Tavotto 生成，别改它；它不含数据）。"""',
        f"{SOURCE_COMMENT_PREFIX}{_source_comment(entry, recipe, data_rel)}",
        "from __future__ import annotations",
        "",
        "from pathlib import Path",
        "",
        "import matplotlib.pyplot as plt",
        "from matplotlib.patches import Patch",
        "",
        f"import {name} as {RUNTIME_ALIAS}",
        "",
        *_data_lines(entry, data_rel),
        *cells,
    ]


_RUNTIME_CALL = re.compile(r"\b(" + "|".join(f.__name__ for f in RUNTIME_FUNCTIONS) + r")\(")


#: 名字 × 数值的热图：为放下行名最多长到多高；再放不下就隔几行写一个
MATRIX_MAX_HEIGHT_MM = 200.0


#: 格子不多于这么多时，热图把数值写进格子里（写不下就一个都不写）
MATRIX_MARK_CELLS = 100


def _matrix_row_names(recipe, small: float) -> list[str]:
    """行多时行名会叠在一起：先把图加高，到上限还放不下就隔几行写一个（格子一个不少）。行不多时什么都不做。"""
    if recipe.matrix_kind:
        return []
    return [
        "    fig.draw_without_rendering()",
        "    room = ax.get_window_extent().height / len(d['names'])",
        "    need = 1.05 * max(t.get_window_extent().height for t in ax.get_yticklabels())",
        "    if need > room:  # 行名会叠在一起：先加高图，到上限还放不下就隔几行写一个",
        "        w, h = fig.get_size_inches()",
        f"        grow = min({MATRIX_MAX_HEIGHT_MM / _MM!r}, h + (need - room) * len(d['names']) / fig.dpi)",
        "        fig.set_size_inches(w, max(h, grow))",
        "        fig.tight_layout()",
        "        fig.draw_without_rendering()",
        "        room = ax.get_window_extent().height / len(d['names'])",
        "        step = max(1, int(-(-need // room)))",
        "        ax.set_yticks([i + 0.5 for i in range(0, len(d['names']), step)])",
        "        ax.set_yticklabels(d['names'][::step])",
        "    room = ax.get_window_extent().width / len(d['cols'])",
        "    tick = ax.get_xticklabels()[0]",
        "    if tick.get_rotation() == 90 and max(t.get_window_extent().width for t in ax.get_xticklabels()) > room:",
        "        # 列名竖过来仍会叠在一起：隔几列写一个（格子一个不少）",
        f"        step = int(-(-1.4 * {small!r} * fig.dpi / 72 // room))",
        "        ax.set_xticks([i + 0.5 for i in range(0, len(d['cols']), step)])",
        f"        ax.set_xticklabels(d['cols'][::step], rotation=90, ha='center', va='top', rotation_mode='default', fontsize={small!r})",
        "        fig.tight_layout()",
    ]


def _via_runtime(lines: list[str]) -> list[str]:
    """脚本 `main()` 里对运行时函数的调用都经公共模块别名 `tp.` 走。只处理生成的代码行（数据里的文字只在顶部常量里，
    且是 `repr()` 字面量，不经过这里）。"""
    return [_RUNTIME_CALL.sub(lambda m: f"{RUNTIME_ALIAS}.{m.group(1)}(", ln) for ln in lines]


def _rc_lines(style: dict, many_panels: bool) -> list[str]:
    lw = style["line_widths_pt"]
    return [
        f"    fonts = pick_fonts({list(style['latin_fonts'])!r}, {list(style['cjk_fonts'])!r})",
        "    plt.rcParams.update(",
        "        {",
        '            "font.family": fonts or ["serif"],',
        '            "mathtext.fontset": "stix",',
        f'            "font.size": {style["font_pt"]!r},',
        f'            "axes.labelsize": {style["font_pt"]!r},',
        f'            "axes.labelweight": {style["axis_label_weight"]!r},',
        f'            "axes.titlesize": {style["font_pt"]!r},',
        f'            "xtick.labelsize": {style["font_pt"]!r},',
        f'            "ytick.labelsize": {style["font_pt"]!r},',
        f'            "legend.fontsize": {style["min_font_pt"]!r},',
        f'            "axes.linewidth": {style["frame_lw_pt"]!r},',
        f'            "xtick.direction": {style["tick_direction"]!r},',
        f'            "ytick.direction": {style["tick_direction"]!r},',
        f'            "axes.spines.top": {bool(style["enclosed_spines"])!r},',
        f'            "axes.spines.right": {bool(style["enclosed_spines"])!r},',
        f'            "legend.frameon": {bool(style["legend_frame"])!r},',
        f'            "lines.linewidth": {lw[min(2, len(lw) - 1)]!r},',
        '            "svg.fonttype": "none",',
        '            "pdf.fonttype": 42,',
        "        }",
        "    )",
    ]


def _figsize(style: dict, panels_expr: str) -> str:
    ws, wd = style["width_single_mm"] / _MM, style["width_double_mm"] / _MM
    return f"(({ws!r}, {ws * style['ratio_single']!r}) if {panels_expr} == 1 else ({wd!r}, {wd * style['ratio_multi']!r}))"


def analyte_layout(style: dict) -> tuple[float, float, float]:
    """分面比较图的 `(图宽 mm, 换行时字号最多退到多少 pt, 正文字号 pt)`。出图前的估计和脚本用同一份。
    下限是 7 pt；期刊自己规定了更高的下限就用它的。"""
    journal = style.get("max_width_mm") or style.get("font_range")
    # 按期刊字号范围出图时 `min_font_pt` 是起始字号，真正能退到的下限在 `fit_floor_pt`
    least = max(7.0, style.get("fit_floor_pt", style["min_font_pt"])) if journal else 7.0
    return style["width_double_mm"], min(style["font_pt"], least), style["font_pt"]


def _fit_panels(recipe, style, readings: str, footer: list[str]) -> list[str]:
    """分面比较图的收尾：纵轴下限、换行与列数，排版之后再核一次绘图区高度。其它图原样返回 `footer`。"""
    if recipe.convention != "analytes":
        return footer
    return [
        f"    zero_floor(fig.axes, [{readings} for p in panels])",
        f"    fit_panel_grid(fig, {analyte_layout(style)[1]!r})",
        *footer,
        "    keep_panels_tall(fig)",
    ]


def _sample_check(recipe) -> list[str]:
    if recipe.convention != "analytes":
        return []
    return [
        f"    missing = check_analytes(header, rows, SAMPLE_COLUMNS, {recipe_mod.MAX_GROUP_LEVELS}, {recipe_mod.MAX_FACETS}, {bool(recipe.cells)!r})",
        "    if missing:",
        "        noun = 'reading' if missing == 1 else 'readings'",
        "        print(f'Skipped {missing} missing analyte {noun}.')",
    ]


def _panel_axes(recipe, style, size: str, *, relationship=False) -> list[str]:
    """比较和散点图共用分面布局。被测物可能跨多个数量级，保留共用刻度的箱线图供核对。"""
    if recipe.convention != "analytes":
        uneven = [] if relationship else ["    uneven = len(cell_counts(d)) > 1"]
        shared = "sharex=True, " if relationship else ""
        return [
            f"    fig, axes = plt.subplots(1, len(panels), {shared}sharey=True, figsize={size}, squeeze=False)",
            *uneven,
            "    for pi, (p, ax) in enumerate(zip(panels, axes[0])):",
        ]
    share_y = any(layer.mark == "box" for layer in recipe.layers)
    width = style["width_double_mm"] / _MM
    # 类别轴同时要放组名和每格的 n。三组起用两列面板，避免挤成 5 pt 的斜排小字。
    narrow = "len(panels) == 4" if relationship else "len(panels) == 4 or len(cats) > 2"
    short, tall = width * style["ratio_multi"], min(1.3 * width, 200 / _MM)
    return [
        f"    ncols = 2 if {narrow} else min(3, len(panels))",
        "    nrows = (len(panels) + ncols - 1) // ncols",
        f"    height = {short!r} if nrows == 1 else {width!r} if nrows == 2 else {tall!r}",
        f"    size = ({width!r}, height)",
        f"    fig, axes = plt.subplots(nrows, ncols, sharex={relationship!r}, sharey={share_y!r}, figsize=size, squeeze=False)",
        "    for unused in list(axes.flat)[len(panels):]:",
        "        fig.delaxes(unused)",
        "    for pi, (p, ax) in enumerate(zip(panels, axes.flat)):",
        # 共享位置轴的面板下方可能是删掉的空格。各面板都给出位置刻度。
        *(["        ax.tick_params(axis='x', labelbottom=True)"] if relationship else []),
    ]


def _panel_ylabel(recipe) -> list[str]:
    if recipe.convention == "analytes":
        if not any(layer.mark == "box" for layer in recipe.layers):
            return ["        ax.set_ylabel(YLABEL)"]
        return ["        if pi % ncols == 0:", "            ax.set_ylabel(YLABEL)"]
    return ["        if pi == 0:", "            ax.set_ylabel(YLABEL)"]


# --------------------------------------------------------------------------- comparison
MARKS_COMPARISON = ("points", "jitter", "box", "violin", "bar", "errorbar", "hline_summary")
MARKS_TREND = ("line", "step", "band", "points", "errorbar", "fit_line", "hline_summary")
MARKS_RELATIONSHIP = ("points", "fit_line", "identity_line", "field_map")
MARKS_DISTRIBUTION = ("hist", "ecdf", "density", "box", "violin", "jitter", "points")
MARKS_COMPOSITION = ("stacked_bar", "bar")
MARKS_PAIRED = ("paired_lines", "points", "hline_summary")
MARKS_MATRIX = ("heatmap",)
MARKS_INTERVAL = ("errorbar", "points")
MARKS_SPECIAL = ("points", "line")
#: distribution 里「值在横轴」的图元（不带类别 x，按颜色分组）；其余图元值在纵轴、类别在横轴
VALUE_ON_X = frozenset({"hist", "ecdf", "density"})
MARKS_RENDERED = {
    "comparison": MARKS_COMPARISON,
    "trend": MARKS_TREND,
    "relationship": MARKS_RELATIONSHIP,
    "distribution": MARKS_DISTRIBUTION,
    "composition": MARKS_COMPOSITION,
    "paired": MARKS_PAIRED,
    "matrix": MARKS_MATRIX,
    "interval": MARKS_INTERVAL,
    "special": MARKS_SPECIAL,
}


#: 叠在彩色柱上的误差线、点的边
_INK = "#222222"


def _comparison_layer_lines(
    layer,
    tag: str,
    lw: list[float],
    horizontal: bool = False,
    by_x: bool = False,
    on_bar: bool = False,
    dense: bool = False,
    analytes: bool = False,
) -> list[str]:
    """`by_x`：没有分组、每个类别一种颜色；`on_bar`：点与误差线叠在照参考图配色的柱上，改用白心黑边 / 深灰，不与柱同色。artist 的个数与次序不变。"""
    m, s = layer.mark, layer.summary
    thin, mid, thick = lw[0], lw[min(1, len(lw) - 1)], lw[-1]
    lab = f"make_label({tag!r}, g, p)"
    per_cat = "[PALETTE[ci % len(PALETTE)] for ci, _ in cells]"
    dots = (
        "color=[PALETTE[ci % len(PALETTE)] for ci, vs in cells for _ in vs]"
        if by_x
        else "color=color"
    )
    if on_bar:
        dots = f"facecolors='white', edgecolors={_INK!r}, linewidths={thin!r}, zorder=3"
    elif analytes:
        # 同组的读数全是零时，均值线也正好在零。点在上面，加细白边，否则只看得见线。
        dots += f", edgecolors='white', linewidths={thin!r}, zorder=4"
    else:
        dots += ", linewidths=0"
    if (
        m == "points" and horizontal
    ):  # 横向排序点图：值在横轴、位置在纵轴（第 0 个类别在最上，见 `_render_comparison`）
        return [
            "pos, vals = comparison_points(cells, gi, ng, False)",
            "if vals:",
            f"    ax.scatter(vals, pos, s=9, color=color, linewidths=0, label={lab})",
        ]
    if m in ("points", "jitter"):
        size = "4, alpha=0.48" if dense else "9, alpha=0.85" if analytes else "9"
        return [
            f"xs, ys = comparison_points(cells, gi, ng, {m == 'jitter'})",
            "if ys:",
            f"    ax.scatter(xs, ys, s={size}, {dots}, label={lab})",
        ]
    if m == "hline_summary":
        return [
            f"xs, ys = comparison_hlines(cells, gi, ng, {s!r})",
            "if ys:",
            f"    ax.plot(xs, ys, color={repr(_INK) if by_x or dense else 'color'}, linewidth={thick!r}, label={lab})",
        ]
    if m == "bar":
        return [
            f"pos, heights = comparison_bars(cells, gi, ng, {s!r})",
            "if heights:",
            f"    ax.bar(pos, heights, width=(0.8 / ng) * 0.85, color={per_cat if by_x else 'color'}, alpha=0.85, label={lab})",
        ]
    if m == "errorbar":
        return [
            f"pos, centers, lower, upper = comparison_errors(cells, gi, ng, {s!r})",
            "if pos:",
            "    ax.errorbar(",
            f"        pos, centers, yerr=[lower, upper], fmt='none', ecolor={repr(_INK) if on_bar else 'color'}, elinewidth={mid!r}, capsize=2, capthick={mid!r}, label={lab}",
            "    )",
        ]
    if m == "box":
        lines = [
            "pos, stats = comparison_boxes(cells, gi, ng)",
            "if stats:",
            "    ax.bxp(",
            "        stats, positions=pos, widths=(0.8 / ng) * 0.6, manage_ticks=False,",
            f"        boxprops={{'color': color, 'linewidth': {mid!r}}}, medianprops={{'color': color, 'linewidth': {thick!r}}},",
            f"        whiskerprops={{'color': color, 'linewidth': {mid!r}}}, capprops={{'color': color, 'linewidth': {mid!r}}},",
            f"        flierprops={{'marker': 'o', 'markersize': 2.5, 'markerfacecolor': 'none', 'markeredgecolor': color, 'markeredgewidth': {thin!r}}},",
            "    )",
        ]
        if not by_x:
            return lines
        lines[2] = "    drawn = ax.bxp("
        return [
            *lines,
            "    for i, at in enumerate(pos):",
            "        c = PALETTE[round(at) % len(PALETTE)]",
            "        for part in ('boxes', 'medians', 'fliers'):",
            "            for art in drawn[part][i:i + 1]:",
            "                (art.set_markeredgecolor if part == 'fliers' else art.set_color)(c)",
            "        for part in ('whiskers', 'caps'):",
            "            for art in drawn[part][2 * i:2 * i + 2]:",
            "                art.set_color(c)",
        ]
    if m == "violin":
        return [
            "for ci, pos, grid, dens in comparison_violins(cells, gi, ng):",
            *(["    color = PALETTE[ci % len(PALETTE)]"] if by_x else []),
            "    half = (0.8 / ng) * 0.45",
            "    ax.fill_betweenx(",
            "        grid, [pos - half * v for v in dens], [pos + half * v for v in dens],",
            f"        facecolor=color, alpha=0.35, edgecolor=color, linewidth={mid!r}, label=make_label({tag!r}, g, p, d['cats'][ci]),",
            "    )",
        ]
    raise TemplateError("template_mark_unsupported", m)


def _nested_markers(widths, count):
    """同位置、同值的观测不用位移区分。空心圆和方框的内缘给前一层留出空隙。"""
    stroke = min(widths, key=lambda w: abs(w - 0.75))
    step = 2 * stroke + 0.5
    return [("o", 3, 0), ("o", 3 + step, stroke), ("s", 3 + 2 * step, stroke)][:count]


def _render_comparison(entry, recipe, data_rel, stem, style) -> str:
    is_xlsx = _is_xlsx(entry)
    lw = style["line_widths_pt"]
    with_n = (
        any(layer.summary != "none" for layer in recipe.layers) or recipe.family == "distribution"
    )
    L = _header(
        entry, recipe, data_rel, "比较各组" if recipe.family == "comparison" else "看分布", is_xlsx
    )
    if is_xlsx:
        L.append(f"SHEET = {recipe.sheet!r}")
    # 把列当分组：类别轴是合成的占位列（`group`），不写轴标题；普通分组列 / numcat 不变
    xlabel = (
        ""
        if recipe.stack and recipe.x in (recipe_mod.STACK_CAT, recipe_mod.STACK_FACTOR)
        else adf.axis_label(recipe.x, entry.summary)
        if recipe.x
        else ""
    )
    if entry.summary.sections == "one_treatment" and recipe.x is None and not recipe.group:
        xlabel = entry.summary.section_details[1]
    if (
        entry.summary.blank_first_header
        and recipe_mod._is_ranked(recipe)
        and recipe.x == entry.summary.columns[0]
    ):
        xlabel = ""
    multi = len(recipe.y) > 1
    ylabel = (
        # 没有共同量名时轴标题留空：每个系列叫什么在图例里，不再把列名罗列在竖着的标题上（2026-12-08）
        _shared_label(recipe.y, entry.summary) if multi else _value_label(recipe, entry.summary)
    )
    dose_groups = (
        entry.summary.sections == "treatment_rows"
        and bool(entry.summary.region)
        and recipe.x == entry.summary.columns[0]
    )
    if dose_groups and any(
        layer.mark == "errorbar" and layer.summary == "mean_sd" for layer in recipe.layers
    ):
        ylabel += " (mean ± SD)"
    if (
        entry.summary.sections in ("treatments", "reported")
        and recipe.err
        and not multi
        and (recipe.err, recipe.y[0]) in entry.summary.stated_errors
    ):
        if recipe.err_kind in ("sem", "sd"):
            word = recipe.err_kind.upper()
            ylabel = (
                ylabel.replace("Mean", f"Mean ± {word}", 1)
                if re.fullmatch(r"Mean(?: \(.+\))?", ylabel)
                else f"{ylabel} (mean ± {word})"
            )
    ys_names = _legend_names(recipe.y, entry.summary, ylabel) if multi else []
    # 几个系列各带误差列、值轴标题又留空时：单位（单位行 / 列名后缀）写进图例名，不随合成的值列丢掉（M-17）
    group_names = {}
    if recipe.stack_err and not ylabel:
        labels = {c: adf.axis_label(c, entry.summary) for c in recipe.stack}
        group_names = {c: label for c, label in labels.items() if label != c}
    L += [
        f"X = {recipe.x!r}",
        f"Y = {recipe.y[0]!r}",
        # 排序点图画几个数值列（同一行多个颜色的点）：第一个 `Y` 定排序，`YS` 是全部、图例写列名，值轴标题取共同的量名 + 单位（趋势图多条纵轴同一件事）
        *([f"YS = {list(recipe.y)!r}"] if multi else []),
        *([f"YS_NAMES = {ys_names!r}"] if multi and ys_names != list(recipe.y) else []),
        f"GROUP = {recipe.group!r}",
        *([f"GROUP_NAMES = {group_names!r}"] if group_names else []),
        f"FACET = {recipe.facet!r}",
        *(
            [f"UNIT = {recipe.unit!r}  # 均值与误差按这一列的个体算，每个个体只算一次"]
            if recipe.unit
            else []
        ),
        f"ORDER = {recipe.order!r}",
        *([f"ERR = {recipe.err!r}"] if recipe.err is not None else []),
        f"XLABEL = {typeset_units(xlabel, entry.summary)!r}",
        f"YLABEL = {typeset_units(ylabel, entry.summary)!r}",
        f"PALETTE = {palette_of(recipe)!r}",
    ]
    if multi:
        L.append(f"RANK_MARKERS = {_nested_markers(lw, len(recipe.y))!r}")
    if recipe.signif:
        L.append("# 显著性标注（P 值由你填写，不是算出来的）：类别, 分组, 类别, 分组, 图上的文字")
        L.append(
            f"MARKS = {[(*m[:4], signif_mod.label(m[4], recipe.signif_as)) for m in recipe.signif]!r}"
        )
    if is_xlsx:
        reader = _xlsx_reader_expr(entry, "DATA", "SHEET")
    else:
        reader = _reader_expr(entry, False)
    L += ["", "", "def main():"]
    main_at = len(L)
    L += _read_lines(recipe, reader, sections=entry.summary.sections)
    L += [
        "    d = comparison_data(header, rows, X, Y, GROUP, FACET, ORDER"
        + (", ERR" if recipe.err is not None else "")
        + (", unit=UNIT" if recipe.unit else "")
        + (", every_row=True)" if recipe.convention == "analytes" else ")"),
        "    cats, groups, panels = d['cats'], d['groups'], d['panels']",
        "    ng = len(groups)",
        *(["    more = rank_more_cells(header, rows, X, YS[1:], cats)"] if multi else []),
    ]
    L += _rc_lines(style, True)
    # 并排表段的完整标题需要容纳量名和位置。用期刊双栏宽度，不裁切或省掉同名的部分。
    panels_as_categories = (
        entry.summary.sections == "panels" and recipe.x == entry.summary.columns[0]
    )
    # 同一条件中各次实验并排。半透明小点保留全部观测，深色短线逐次标均值。
    repeated = entry.summary.sections == "replicates" and bool(recipe.group and recipe.stack_x)
    # 跨处理合读时刻度还要说明各自的实验条件、浓度和单位。与单一浓度轴区分。
    mixed_doses = dose_groups and len(entry.summary.section_details) > 2
    size = _figsize(
        style, "2" if panels_as_categories or repeated or mixed_doses else "len(panels)"
    )
    L += _panel_axes(recipe, style, size)
    L += [
        "        for gi, g in enumerate(groups):",
        "            color = PALETTE[gi % len(PALETTE)]",
        "            cells = comparison_cells(d, p, g)",
        *(["            means = comparison_unit_cells(d, p, g)"] if recipe.unit else []),
    ]
    horizontal = recipe.orient == "h"
    colors = recipe.color_by_x or (recipe.convention == "analytes" and not recipe.palette)
    by_x = colors and recipe.group is None and not horizontal and not multi
    on_bar = bool(recipe.palette) and any(layer.mark == "bar" for layer in recipe.layers)
    for layer, tag in zip(recipe.layers, _layer_tags(recipe)):
        for line in _comparison_layer_lines(
            layer,
            tag,
            lw,
            horizontal,
            by_x,
            on_bar,
            dense=repeated,
            analytes=recipe.convention == "analytes",
        ):
            if recipe.unit and layer.mark not in ("points", "jitter"):
                line = re.sub(r"\bcells\b", "means", line)
            L.append("            " + line)
    if multi:  # 第 2、3 个数值列：同一个位置上另一种颜色的点（位置按第一列排好的 `cats`）
        L += [
            "            for k, cells_k in enumerate(more, 1):",
            "                pos, vals = comparison_points(cells_k, 0, 1, False)",
            "                if vals:",
            "                    marker, diameter, stroke = RANK_MARKERS[k]",
            "                    ax.scatter("
            + ("vals, pos" if horizontal else "pos, vals")
            + ", marker=marker, s=diameter**2, facecolors='none', edgecolors=PALETTE[k % len(PALETTE)], linewidths=stroke, label=make_label('points', YS[k]))",
        ]
    if (
        recipe.err is not None
    ):  # 误差线取自现成的误差列（`FigureRecipe.err`）：与「均值 ± 误差」的误差线同一套线宽 / 帽 / 颜色
        mid = lw[min(1, len(lw) - 1)]
        ecolor = repr(_INK) if on_bar or by_x else "color"
        L += [
            "            pos, centers, errs = qualified_error_geometry(header, rows, X, Y, ERR, cats)"
            if recipe.convention == "qualified_errors"
            else "            pos, centers, errs = comparison_error_points(d, p, g, gi, ng)",
            "            if pos:",
            "                ax.errorbar(",
            f"                    {'centers, pos, xerr' if horizontal else 'pos, centers, yerr'}=errs, fmt='none', ecolor={ecolor}, elinewidth={mid!r}, capsize=2, capthick={mid!r}, label=make_label('errorbar', g, p)",
            "                )",
        ]
    if recipe.convention == "zero_line":  # 有正有负：画出 0，正负一眼分得开
        L.append(
            f"        ax.{'axvline' if horizontal else 'axhline'}(0, color='0.5', linewidth={lw[0]!r}, linestyle='--', zorder=0, label='_zero')"
        )
    if horizontal:
        # 横向排序点图：名字在左（第 0 个 = 数值最高的在最上）、值在横轴；每行一条极淡的引导线；名字不省略（行距与图宽由收尾的 `fit_rank_rows` 按量到的名字定）
        L += [
            "        ax.set_yticks(range(len(cats)))",
            "        ax.set_yticklabels(category_labels(d, p, False))",
            "        ax.tick_params(axis='y', length=0)",
            "        ax.set_ylim(len(cats) - 0.5, -0.5)",
            "        ax.margins(x=0.06)",
            "        ax.set_axisbelow(True)",
            f"        ax.grid(axis='y', color='0.9', linewidth={min(lw)!r})",
            "        ax.set_xlabel(YLABEL)",
            "        ax.set_ylabel(XLABEL)",
        ]
        if recipe.convention == "qualified_errors":
            L.append("        ax.set_title(ERR[:-2])")
        if recipe.scale == "log_y":
            L.append('        ax.set_xscale("log")')
    elif recipe.x is None:
        L.append("        ax.set_xticks([])  # 没有类别轴：只有一个位置，组在其中并排")
    else:
        wrap = ", wrap=max(9, 90 // len(cats))" if panels_as_categories else ""
        if mixed_doses:
            wrap = ", wrap=max(9, min(16, 72 // len(cats)))"
        labels = f"category_labels(d, p, uneven and {with_n!r}{wrap})"
        if recipe.convention == "analytes":
            # 多个读数同为零时点会重叠。即使各组等大，也标出每个面板的实际样本量。
            labels = "category_labels(d, p, True)"
        if (
            recipe_mod._is_ranked(recipe)
            and entry.summary.frequency[:1] == ("counts",)
            and any(layer.mark == "bar" for layer in recipe.layers)
        ):
            # 排序频数表每类恰有一条记录。把精确条数写在类别旁，跨数量级的小项仍能逐个读出。
            labels = '[f"{name} ({n:.0f})" for name, n in zip(cats, heights)]'
        L += [
            "        ax.set_xticks(range(len(cats)))",
            f"        ax.set_xticklabels({labels})",
        ]
        if recipe_mod._is_ranked(recipe):
            # 一个类别一个值的排序图：类别可以到 30 个、名字可以很长。名字相碰时才转 / 缩字的那一段与别的比较图共用，在收尾的 `fit_fonts` 里
            # （`fit_category_ticks`）；这里只留排序图自己的两处：
            # 类别轴上的短刻度线不带信息、朝内时还会扎进柱子里：排序图不画它；点图上下各留一成，最高 / 最低的点不贴边框（柱从 0 起，只留上面）
            L.append("        ax.tick_params(axis='x', length=0)")
            if not any(layer.mark == "bar" for layer in recipe.layers):
                L.append("        ax.margins(y=0.1)")
    if not horizontal:
        L += [
            "        ax.set_xlim(-0.6, len(cats) - 0.4)",
            "        ax.set_xlabel(XLABEL)",
            "        if FACET:",
            "            ax.set_title(p)",
            *_panel_ylabel(recipe),
        ]
        if recipe.scale == "log_y":
            L.append('        ax.set_yscale("log")')
    if any(layer.mark == "bar" for layer in recipe.layers):
        L.append("    start_at_zero(fig.axes)")
    group_label = "GROUP_NAMES.get(name, name)" if group_names else "name"
    L += [
        "    if GROUP:",
        "        axes[0][0].legend(",
        f"            handles=[Patch(facecolor=PALETTE[i % len(PALETTE)], label={group_label}) for i, name in enumerate(groups)],",
        f"            frameon={bool(style['legend_frame'])!r},",
        "        )",
    ]
    if multi:  # 图例标列名（颜色 = 列）
        names = "YS_NAMES" if ys_names != list(recipe.y) else "YS"
        L += [
            "    axes[0][0].legend(",
            "        handles=[",
            "            plt.Line2D([], [], marker=shape, linestyle='none', markersize=diameter,",
            "                       color=PALETTE[i % len(PALETTE)], markeredgewidth=stroke,",
            "                       markerfacecolor='none' if i else PALETTE[0], label=name)",
            f"            for i, (name, (shape, diameter, stroke)) in enumerate(zip({names}, RANK_MARKERS))",
            "        ],",
            f"        frameon={bool(style['legend_frame'])!r},",
            "    )",
        ]
    rank_call = ""
    if horizontal:
        # 图高随行数、不超过 `RANK_MAX_HEIGHT_MM`；名字太长时图宽加到双栏（期刊规范给了图宽上限就不超过它）
        wide = min(style["width_double_mm"], style.get("max_width_mm", style["width_double_mm"]))
        if (
            not recipe.keep_levels
        ):  # 名字不多、只是长（`_with_long_names_sideways`）：留在单栏，太长的名字折行
            wide = 0.0
        rank_call = f"    fit_rank_rows(fig, {RANK_MAX_HEIGHT_MM / _MM!r}, {max(wide, style['width_single_mm']) / _MM!r})"
        L.append(rank_call)
    if multi or repeated:
        # 点沿一整列排开，图内没有哪个角是空的：图例一律放在坐标区正上方（一行；放不下才换行），不压点。排完版之后再摆（列数按真实的坐标区宽度取）
        L += ["    fig.tight_layout()", "    build_legend(axes[0][0], outside=True)"]
    L += _fit_panels(
        recipe,
        style,
        "[v for k, vs in d['cells'].items() if k[0] == p for v in vs]",
        _footer(recipe, style),
    )
    if horizontal and multi:
        # 图例摆定之后图的版面变了（挪到图外坐标区矮了 / 加宽后图内的位置不同）：行距再量一次，再让 `fit_fonts` 核一遍图例有没有压到点（都没变时这两步什么都不改）
        L.append(rank_call)
        L += _footer(recipe, style)
    if recipe.signif:
        # 先按排好的版摆一次，图例据此避开；图例、刻度定了之后坐标区可能变了，再摆一次
        call = f"    signif_marks(fig, axes[0][0], d, MARKS, {style['min_font_pt']!r}, {lw[0]!r})"
        L += [call, *_footer(recipe, style), call]
    L += [
        f"    fig.savefig(Path(__file__).resolve().parent / {stem + '.pdf'!r})",
        "",
        "",
        'if __name__ == "__main__":',
        "    main()",
        "",
    ]
    return "\n".join(L[:main_at] + _via_runtime(L[main_at:]))


# --------------------------------------------------------------------------- trend
def _trend_layer_lines(
    layer,
    tag_m: str,
    lw: list[float],
    logs=(False, False),
    with_line: bool = False,
    with_points: bool = False,
    own_rows: bool = False,
    channels: bool = False,
    pooled: bool = False,
    nested: bool = False,
) -> list[str]:
    m, s = layer.mark, layer.summary
    mid, thick = lw[min(1, len(lw) - 1)], lw[-1]
    tag = "ytag"
    lab = f"make_label({tag_m!r}, g, p, {tag})"
    if m in ("points",):
        # 同图还有折线时，点密到圆点相互叠住就不画圆点（散点仍在图上、只是不可见——数据核对读的是它的 offsets；ADR 0178 修订 2026-12-04）
        vis = ", visible=dots_apart(xs, ax)" if with_line else ""
        size = "max(0.4, min(9, 900 / len(ys)))" if channels else "9"
        # dots_apart 控制水平方向。汇总线下同一位置平均超过 16 个观测时，另按重复密度减小面积和不透明度。
        # 不做抽样、抖动或裁剪。面积至少 1 pt²、不透明度不低于 1/4，避免离群点消失。
        points = ["xs, ys = finite_pairs(*pool)", "if ys:"]
        if nested:
            return [
                *points,
                "    shape, diameter, stroke = SERIES_MARKERS[yi]",
                "    ax.scatter(xs, ys, marker=shape, s=diameter**2, linewidths=stroke,",
                f"               facecolors='none' if yi else color, edgecolors=color, label={lab})",
            ]
        if pooled:
            points.append("    ink = min(1.0, 16 * len(set(xs)) / len(ys))")
            size = "max(1.0, 9 * ink), alpha=max(0.25, ink)"
        return [
            *points,
            f"    ax.scatter(xs, ys, s={size}, color=color, linewidths=0{vis}, label={lab})",
        ]
    if m in ("line", "step"):
        draw = "ax.plot" if m == "line" else "ax.step"
        extra = "" if m == "line" else ', where="post"'

        def width(xs: str) -> str:
            # 同图画着点、且这一条序列密到圆点已不画时，线也细一档（预设里的第二档，与样式里其它中等线同值）：
            # 1.5 pt 的线在每个像素里走几十个点时叠成色带（ADR 0178 修订 2026-12-04）
            return f"{thick!r} if dots_apart({xs}, ax) else {mid!r}" if with_points else repr(thick)

        if s == "none":
            return [
                "for u, uxs, uvals in trend_units(d, p, g, y):",
                # 生存率表各列只在自己的事件行有值：空格不断线
                "    ln = line_xy(*finite_pairs(uxs, uvals))"
                if own_rows
                else "    ln = line_xy(uxs, uvals)",
                "    if ln:",
                "        iso = isolated_idx(ln[1])",
                f"        {draw}(*ln, color=color, linestyle=ls, linewidth={width('uxs')}{extra}, marker='o' if iso else 'None', markersize=2.5, markevery=iso or None, label=make_label({tag_m!r}, g, p, {tag}, u))",
            ]
        return [
            f"cx, cc, _lo, _hi = trend_centers(pool, {s!r})",
            "ln = line_xy(cx, cc)",
            "if ln:",
            "    iso = isolated_idx(ln[1])",
            f"    {draw}(*ln, color=color, linestyle=ls, linewidth={width('cx')}{extra}, marker='o' if iso else 'None', markersize=2.5, markevery=iso or None, label={lab})",
        ]
    if m == "band":
        return [
            f"cx, cc, lo, hi = trend_centers(pool, {s!r})",
            "band = band_xy(cx, lo, hi)",
            "if band:",
            f"    ax.fill_between(*band, facecolor=color, alpha=0.25, linewidth=0, label={lab})",
        ]
    if m == "errorbar":
        return [
            f"cx, cc, lo, hi = trend_centers(pool, {s!r})",
            "ex, ec, elow, ehigh = error_xy(cx, cc, lo, hi)",
            "if ex:",
            f"    ax.errorbar(ex, ec, yerr=[elow, ehigh], fmt='none', ecolor=color, elinewidth={mid!r}, capsize=2, capthick={mid!r}, label={lab})",
        ]
    if m == "fit_line":
        return [
            f"seg = fit_segment(pool, {logs[0]!r}, {logs[1]!r})",
            "if seg:",
            f"    ax.plot(*seg, color=color, linestyle={FIT_LINESTYLE!r}, linewidth={mid!r}, label={lab})",
        ]
    if m == "hline_summary":
        return [
            f"seg = hline_segment(pool, {s!r})",
            "if seg:",
            f"    ax.plot(*seg, color=color, linestyle=':', linewidth={thick!r}, label={lab})",
        ]
    raise TemplateError("template_mark_unsupported", m)


def _trend_marker_kwargs(with_line: bool, with_points: bool, width: float) -> str:
    """图例示意要与图上的画法同形：折线带线宽，圆点带记号（只画点的图线型留空）。"""
    if with_line and with_points:
        # 点密到不画圆点时（`dots_apart`），图例里也不带圆点
        return f", linewidth={width!r}, marker='o' if dots else 'None', markersize=3, markeredgewidth=0"
    if with_line:
        return f", linewidth={width!r}"
    return ""


def _dots_line(with_line: bool, with_points: bool) -> list[str]:
    """图例示意用：图上到底画没画圆点（至少一条画了 = 有）。只有「点 + 线」的图才需要。"""
    if not (with_line and with_points):
        return []
    return ["    dots = any(dots_apart(finite_pairs(*pool)[0], axes[0][0]) for pool in pools)"]


def _trend_legend_handle_lines(
    with_line: bool,
    with_points: bool,
    width: float,
    draw: list[str] | None = None,
    linestyle: str = "-",
    *,
    nested: bool = False,
) -> list[str]:
    """趋势图图例里每个分组 / y 列的示意：有折线或散点时用 Line2D（颜色、线型、记号与画出来的线一致），
    只有带 / 误差线 / 拟合线之类时才退回色块（柱形、箱线图的 Patch 图例不在这里）。"""
    if not (with_line or with_points):
        return [
            "    handles = [Patch(facecolor=PALETTE[i % len(PALETTE)], label=name) for i, name in enumerate(keys)]"
        ]
    if nested:
        return [
            "    handles = [",
            "        plt.Line2D([], [], marker=shape, markersize=diameter, linestyle='none',",
            "                   color=PALETTE[i % len(PALETTE)], markeredgewidth=stroke,",
            "                   markerfacecolor='none' if i else PALETTE[0], label=name)",
            "        for i, (name, (shape, diameter, stroke)) in enumerate(zip(keys, SERIES_MARKERS))",
            "    ]",
        ]
    if draw:  # 实测与拟合成对：图例照各自的画法
        return [
            "    handles = [",
            "        plt.Line2D(",
            "            [], [], color=PALETTE[i % len(PALETTE)], label=name,",
            f"            linestyle='' if DRAW[i] == 'points' else {linestyle!r}, linewidth={width!r},",
            "            marker='None' if DRAW[i] == 'line' else 'o', markersize=3, markeredgewidth=0,",
            "        )",
            "        for i, name in enumerate(keys)",
            "    ]",
        ]
    kw = _trend_marker_kwargs(with_line, with_points, width)
    ls = "LINESTYLES[0]" if with_line else "''"
    # 只画点：线型留空；记号照图上的散点（圆点）
    if not with_line:
        kw = ", marker='o', markersize=3, markeredgewidth=0"
    # 线型：分组时图上每个 y 列有自己的线型（图例再补「线型 ↔ y 列」），分组示意取第一档；不分组多 y 时全是实线
    return [
        "    handles = [",
        f"        plt.Line2D([], [], color=PALETTE[i % len(PALETTE)], linestyle={ls}{kw}, label=name)",
        "        for i, name in enumerate(keys)",
        "    ]",
    ]


#: 上下分格时每多一格，图高多出单图高度的这么多倍（两格 = 1.6 倍高）
PANEL_EXTRA_HEIGHT = 0.6


def _model_indices(recipe, summary):
    return [
        i
        for i, name in enumerate(summary.section_details)
        if not recipe.keep_levels or name in recipe.keep_levels
    ]


def _series_draw(recipe, summary=None) -> list[str] | None:
    """每个 y 列画成什么：表里有成对的 `X` / `X Fit`（`conventions.fit_pairs`）时，实测 `points`、拟合 `line`、没配上的 `both`；没有成对的 = None（照旧点 + 线）。
    同一条件下各有一套坐标的理论值和实测值则按组返回。只有「点 + 逐点折线」两层的趋势图才区分；脚本与期望值都从这里取。"""
    # 并排的模型和实测分别使用自己的横轴。读表已核对条件的顺序和每对的换算关系，前半组画线、后半组画点。
    if (
        summary
        and summary.sections in ("model", "validation")
        and recipe.group == summary.columns[-1]
        and len(recipe.y) == 1
        and not recipe.facet
        and not recipe.unit
        and (recipe.err is None or summary.sections == "validation")
        and not recipe.stack
        and {(ly.mark, ly.summary) for ly in recipe.layers}
        == {("points", "none"), ("line", "none")}
    ):
        if summary.sections == "validation":
            if recipe.x != summary.columns[0] or recipe.y != (summary.columns[1],):
                return None
            return ["points" if i == 0 else "line" for i in _model_indices(recipe, summary)]
        n = len(summary.section_details) // 2
        return ["line" if i < n else "points" for i in _model_indices(recipe, summary)]
    if (
        recipe.group is not None
        or recipe.unit is not None
        or recipe.panels
        or recipe.err is not None
        or {(ly.mark, ly.summary) for ly in recipe.layers} != {("points", "none"), ("line", "none")}
    ):
        return None
    if recipe.peak_fit:  # 分峰图：只有原始数据画点
        return ["points", *["line"] * (len(recipe.y) - 1)]
    pairs = conventions.fit_pairs(recipe.y)
    if not pairs:
        return None
    measured = set(pairs.values())
    return [
        "line" if i in pairs else "points" if i in measured else "both"
        for i in range(len(recipe.y))
    ]


def _reference_curves(recipe) -> dict[int, str]:
    if recipe.group is not None or recipe.panels or recipe.err is not None or _series_draw(recipe):
        return {}
    if recipe.convention == "subjects" or not any(ly.mark == "line" for ly in recipe.layers):
        return {}
    return conventions.reference_curves(recipe.x, recipe.y)


def palette_of(recipe) -> list[str]:
    """脚本里的 `PALETTE`：照参考图来画时是那张图的配色，否则是缺省的分类色。"""
    return list(recipe.palette or PALETTE)


def _series_palette(recipe) -> list[str]:
    """趋势图的 `PALETTE`：成对的实测与拟合同色；同一个条件的几个水平（温度、浓度）按大小由深到浅；其余 = 缺省的分类色。"""
    base = palette_of(recipe)
    if recipe.group is not None or recipe.panels or len(recipe.y) < 2:
        return base
    if recipe.peak_fit:  # 原始数据与背景用灰、包络线用黑，颜色留给各个峰
        return ["0.55", "0.55", "#000000", *(base[i % len(base)] for i in range(len(recipe.y) - 3))]
    if recipe.convention == "subjects":  # 每条线是一个对象，不分颜色
        return [base[0]]
    if _series_draw(recipe):
        pairs = conventions.fit_pairs(recipe.y)
        slot: dict[int, str] = {}
        for i in range(len(recipe.y)):
            if i not in pairs:
                slot[i] = base[len(slot) % len(base)]
        return [slot[pairs.get(i, i)] for i in range(len(recipe.y))]
    refs = _reference_curves(recipe)
    if refs:  # 参照用灰色，分类色留给要比较的那几条
        own = [i for i in range(len(recipe.y)) if i not in refs]
        return [
            "0.45" if i in refs else base[own.index(i) % len(base)] for i in range(len(recipe.y))
        ]
    order = conventions.ordered_series(recipe.y)
    if order:
        colors = conventions.ramp(len(order))
        return [colors[k] for k in order]
    return base


def _trend_xlabel(recipe, summary):
    x = recipe.x
    if summary.sections == "interleaved" and x == summary.columns[0]:
        # 仅整理已经写明的时间单位。仍用原列名查数。
        if m := re.fullmatch(r"(?i)(time)\s+([a-z]+)", x):
            return f"{m[1]} ({m[2]})"
    if summary.clock_mode and x == summary.columns[0]:
        if summary.clock_mode == "calendar":
            return adf.LAYER_SEP.join(summary.columns[:2])
        return f"{x} (h)"
    if stem := recipe_mod.repeated_axis_name(summary, x):
        if not adf._NAME_BRACKET.search(stem) and not adf.unit_key(stem):
            return f"{stem} ({summary.col_units[x]})"
    # 分箱坐标属于多组，图例已区分条件，横轴只写公共量名。
    if len(recipe.y) > 1 and adf.bin_center(x) and (layer := adf.layer_of(x)):
        heads = {e[0] for y in recipe.y if (e := adf.layer_of(y))}
        if layer[0] in heads and len(heads) == len(recipe.y):
            return adf.axis_label(x, summary).removeprefix(layer[0] + adf.LAYER_SEP)
    return adf.axis_label(x, summary)


def _date_ticks(summary):
    lines = ["        ax.xaxis_date()"]
    if summary.clock_mode == "calendar":
        lines += [
            "        import matplotlib.dates as mdates",
            "        locator = mdates.AutoDateLocator(minticks=3, maxticks=5)",
            "        ax.xaxis.set_major_locator(locator)",
            "        dates = mdates.ConciseDateFormatter(locator)",
            "        dates.formats[2] = dates.zero_formats[2] = '%m-%d'",
            "        dates.offset_formats[2] = '%Y'",
            "        ax.xaxis.set_major_formatter(dates)",
        ]
    return lines


def _uses_endpoints(summary, recipe) -> bool:
    """随访表的上下限给出的是坐标。生成脚本和验算误差棒采用同一判据。"""
    return summary.sections == "followup" and recipe.err_cols == tuple(
        y + " 95% CI" for y in recipe.y
    )


def _render_trend(entry, recipe, data_rel, stem, style) -> str:
    is_xlsx = _is_xlsx(entry)
    x_is_date = entry.summary.per_column[recipe.x].kind == "date"
    lw = style["line_widths_pt"]
    endpoints = _uses_endpoints(entry.summary, recipe)
    followup = endpoints and recipe.facet == entry.summary.columns[1] and not recipe.group
    draw = _series_draw(recipe, entry.summary)
    validation = bool(draw and entry.summary.sections == "validation")
    palette = _series_palette(recipe)
    if draw and recipe.group and entry.summary.sections == "model":
        n = len(entry.summary.section_details) // 2
        palette = [palette[i % n % len(palette)] for i in _model_indices(recipe, entry.summary)]
    L = _header(entry, recipe, data_rel, "变化趋势", is_xlsx)
    if is_xlsx:
        L.append(f"SHEET = {recipe.sheet!r}")
    large = entry.summary.large is not None
    if large:
        L.append(f"REDUCE = {large_spec(entry.summary, recipe)!r}")
    # 多条纵轴：单位相同且有共同量名就写「量名 (单位)」（每条线叫什么在图例里）；否则轴标题留空（2026-12-08：不再逐列罗列）
    ylabel = (
        _shared_label(recipe.y, entry.summary)
        if len(recipe.y) > 1
        else _value_label(
            recipe, entry.summary
        )  # 合并的重复测量：值列是合成的，单位取那几列在单位行里共同的
    )
    negated = recipe.convention == "nyquist_negated"
    if negated:
        ylabel = f"−{ylabel}"
    # 单位行里的共同单位已经写在纵轴标题上（「量名 (单位)」）：图例只留名字，不逐条重复；轴标题留空（只有单位没有量名）时单位留在图例里，不丢
    legend_names = None
    if len(recipe.y) > 1 and not recipe.panels and not ylabel:
        quantity = conventions.shared_quantity(recipe.y)
        if quantity:
            ylabel, legend_names = _with_units(recipe.y, *quantity, entry.summary)
    sparse = (
        entry.summary.sections == "sparse_series"
        and recipe.x == entry.summary.columns[0]
        and tuple(recipe.y) == tuple(entry.summary.columns[1:])
        and not recipe.group
        and not recipe.panels
        and not recipe.facet
        and [layer.mark for layer in recipe.layers] == ["points"]
    )
    split = (
        entry.summary.sections == "interleaved"
        and recipe.x == entry.summary.columns[0]
        and not (recipe.group or recipe.panels or recipe.facet)
        and [layer.mark for layer in recipe.layers] == ["points"]
        and len(recipe.y) in (2, 3)
        and len({c.partition(adf.LAYER_SEP)[0] for c in recipe.y}) == 1
    )
    if sparse:
        title, _xname, ylabel, *legend_names = entry.summary.section_details
    if split:
        ylabel = recipe.y[0].partition(adf.LAYER_SEP)[0]
        legend_names = [c.partition(adf.LAYER_SEP)[2] for c in recipe.y]
    if sparse or split:
        L.append(f"SERIES_MARKERS = {_nested_markers(lw, len(recipe.y))!r}")
    legend_units = (
        replace(entry.summary, col_units={})
        if len(recipe.y) > 1 and ylabel and adf.shared_row_unit(recipe.y, entry.summary)
        else entry.summary
    )
    extended_styles = bool(recipe.group) and len(recipe.y) > 3
    styles = LINESTYLES if extended_styles else LINESTYLES[:3]
    binned = entry.summary.sections == "intervals" and recipe.x == entry.summary.columns[0]
    xlabel = _trend_xlabel(recipe, entry.summary)
    mean_title = ""
    if (
        recipe.err_kind == "sem"
        and isinstance(recipe.err, str)
        and adf.mean_error_unit(recipe.err)
        and len(recipe.y) == 1
        and not (recipe.group or recipe.facet or recipe.stack or recipe.panels)
        and recipe.x.rpartition(adf.LAYER_SEP)[0] == recipe.y[0].rpartition(adf.LAYER_SEP)[0]
        and adf.error_match(recipe.err, [recipe.y[0]])[1] == [recipe.y[0]]
    ):
        mean_title, _, xlabel = xlabel.rpartition(adf.LAYER_SEP)
        ylabel = ylabel.rpartition(adf.LAYER_SEP)[2] + " ± SEM"
    if recipe.indexed_pairs and entry.summary.coordinate_labels:
        xlabel, ylabel = entry.summary.coordinate_labels
    if binned:
        xlabel = entry.summary.columns[1].replace("[um]", "[µm]")
        quantities = {y.partition(adf.LAYER_SEP)[0] for y in recipe.y}
        if len(quantities) == 1 and quantities.issubset(entry.summary.section_details):
            title = next(iter(quantities))
            ylabel = "Measured value" if title.startswith("Readings ") else title
            legend_names = [y.partition(adf.LAYER_SEP)[2] for y in recipe.y]
    elif entry.summary.sections == "bin_counts" and recipe.x == entry.summary.columns[0]:
        ylabel = entry.summary.section_details[1]
    # 只延长扩展线型的图例示意，保证短图例也能展示虚线节奏。
    handle_length = ", handlelength=3.5" if extended_styles else ""
    names = legend_names or [adf.axis_label(y, legend_units) for y in recipe.y]
    series_names = [series_label(y, n, entry.summary) for y, n in zip(recipe.y, names, strict=True)]
    L += [
        f"X = {recipe.x!r}",
        f"YS = {list(recipe.y)!r}",
        f"GROUP = {recipe.group!r}",
        f"FACET = {recipe.facet!r}",
        f"UNIT = {recipe.unit!r}",
        *([f"ERR = {recipe.to_dict()['err']!r}"] if recipe.err is not None else []),
        f"X_IS_DATE = {x_is_date!r}",
        f"XLABEL = {typeset_units(xlabel, entry.summary)!r}",
        f"YLABEL = {typeset_units(ylabel, entry.summary)!r}",
        f"YLABELS = {series_names!r}",
        f"PALETTE = {palette!r}",
        *([f"DRAW = {draw!r}"] if draw else []),
        f"LINESTYLES = {list(styles)!r}",
    ]
    refs = _reference_curves(recipe)
    if refs:
        L.append(f"REFS = {refs!r}  # 只是参照的曲线：灰色、这种线型、不画圆点")
    if draw and entry.summary.sections != "validation":
        L.append("# DRAW：实测画点（points），表里给的理论或拟合值画线（line），成对的同色")
    if recipe.peak_fit == "relative":
        L.append(
            "# 表里各个峰的数值不含背景：画的时候逐点加上背景（trend_data 的 base），峰才落在谱图上"
        )
    if recipe.panels:
        groups_of = recipe_mod._panel_groups(recipe)
        L += [
            f"PANELS = {list(recipe.panels)!r}",
            f"PANEL_YLABELS = {[typeset_units(_shared_label(list(cols), entry.summary) if len(cols) > 1 else adf.axis_label(cols[0], entry.summary), entry.summary) for cols in groups_of]!r}",
        ]
    if is_xlsx:
        reader = _xlsx_reader_expr(entry, "DATA", "SHEET")
    elif large:
        reader = _large_reader_expr(entry)
    else:
        reader = _reader_expr(entry, False)
    L += ["", "", "def main():"]
    main_at = len(L)
    L += _read_lines(recipe, reader, sections=entry.summary.sections)
    if x_is_date:
        L += [
            "    import matplotlib.dates",
            "",
            "    try:  # 日期数值按 1970 纪元算（与 Tavotto 的期望值一致）；本进程已用过别的纪元时 matplotlib 会拒绝，保持原状",
            '        matplotlib.dates.set_epoch("1970-01-01T00:00:00")',
            "    except RuntimeError:",
            "        pass",
        ]
    L += [
        "    d = trend_data(header, rows, X, YS, GROUP, FACET, UNIT, X_IS_DATE"
        + (", ERR" if recipe.err is not None else "")
        + (", endpoints=True" if endpoints else "")
        + (", by_row=True" if recipe.order == "by_row" else "")
        + (", negate=True" if negated else "")
        + (", base=(YS[1], 3))" if recipe.peak_fit == "relative" else ")"),
        "    groups, panels = d['groups'], d['panels']",
    ]
    L += _rc_lines(style, True)
    runs = (
        entry.summary.sections in ("runs", "curves")
        and recipe.facet == entry.summary.columns[-1]
        and not recipe.group
        and len(recipe.y) == 1
    )
    individual = bool(recipe.channel_panels and recipe.indexed_pairs)
    channels = recipe.channel_panels or runs
    if followup:
        width = style["width_double_mm"] / _MM
        height = 0.5 * width * style["ratio_single"]
        L += [
            "    nrows=(len(panels)+1)//2",
            f"    fig, axes = plt.subplots(nrows, 2, sharex=True, figsize=({width!r}, nrows*{height!r}), squeeze=False)",
            "    if len(panels)%2:",
            "        axes[-1][-1].set_visible(False)",
            "    pools=[]",
            "    for pi, p in enumerate(panels):",
            "        ax=axes.flat[pi]",
            "        for gi,g in enumerate(groups):",
            "            for yi,y in enumerate(YS):",
            "                color=PALETTE[yi % len(PALETTE)]",
        ]
    elif channels:
        width = style["width_single_mm"] / _MM
        count = entry.summary.groups[recipe.facet] if runs else len(recipe.stack_xs)
        height = width * style["ratio_single"] * (1 + PANEL_EXTRA_HEIGHT * (count - 1))
        L += [
            f"    fig, axes = plt.subplots(len(panels), 1, sharex={not individual}, sharey={not individual}, figsize=({width!r}, {height!r}), squeeze=False)",
            "    pools = []",
            "    for pi, p in enumerate(panels):",
            "        ax = axes[pi][0]",
            "        for gi, g in enumerate(groups):",
            "            for yi, y in enumerate(YS):",
            "                color = PALETTE[pi % len(PALETTE)]",
        ]
    elif (
        recipe.panels
    ):  # 上下分格：每个纵轴列画在自己那一格，几格共用横轴、各有纵轴（`FigureRecipe.panels`）
        ws = style["width_single_mm"] / _MM
        k = max(recipe.panels) + 1
        tall = ws * style["ratio_single"] * (1 + PANEL_EXTRA_HEIGHT * (k - 1))
        L += [
            f"    fig, axes = plt.subplots({k}, 1, sharex=True, figsize=({ws!r}, {tall!r}), squeeze=False)",
            "    pools = []",
            "    for pi, p in enumerate(panels):",
            "        for gi, g in enumerate(groups):",
            "            for yi, y in enumerate(YS):",
            "                ax = axes[PANELS[yi]][0]",
            "                color = PALETTE[yi % len(PALETTE)]",
        ]
    else:
        size = _figsize(style, "2" if binned else "len(panels)")
        L += [
            f"    fig, axes = plt.subplots(1, len(panels), sharey=True, figsize={size}, squeeze=False)",
            "    pools = []",
            "    for pi, (p, ax) in enumerate(zip(panels, axes[0])):",
            "        for gi, g in enumerate(groups):",
            "            for yi, y in enumerate(YS):",
            "                color = PALETTE[(gi if GROUP else yi) % len(PALETTE)]",
        ]
    L += [
        "                ls = '--'"
        if validation
        else "                ls = REFS.get(yi, '-')"
        if refs
        else "                ls = LINESTYLES[yi % len(LINESTYLES)] if GROUP else '-'",
        "                ytag = y if len(YS) > 1 else ''",
        "                pool = trend_pool(d, p, g, y)",
        *(
            [
                "                means = trend_unit_pool(d, p, g, y)  # 每个个体在每个横轴位置只算一次"
            ]
            if recipe.unit and any(layer.summary != "none" for layer in recipe.layers)
            else []
        ),
        "                pools.append(pool)",
    ]
    logs = (recipe.scale in ("log_x", "log_xy"), recipe.scale in ("log_y", "log_xy"))
    pooled = any(layer.mark == "line" and layer.summary != "none" for layer in recipe.layers)
    with_line = any(layer.mark in ("line", "step") for layer in recipe.layers)
    with_points = any(layer.mark == "points" for layer in recipe.layers)
    mid_lw = lw[min(1, len(lw) - 1)]
    for layer, tag in zip(recipe.layers, _layer_tags(recipe)):
        if draw:  # 拟合值只画线、实测只画点（点再密也画：没有线替它）
            other = "line" if layer.mark == "points" else "points"
            idx = "gi" if recipe.group else "yi"
            L.append(f"                if DRAW[{idx}] != {other!r}:")
        widths = lw[:1] if recipe.convention == "subjects" else lw  # 一条线一个对象：用最细的一档
        for line in _trend_layer_lines(
            layer,
            tag,
            widths,
            logs,
            with_line and not draw,
            with_points,
            recipe.convention == "survival",
            channels=channels,
            pooled=pooled,
            nested=sparse or split,
        ):
            if recipe.unit and layer.summary != "none":  # 汇总按个体等权
                line = re.sub(r"\bpool\b", "means", line)
            if refs:
                line = line.replace(
                    "visible=dots_apart(xs, ax)", "visible=yi not in REFS and dots_apart(xs, ax)"
                )
            L.append(("                    " if draw else "                ") + line)
    if recipe.peak_fit in ("relative", "absolute"):  # 各个峰填充到背景线
        L += [
            "                if yi >= 3:",
            "                    bx, bv = trend_pool(d, p, g, YS[1])",
            "                    ax.fill_between(bx, bv, pool[1], color=color, alpha=0.25, linewidth=0, zorder=0, label=make_label('peak', g, p, y))",
        ]
    if recipe.convention == "binned_errors":
        mid = lw[min(1, len(lw) - 1)]
        L += [
            "                ex, ey, dx, dy = bin_error_geometry(header, rows, X, y, ERR)",
            "                ax.errorbar(",
            f"                    ex, ey, xerr=dx, yerr=dy, fmt='none', ecolor=color, elinewidth={mid!r}, capsize=2, capthick={mid!r}, label=make_label('errorbar', g, p, ytag)",
            "                )",
            "                ax.set_title(ERR[:-2])",
        ]
    elif recipe.err is not None:  # 误差线取自现成的误差列（`FigureRecipe.err`，只配单个 y）
        mid = lw[min(1, len(lw) - 1)]
        L += [
            "                ex, ey, ee = trend_error_points(d, p, g, y)",
            "                if ex:",
            "                    ax.errorbar(",
            f"                        ex, ey, yerr=ee, fmt='none', ecolor=color, elinewidth={mid!r}, capsize=2, capthick={mid!r}, label=make_label('errorbar', g, p, ytag)",
            "                    )",
        ]
    if recipe.panels:
        # 每格的纵轴标题（那一格几列共同的量名 / 单位，一列就是它自己）；横轴标题只写在最下面一格；一格里不止一列才有图例
        kw = _trend_marker_kwargs(with_line, with_points, mid_lw)
        if not with_line:
            kw = ", marker='o', markersize=3, markeredgewidth=0"
        ls = "LINESTYLES[0]" if with_line else "''"
        L += [
            *_dots_line(with_line, with_points),
            "    for k, row in enumerate(axes):",
            "        ax = row[0]",
            "        ax.set_ylabel(PANEL_YLABELS[k])",
        ]
        if recipe.convention == "reversed_x":
            L.append("        if k == 0:")
            L.append("            ax.invert_xaxis()")
        if x_is_date:
            L += _date_ticks(entry.summary)
        if recipe.scale in ("log_x", "log_xy"):
            L.append('        ax.set_xscale("log")')
        if recipe.scale in ("log_y", "log_xy"):
            L.append('        ax.set_yscale("log")')
        L += [
            "        mine = [i for i in range(len(YS)) if PANELS[i] == k]",
            "        if len(mine) > 1:",
            "            handles = [",
            f"                plt.Line2D([], [], color=PALETTE[i % len(PALETTE)], linestyle={ls}{kw}, label=YLABELS[i])",
            "                for i in mine",
            "            ]",
            f"            ax.legend(handles=handles, frameon={bool(style['legend_frame'])!r})",
            "    axes[-1][0].set_xlabel(XLABEL)",
        ]
        L += _footer(recipe, style)
        L += [
            f"    fig.savefig(Path(__file__).resolve().parent / {stem + '.pdf'!r})",
            "",
            "",
            'if __name__ == "__main__":',
            "    main()",
            "",
        ]
        return "\n".join(L[:main_at] + _via_runtime(L[main_at:]))
    if followup:
        a, b, diff = entry.summary.section_details
        is_diff = recipe.y == (diff,)
        title = f"{b} − {a}" if is_diff else "Mean"
        if is_diff and recipe.scale not in ("log_y", "log_xy"):
            L.append(
                "        ax.axhline(0, linestyle='--', linewidth=0.55, color='0.55', zorder=0, label='_reference')"
            )
        L += [
            "        ax.set_title(p)",
            "        if pi >= len(panels)-2:",
            "            ax.tick_params(axis='x',labelbottom=True)",
            "            ax.set_xlabel(XLABEL)",
            "        if pi%2==0:",
            f"            ax.set_ylabel({(title + ' (95% CI)')!r})",
        ]
    elif individual:
        L += [
            "        ax.set_title(p)",
            "        ax.set_xlabel(XLABEL)",
            "        ax.set_ylabel(YLABEL)",
        ]
    elif channels:
        L += [
            "        ax.set_title(p)",
            "        if pi == len(panels) - 1:",
            "            ax.set_xlabel(XLABEL)",
            "        if pi == len(panels)//2:",
            "            ax.set_ylabel(YLABEL)",
        ]
    else:
        L += [
            "        ax.set_xlabel(XLABEL)",
            "        if FACET:",
            "            ax.set_title(p)",
            "        if pi == 0:",
            "            ax.set_ylabel(YLABEL)",
        ]
    if sparse:
        L.append(f"        ax.set_title({title!r})")
    if mean_title:
        import textwrap

        heading = textwrap.fill(
            mean_title, width=42, break_long_words=False, break_on_hyphens=False
        )
        L.append(f"        ax.set_title({heading!r})")
    if binned:
        # 标出实际区间而非伪造中点、等宽直方柱或折算密度。
        L += [
            "        ax.yaxis.set_offset_position('right')",
            "        ax.set_xticks([float(r[0]) for r in rows])",
            "        ax.set_xticklabels([r[1] for r in rows], rotation=45, ha='right')",
        ]
    if x_is_date:
        L += _date_ticks(entry.summary)
    if recipe.panel_scales:
        L += [
            "        scale = STACK_SCALES[STACK_LABELS.index(p)]",
            '        if scale in ("log_y", "log_xy"):',
            '            ax.set_yscale("log")',
            '        if scale in ("log_x", "log_xy"):',
            '            ax.set_xscale("log")',
        ]
    if recipe.scale in ("log_y", "log_xy"):
        L.append('        ax.set_yscale("log")')
    if recipe.scale in ("log_x", "log_xy"):
        L.append('        ax.set_xscale("log")')
    if recipe.convention == "reversed_x":  # 这类谱图按惯例从大到小画
        L += ["        if not ax.xaxis_inverted():", "            ax.invert_xaxis()"]
    if recipe.convention in (
        "nyquist",
        "nyquist_negated",
    ):  # 实部与虚部同一个量：等比例，半圆不变形
        L.append("        ax.set_aspect('equal', adjustable='datalim')")
    if (
        recipe.convention == "decision_curve"
    ):  # Treat all 一路跌到很深的负值：窗口只留有用的那一段，各模型才分得开（数据一个不少）
        L += [
            "        top = max((v for _xs, vs in pools for v in vs if v == v), default=0)",
            "        if top > 0:",
            "            ax.set_ylim(-0.25 * top, 1.1 * top)",
        ]
    if (
        entry.summary.clock_mode == "cycles"
        and recipe.x == entry.summary.columns[0]
        and recipe.scale in ("linear", "log_y")
    ):
        L.append("        ax.set_xticks(range(0, 24, 4))")
    elif (
        not binned
        and not x_is_date
        and not large
        and not recipe.panel_scales
        and recipe.scale in ("linear", "log_y")
    ):
        L += [
            "        if all(float(x).is_integer() for xs, _vs in pools for x in xs):",
            "            ax.locator_params(axis='x', integer=True)  # 整数步（第几步、第几次）：不标半步",
        ]
    if recipe.convention == "unit_diagonal":
        L += [
            "        ax.plot(",
            f"            [0, 1], [0, 1], color={IDENTITY_COLOR!r}, linestyle={FIT_LINESTYLE!r}, linewidth={lw[0]!r}, zorder=0,",
            "            label=make_label('identity_line', '', p),",
            "        )",
            "        ax.set(xlim=(-0.02, 1.02), ylim=(-0.02, 1.02), aspect='equal')",
        ]
    if recipe.convention == "survival":  # 生存率从 0 起读
        L.append("    start_at_zero(fig.axes)")
    L += [
        "    keys = groups if GROUP else (YLABELS if len(YS) > 1 else [])"
        if recipe.convention != "subjects"
        else "    keys = []  # 每条线是一个对象，编号不进图例",
        *(
            [
                f"    keys = [name + ' ± error bar (assumed)' if name == {entry.summary.section_details[0]!r} else name for name in keys]"
            ]
            if validation and recipe.err
            else []
        ),
        *([] if draw else _dots_line(with_line, with_points)),
        *_trend_legend_handle_lines(
            with_line,
            with_points,
            mid_lw,
            draw,
            "--" if validation else "-",
            nested=sparse or split,
        ),
        *(
            [
                "    for i, style in REFS.items():",
                "        handles[i].set(linestyle=style, marker='None')",
            ]
            if refs
            else []
        ),
        "    if GROUP and len(YS) > 1:  # 线型按 y 列区分：图例里补「线型 ↔ y 列」",
        "        handles += [",
        f'            plt.Line2D([], [], color="#000000", linestyle=LINESTYLES[i % len(LINESTYLES)]{_trend_marker_kwargs(with_line, with_points, mid_lw)}, label=name)',
        "            for i, name in enumerate(YLABELS)",
        "        ]",
        "    if handles:",
        f"        axes[0][0].legend(handles=handles, frameon={bool(style['legend_frame'])!r}{handle_length})",
    ]
    if binned:
        L += [
            "    if handles:",
            "        fig.tight_layout()",
            "        build_legend(axes[0][0], outside=True)",
        ]
    L += _footer(recipe, style)
    L += [
        f"    fig.savefig(Path(__file__).resolve().parent / {stem + '.pdf'!r})",
        "",
        "",
        'if __name__ == "__main__":',
        "    main()",
        "",
    ]
    return "\n".join(L[:main_at] + _via_runtime(L[main_at:]))


# --------------------------------------------------------------------------- 生存曲线
#: 删失竖线的长度与粗细（pt）
CENSOR_SIZE = 6
CENSOR_WIDTH = 1.0


def _render_events(entry, recipe, data_rel, stem, style) -> str:
    """逐个个体记录 → Kaplan–Meier 阶梯线（`km_curves` 在脚本里从原始记录算），删失处画竖线；图例写组名与个体数。"""
    is_xlsx = _is_xlsx(entry)
    L = _header(entry, recipe, data_rel, "生存曲线", is_xlsx)
    if is_xlsx:
        L.append(f"SHEET = {recipe.sheet!r}")
    reader = _xlsx_reader_expr(entry, "DATA", "SHEET") if is_xlsx else _reader_expr(entry, False)
    width = style["line_widths_pt"][-1]
    L += [
        f"X = {recipe.x!r}",
        f"YS = {list(recipe.y)!r}  # 各组；每个非空格是一个个体：1 = 事件，0 = 删失",
        f"XLABEL = {typeset_units(adf.axis_label(recipe.x, entry.summary), entry.summary)!r}",
        f"PALETTE = {palette_of(recipe)!r}",
        "",
        "",
        "def main():",
    ]
    main_at = len(L)
    L += _read_lines(recipe, reader, sections=entry.summary.sections)
    L += _rc_lines(style, False)
    L += [
        f"    fig, ax = plt.subplots(figsize={_figsize(style, '1')})",
        "    handles = []",
        "    curves = km_curves(header, rows, X, YS)",
        "    for i, (name, curve) in enumerate(zip(YS, curves)):",
        "        times, surv, censor_times, censor_surv, n = curve",
        "        color = PALETTE[i % len(PALETTE)]",
        f"        ax.step(times, surv, where='post', color=color, linewidth={width!r}, label=make_label('step', name))",
        "        if censor_times:",
        f"            ax.plot(censor_times, censor_surv, linestyle='none', marker='|', markersize={CENSOR_SIZE}, markeredgewidth={CENSOR_WIDTH}, color=color, label=make_label('censor', name))",
        f"        handles.append(plt.Line2D([], [], color=color, linewidth={width!r}, label=f'{{name}} (n={{n}})'))",
        "    ax.set_ylim(0, 1.05)",
        "    ax.set_xlabel(XLABEL)",
        "    ax.set_ylabel('Survival probability')",
        f"    ax.legend(handles=handles, frameon={bool(style['legend_frame'])!r})",
    ]
    L += _footer(recipe, style)
    L += _tail(stem)
    return "\n".join(L[:main_at] + _via_runtime(L[main_at:]))


def _expected_events(values, recipe) -> list[dict]:
    out = []
    curves = km_curves(values.columns, values.rows, recipe.x, list(recipe.y))
    for name, (times, surv, censor_times, censor_surv, _n) in zip(recipe.y, curves):
        for mark, xs, ys in (("step", times, surv), ("censor", censor_times, censor_surv)):
            if xs:
                out.append(_entry(make_label(mark, name), "xy", _interleave(xs, ys), (len(xs), 2)))
    return out


# --------------------------------------------------------------------------- relationship
#: 平面分布图的数据层点数超过这个数就栅格化（几千个矢量小圆点会让 PDF / SVG 变成几 MB）；栅格化的分辨率
FIELD_RASTER_ABOVE = 2000
FIELD_RASTER_DPI = 300
FIELD_SEQUENTIAL_CMAP = "viridis"
FIELD_DIVERGING_CMAP = "RdBu_r"


def _render_field(entry, recipe, data_rel, stem, style) -> str:
    """平面分布图：两个坐标是位置、颜色表示数值，带色条。**不插值、不平滑**：间距规则的网格画 `pcolormesh`（每格一个值，没测的格子留白），
    交错的晶格 / 缺格点 / 间距不规则的画按点距定大小的散点（`fit_field_markers`）；高度类有正有负的量用以 0 为中心的发散色图，否则用感知均匀的顺序色图。"""
    is_xlsx = _is_xlsx(entry)
    x, y, c = recipe.x, recipe.y[0], recipe.color
    L = _header(entry, recipe, data_rel, "平面分布图", is_xlsx)
    if is_xlsx:
        L.append(f"SHEET = {recipe.sheet!r}")
    tag = _layer_tags(recipe)[0]
    labels = recipe_mod.field_labels(x, y, c, entry.summary)
    L += [
        f"X = {x!r}",
        f"Y = {y!r}",
        f"COLOR = {c!r}",
        f"XLABEL = {typeset_units(labels[0], entry.summary)!r}",
        f"YLABEL = {typeset_units(labels[1], entry.summary)!r}",
        f"CLABEL = {typeset_units(labels[2], entry.summary)!r}",
        f"EQUAL_AXES = {recipe_mod.field_equal_axes(x, y)!r}",
        f"RASTER_ABOVE = {FIELD_RASTER_ABOVE!r}",
        f"RASTER_DPI = {FIELD_RASTER_DPI!r}",
        f"SEQUENTIAL_CMAP = {FIELD_SEQUENTIAL_CMAP!r}",
        f"DIVERGING_CMAP = {FIELD_DIVERGING_CMAP!r}",
    ]
    L += ["", "", "def main():"]
    main_at = len(L)
    L += ["    from mpl_toolkits.axes_grid1 import make_axes_locatable", ""]
    L += _read_lines(recipe, _reader_expr(entry, is_xlsx))
    L += [
        "    d = field_data(header, rows, X, Y, COLOR)",
        '    xs, ys, cs = d["xs"], d["ys"], d["cs"]',
        '    grid = field_grid(xs, ys, cs, d["gap_xs"], d["gap_ys"])  # 没测的格子留白；间距不规则时改画散点',
        "    vmin, vmax, diverging = field_limits(cs)",
        "    cmap = DIVERGING_CMAP if diverging else SEQUENTIAL_CMAP",
        "    raster = len(cs) > RASTER_ABOVE",
    ]
    L += _rc_lines(style, False)
    L += [
        '    plt.rcParams["savefig.dpi"] = RASTER_DPI',
        f"    fig, ax = plt.subplots(figsize={_figsize(style, '1')})",
        "    if EQUAL_AXES:",
        '        span = (grid["x"], grid["y"]) if grid else (xs, ys)',
        "        fig.set_size_inches(*field_figsize(*span, *fig.get_size_inches()))",
        "    if grid:",
        "        art = ax.pcolormesh(",
        '            grid["x_edges"], grid["y_edges"], grid["z"], cmap=cmap, vmin=vmin, vmax=vmax,',
        # 边界数组比 z 大一圈：不写明 flat，用户的 `pcolor.shading: nearest / gouraud` 会让脚本直接报错
        '            shading="flat",',
        f'            edgecolors="face", linewidth=0, rasterized=raster, label=make_label({tag!r}),',
        "        )",
        "    else:",
        "        art = ax.scatter(",
        "            xs, ys, c=cs, s=9, cmap=cmap, vmin=vmin, vmax=vmax, linewidths=0,",
        f"            rasterized=raster, label=make_label({tag!r}),",
        "        )",
        "    ax.set_xlabel(XLABEL)",
        "    ax.set_ylabel(YLABEL)",
        "    if EQUAL_AXES:",
        '        ax.set_aspect("equal", adjustable="box")',
        "    bar = fig.colorbar(art, cax=make_axes_locatable(ax).append_axes('right', size='4%', pad=0.08))",
        "    bar.set_label(CLABEL)",
        "    bar.solids.set_rasterized(raster)",
    ]
    L += _footer(recipe, style)
    L += [
        "    if not grid:",
        "        fit_field_markers(fig, ax, art, xs, ys)",
    ]
    L += _tail(stem)
    return "\n".join(L[:main_at] + _via_runtime(L[main_at:]))


def _render_matrix(entry, recipe, data_rel, stem, style) -> str:
    """热图（ADR 0178 修订 2026-12-15）：每行一个对象、每列一个样本，颜色表示原值，带色条；第一行在最上面。
    亮度单调的顺序色图（sciviz G-022）、色阶取数据的最小 / 最大（G-023：中点要有语义，不凭有负数就发散）；不聚类、不标准化。
    方阵（`recipe.matrix_kind`，ADR 0178 修订 2026-12-17）画正方格；相关系数矩阵（`corr`）的 0 有确定含义，才用红蓝发散色、色阶固定 −1..1。"""
    is_xlsx = _is_xlsx(entry)
    L = _header(entry, recipe, data_rel, "热图", is_xlsx)
    if is_xlsx:
        L.append(f"SHEET = {recipe.sheet!r}")
    tag = _layer_tags(recipe)[0]
    L += [
        f"X = {recipe.x!r}",
        f"COLS = {list(recipe.y)!r}",
        f"CLABEL = {typeset_units(adf.unit_shown(recipe.y, entry.summary), entry.summary)!r}",
        f"CMAP = {(FIELD_DIVERGING_CMAP if recipe.matrix_kind == 'corr' else FIELD_SEQUENTIAL_CMAP)!r}",
        f"RASTER_DPI = {FIELD_RASTER_DPI!r}",
    ]
    L += ["", "", "def main():"]
    main_at = len(L)
    L += ["    from mpl_toolkits.axes_grid1 import make_axes_locatable", ""]
    L += _read_lines(recipe, _reader_expr(entry, is_xlsx))
    L += ["    d = matrix_data(header, rows, X, COLS)"]
    L += _rc_lines(style, False)
    L += [
        # 色阵栅格化（坐标轴、文字仍是矢量）：矢量的相邻色块在阅读器里会被抗锯齿出不规则的细白缝
        '    plt.rcParams["savefig.dpi"] = RASTER_DPI',
        f"    fig, ax = plt.subplots(figsize={_figsize(style, '1')})",
        "    art = ax.pcolormesh(",
        '        d["z"], cmap=CMAP, vmin=d["lo"], vmax=d["hi"], edgecolors="face", linewidth=0,'
        if recipe.matrix_kind != "corr"
        else '        d["z"], cmap=CMAP, vmin=-1.0, vmax=1.0, edgecolors="face", linewidth=0,',
        # 同上：nearest / gouraud 下只给 C 会让色块与刻度错开半格
        '        shading="flat",',
        f"        rasterized=True, label=make_label({tag!r}),",
        "    )",
        *(["    ax.set_aspect('equal')  # 行与列是同一组：正方格"] if recipe.matrix_kind else []),
        "    ax.set_xticks([i + 0.5 for i in range(len(d['cols']))])",
        "    ax.set_xticklabels(d['cols'])",
        "    ax.set_yticks([i + 0.5 for i in range(len(d['names']))])",
        "    ax.set_yticklabels(d['names'])",
        "    ax.tick_params(length=0)",
        "    ax.invert_yaxis()",
        "    bar = fig.colorbar(art, cax=make_axes_locatable(ax).append_axes('right', size='4%', pad=0.08))",
        "    bar.ax.tick_params(direction='out')  # 刻度朝外，不压在色带上",
        "    bar.solids.set_rasterized(True)",
        "    if CLABEL:",
        "        bar.set_label(CLABEL)",
    ]
    # 方阵（与格子不多的热图）格内标数值（灰度打印也读得出正负）：字色按格子底色的明度取黑 / 白；排版定了以后量，任一个数字放不进格子就一个都不标
    L += [
        "    vals = [v for line in d['z'] for v in line if v == v]",
        *(
            ["    nd = 2"]
            if recipe.matrix_kind == "corr"
            else [
                "    import math",
                "",
                "    top = max(abs(v) for v in vals) or 1.0",
                "    need = 2 - math.floor(math.log10(top))  # 最大值留三位有效数字要几位小数",
                "    nd = min(3, max(0, need))",
                # 测量值有较大的共同基数时，差异的量级由整条色阶决定。仍限制在三位小数内。
                "    span = max(vals) - min(vals)",
                "    if 0 < span < top / 10:",
                "        nd = min(3, max(nd, 2 - math.floor(math.log10(span))))",
                "    nd = next((k for k in range(nd) if all(round(v, k) == v for v in vals)), nd)  # 不补多余的 0",
            ]
        ),
        "    marks = []",
        "    for i, line in enumerate(d['z']):"
        if recipe.matrix_kind
        else f"    for i, line in enumerate(d['z'] if len(vals) <= {MATRIX_MARK_CELLS} else []):",
        "        for j, v in enumerate(line):",
        "            if v != v:  # 空格子留白",
        "                continue",
        "            r, g, b, _ = art.cmap(art.norm(v))",
        "            ink = 'white' if 0.2126 * r + 0.7152 * g + 0.0722 * b < 0.45 else 'black'",
        "            s = f'{v:.{nd}f}'",
        *(
            []
            if recipe.matrix_kind == "corr"  # 相关系数的量级固定，两位小数就够
            else [
                "            if v and (need > 3 or not float(s)):  # 小数位不够：非零值不许写成 0",
                "                s = f'{v:.2g}'",
            ]
        ),
        "            s = s.replace('-', '\\u2212')",
        "            marks.append(ax.text(j + 0.5, i + 0.5, s, ha='center', va='center', color=ink,",
        f"                                 fontsize={style['min_font_pt']!r}))",
    ]
    L += _footer(recipe, style)
    if not recipe.matrix_kind:
        # 共同基数很大时，保留有意义的小数可能比原来的格子略宽。只在规范允许时改用双栏。
        wide = min(style["width_double_mm"], style.get("max_width_mm", style["width_double_mm"]))
        if wide > style["width_single_mm"]:
            L += [
                "    if marks and nd > max(0, need):",
                "        fig.draw_without_rendering()",
                "        w = ax.get_window_extent().width / len(d['cols'])",
                "        if any(t.get_window_extent().width > 0.9 * w for t in marks):",
                f"            fig.set_figwidth({wide / _MM!r})",
                "            fig.tight_layout()",
            ]
    L += _matrix_row_names(recipe, style["min_font_pt"])
    L += [
        "    fig.draw_without_rendering()",
        "    w = ax.get_window_extent().width / max(1, len(d['cols']))",
        "    h = ax.get_window_extent().height / max(1, len(d['names']))",
        "    if any(t.get_window_extent().width > 0.9 * w or t.get_window_extent().height > h for t in marks):",
        "        for t in marks:",
        "            t.remove()",
    ]
    L += _tail(stem)
    return "\n".join(L[:main_at] + _via_runtime(L[main_at:]))


def _render_relationship(entry, recipe, data_rel, stem, style) -> str:
    if recipe_mod.is_field_recipe(recipe):
        return _render_field(entry, recipe, data_rel, stem, style)
    is_xlsx = _is_xlsx(entry)
    lw = style["line_widths_pt"]
    mid = lw[min(1, len(lw) - 1)]
    logx, logy = recipe.scale in ("log_x", "log_xy"), recipe.scale in ("log_y", "log_xy")
    L = _header(entry, recipe, data_rel, "看两个量的关系", is_xlsx)
    if is_xlsx:
        L.append(f"SHEET = {recipe.sheet!r}")
    large = entry.summary.large is not None
    if large:
        L.append(f"REDUCE = {large_spec(entry.summary, recipe)!r}")
    xlabel = adf.axis_label(recipe.x, entry.summary)
    ylabel = _value_label(recipe, entry.summary)
    if recipe.indexed_pairs and entry.summary.coordinate_labels:
        xlabel, ylabel = entry.summary.coordinate_labels
    L += [
        f"X = {recipe.x!r}",
        f"Y = {recipe.y[0]!r}",
        f"GROUP = {recipe.group!r}",
        f"FACET = {recipe.facet!r}",
        f"XLABEL = {typeset_units(xlabel, entry.summary)!r}",
        f"YLABEL = {typeset_units(ylabel, entry.summary)!r}",
        f"PALETTE = {palette_of(recipe)!r}",
    ]
    reader = _large_reader_expr(entry) if large else _reader_expr(entry, is_xlsx)
    L += ["", "", "def main():"]
    main_at = len(L)
    if recipe.convention == "phasor":
        L += ["    import math", ""]
    L += _read_lines(recipe, reader, sections=entry.summary.sections)
    L += [
        "    d = relationship_data(header, rows, X, Y, GROUP, FACET"
        + (", every_row=True)" if recipe.convention == "analytes" else ")"),
        "    groups, panels = d['groups'], d['panels']",
    ]
    if any(layer.mark == "identity_line" for layer in recipe.layers):
        L.append("    lims = identity_limits(d)")
    if recipe.convention == "phasor":  # 半圆最高到 0.5；观测点更高时纵轴跟着数据走，一个点也不裁掉
        L.append(
            "    top = max([0.6] + [v for p in panels for g in groups for v in relationship_pairs(d, p, g)[1]]) + 0.02"
        )
    L += _rc_lines(style, True)
    L += _panel_axes(recipe, style, _figsize(style, "len(panels)"), relationship=True)
    L += [
        "        for gi, g in enumerate(groups):",
        "            color = PALETTE[gi % len(PALETTE)]",
        "            xs, ys = relationship_pairs(d, p, g)",
    ]
    if recipe.ref_lines:  # 表里现成的常数（偏倚、一致性界限），不是我们算的；名字写在线的右端
        L.insert(main_at - 3, f"REFS = {list(recipe.ref_lines)!r}")
        main_at += 1
    identity = any(layer.mark == "identity_line" for layer in recipe.layers)
    for layer, tag in zip(recipe.layers, _layer_tags(recipe)):
        if layer.mark == "identity_line":
            continue  # 每个分面一条、不分组：在分组循环外面画
        if layer.mark == "points":
            lines = [
                "if ys:",
                f"    ax.scatter(xs, ys, s=9, color=color, linewidths=0, label=make_label({tag!r}, g, p))",
            ]
        else:
            lines = [
                f"seg = fit_segment((xs, ys), {logx!r}, {logy!r})",
                "if seg:",
                f"    ax.plot(*seg, color=color, linestyle={FIT_LINESTYLE!r}, linewidth={mid!r}, label=make_label({tag!r}, g, p))",
            ]
        L += ["            " + ln for ln in lines]
    if identity:
        L += [
            "        ax.plot(",
            f"            lims, lims, color={IDENTITY_COLOR!r}, linestyle={FIT_LINESTYLE!r}, linewidth={lw[0]!r}, zorder=0,",
            "            label=make_label('identity_line', '', p),",
            "        )",
            "        ax.set(xlim=lims, ylim=lims, aspect='equal')",
            "        ax.set_xticks(ax.get_yticks())  # 两轴刻度相同",
            "        ax.set_xlim(*lims)",
        ]
    if recipe.convention == "phasor":  # 单指数寿命都落在这条半圆上；两轴同一个量，等比例
        L += [
            "        arc = [i * math.pi / 180 for i in range(181)]",
            "        ax.plot([0.5 + 0.5 * math.cos(a) for a in arc], [0.5 * math.sin(a) for a in arc],",
            f"                color='0.5', linewidth={lw[0]!r}, zorder=0, label='_semicircle')",
            "        ax.set(xlim=(-0.02, 1.02), ylim=(0, top), aspect='equal')",
        ]
    if recipe.ref_lines:
        L += [
            "        for i, name in enumerate(REFS):",
            "            v = constant_value(header, rows, name)",
            f"            ax.axhline(v, color='0.35', linewidth={lw[0]!r}, linestyle='--' if i else '-', zorder=0,",
            "                       label=make_label('ref_line', name, p))",
            "            ax.text(1.02, v, name, transform=ax.get_yaxis_transform(), va='center', color='0.35',",
            f"                    fontsize={style['min_font_pt']!r})",
        ]
    L += [
        "        ax.set_xlabel(XLABEL)",
        "        if FACET:",
        "            ax.set_title(p)",
        *_panel_ylabel(recipe),
    ]
    if logx:
        L.append('        ax.set_xscale("log")')
    if logy:
        L.append('        ax.set_yscale("log")')
    L += _group_legend(style)
    L += _fit_panels(
        recipe,
        style,
        "[v for k, (_, ys) in d['pairs'].items() if k[0] == p for v in ys]",
        _footer(recipe, style),
    )
    L += _tail(stem)
    return "\n".join(L[:main_at] + _via_runtime(L[main_at:]))


# --------------------------------------------------------------------------- distribution
def _render_distribution(entry, recipe, data_rel, stem, style) -> str:
    marks = {layer.mark for layer in recipe.layers}
    if not marks & VALUE_ON_X:  # 值在纵轴：与 comparison 同一套布局（类别 x 可选）
        return _render_comparison(entry, recipe, data_rel, stem, style)
    is_xlsx = _is_xlsx(entry)
    lw = style["line_widths_pt"]
    thin, thick = lw[0], lw[-1]
    density_units = "density" in marks
    ylabel = (
        "cumulative proportion"
        if "ecdf" in marks
        else ("density" if "density" in marks else "count")
    )
    L = _header(entry, recipe, data_rel, "看分布", is_xlsx)
    if is_xlsx:
        L.append(f"SHEET = {recipe.sheet!r}")
    L += [
        f"Y = {recipe.y[0]!r}",
        f"GROUP = {recipe.group!r}",
        f"FACET = {recipe.facet!r}",
        f"XLABEL = {typeset_units((_value_label(recipe, entry.summary) if recipe.stack else recipe_mod.field_value_label(recipe.y[0], entry.summary)), entry.summary)!r}",
        f"YLABEL = {typeset_units(ylabel, entry.summary)!r}",
        f"PALETTE = {palette_of(recipe)!r}",
    ]
    reader = _reader_expr(entry, is_xlsx)
    L += ["", "", "def main():"]
    main_at = len(L)
    L += _read_lines(recipe, reader, sections=entry.summary.sections)
    L += [
        "    d = comparison_data(header, rows, None, Y, GROUP, FACET, 'as_given')",
        "    groups, panels = d['groups'], d['panels']",
    ]
    if "hist" in marks:
        L += ["    edges = hist_edges(all_values(d))", "    width = edges[1] - edges[0]"]
    L += _rc_lines(style, True)
    L += [
        f"    fig, axes = plt.subplots(1, len(panels), sharex=True, sharey=True, figsize={_figsize(style, 'len(panels)')}, squeeze=False)",
        "    for pi, (p, ax) in enumerate(zip(panels, axes[0])):",
        "        for gi, g in enumerate(groups):",
        "            color = PALETTE[gi % len(PALETTE)]",
        "            vals = pooled_values(d, p, g)",
        "            if not vals:",
        "                continue",
    ]
    for layer, tag in zip(recipe.layers, _layer_tags(recipe)):
        m = layer.mark
        lab = f"make_label({tag!r}, g, p)"
        if m == "hist":
            lines = [
                "counts = hist_counts(vals, edges)",
                f"heights = hist_heights(counts, len(vals), width, {density_units!r})",
                "ax.bar(",
                "    edges[:-1], heights, width=width, align='edge', color=color, alpha=0.45,",
                f"    edgecolor=color, linewidth={thin!r}, label={lab},",
                ")",
            ]
        elif m == "density":
            lines = [
                "grid, dens = density_curve(vals)",
                f"ax.plot(grid, dens, color=color, linewidth={thick!r}, label={lab})",
            ]
        else:
            lines = [
                "xs, ys = ecdf_xy(vals)",
                f"ax.step(xs, ys, where='post', color=color, linewidth={thick!r}, label={lab})",
            ]
        L += ["            " + ln for ln in lines]
    L += [
        "        ax.set_xlabel(XLABEL)",
        "        if FACET:",
        "            ax.set_title(p)",
        "        if pi == 0:",
        "            ax.set_ylabel(YLABEL)",
    ]
    L += _group_legend(style)
    L += _footer(recipe, style)
    L += _tail(stem)
    return "\n".join(L[:main_at] + _via_runtime(L[main_at:]))


def _merged_reader_expr(merge) -> str:
    """合画：每一份各按自己的读法（分隔符 / 表头行 / 单位行 / 编码 / 工作表）读，再经公共模块的 `merge_tables` 拼成一张表。"""
    parts = [
        "            "
        + _reader_expr(s.entry, _entry_is_xlsx(s.entry), f"DATAS[{i}]", f"SHEETS[{i}]")
        + ","
        for i, s in enumerate(merge.sources)
    ]
    return (
        "merge_tables(\n        [\n"
        + "\n".join(parts)
        + "\n        ],\n        LABELS,\n        FILE_COLUMN,\n    )"
    )


_LABEL_UNIT = re.compile(r"([(（\[【])([^()（）\[\]【】]+)([)）\]】])\s*$")
_UNIT_EXPONENT = re.compile(r"(?<=[A-Za-zµμΩ])\^?\{?([-−–]?\d)\}?(?![\d.])")
_TWO_THETA = re.compile(r"^2[\s_-]*theta\b", re.I)


def _typeset_header(label, summary):
    """只在原书明确标出的上、下标内转写数字和符号。用户输入的正文不会进数学表达式。"""
    fields = getattr(summary, "label_scripts", None)
    if not fields or "$" in label or "\\" in label:
        return label
    # 另一列的原名可能恰好以这个名字加括号开头，不能把格式粘过去。
    if label in summary.columns:
        spans = fields.get(label)
    else:
        matches = [
            spans
            for name, spans in fields.items()
            if label.startswith(name + " (") and label.endswith(")")
        ]
        spans = matches[0] if len(matches) == 1 else None
    return _script_spans(label, spans)


def series_label(column, name, summary):
    """短名只借本列明确标过的上、下标。查列和验证仍按完整名字。"""
    signal = conventions.signal_of(column)
    if not signal or signal[2] != name:
        return typeset_units(name, summary)
    offset = len(column) - len(name)
    spans = []
    for i, j, style in summary.label_scripts.get(column, ()):
        if i < offset:
            continue
        # 物料名里下标末尾带到了连接下一段的连字符（如 SiO2-Polymer）。
        # 保留连字符在基线；上标的正负电荷和末尾的符号不改。
        if (
            style == "subscript"
            and re.fullmatch(r"[0-9]+-", column[i:j])
            and column[j : j + 1].isalpha()
        ):
            j -= 1
        spans.append((i - offset, j - offset, style))
    return _script_spans(name, spans)


def _script_spans(label, spans):
    if not spans or "$" in label or "\\" in label:
        return label

    def formula(parts):
        return "$" + "".join(op + "{" + text + "}" for op, text in parts) + "$"

    out = []
    parts = []
    current = 0
    for start, stop, style in spans:
        value = label[start:stop].replace("−", "-")
        if (
            len(value) > 8
            or not re.fullmatch(r"[+-]?\d+(?:\.\d+)?[+-]?|[+-]", value, re.ASCII)
            or style not in ("superscript", "subscript")
        ):
            return label
        operator = "^" if style == "superscript" else "_"
        if current != start:
            if parts:
                out.append(formula(parts))
                parts = []
            out.append(label[current:start])
        if parts and parts[-1][0] == operator:
            parts[-1] = (operator, parts[-1][1] + value)
        elif len(parts) < 2:
            parts.append((operator, value))
        else:
            return label
        current = stop
    if parts:
        out.append(formula(parts))
    return "".join(out) + label[current:]


def typeset_units(label: str, summary=None) -> str:
    """轴标题里的单位指数排成上标（`cm^-1`、`mA cm-2` → mathtext `cm$^{-1}$`，与改图约定的写法相同；常用字体没有 `⁻` 这个字），`2Theta` 写成 `2θ`。
    识别末尾括号中明确的单位，也保留 Excel 明写的数值上、下标。已有 `$` 的不动。"""
    if "$" in label:
        return label
    label = _TWO_THETA.sub("2θ", _typeset_header(label, summary))
    m = _LABEL_UNIT.search(label)
    plain = re.sub(r"[\^{}]", "", m[2]).replace("−", "-").replace("–", "-") if m else ""
    if not m or "$" in m[2] or not adf._unit_cell(plain.strip()):
        return label
    unit = _UNIT_EXPONENT.sub(lambda k: "$^{" + re.sub("[−–]", "-", k[1]) + "}$", m[2])
    return f"{label[: m.start()]}{m[1]}{unit}{m[3]}"


def _shared_label(ys, summary) -> str:
    """几个数值列共用一根值轴时的轴标题：共同的量名（带共同单位）；没有共同量名 = 空——轴标题不能只写一个单位（#2944），
    单位仍用来判几列能否同轴（`shared_row_unit`，#2766），没有标题的数值轴由 `axis-label-missing` 预检提醒补。"""
    if summary.region and summary.header_layers and (shared := conventions.same_leaf(ys)):
        if conventions.subjects(shared[1]):
            return _with_units(ys, *shared, summary)[0]
    return adf.shared_axis_label(ys) or ""


def _legend_names(ys, summary, ylabel) -> list[str]:
    """轴标题留空（只有共同单位、没有共同量名，#2944）而单位行写着共同单位时，图例名补上单位（`anatase (%)`），单位不丢；
    轴标题已写「量名 (单位)」或没有单位行的共同单位 → 列名原样。"""
    if not ylabel and adf.shared_row_unit(ys, summary):
        return [adf.axis_label(y, summary) for y in ys]
    return list(ys)


def _with_units(ys, title, names, summary) -> tuple[str, list[str]]:
    """图例缩成短名之后，列名之外带来的单位（单位行、百分数）不能跟着丢：每条都是同一个就写进轴标题，否则逐条留在图例里。"""
    units = [adf.axis_label(y, summary).removeprefix(y) for y in ys]
    units = [u if u.startswith(" (") else "" for u in units]
    if len(set(units)) == 1:
        return title + units[0], names
    return title, [n + u for n, u in zip(names, units)]


def _value_label(recipe, summary) -> str:
    """单个数值列的轴标题；「把几列当分组」时值列是合成的（`value`），单位取这几列在单位行里共同的那一个。"""
    # 每两列是一组 x / y：值列是合成的。几个纵轴列去掉重复序号后同名（`stress_MPa_1..3` → `stress_MPa`）就按它写，否则按多条纵轴那一套；
    # 列名里没写单位、单位写在单位行里（几列共同的那一个）→ 补上，不丢（Codex #2843）
    if recipe.stack and getattr(summary, "section_details", ()):
        if summary.sections in ("panels", "normalized", "captioned", "sample_columns", "visits"):
            return summary.section_details[0]
        if summary.sections in ("rows", "factors", "biological"):
            quantities = {c.rpartition(adf.LAYER_SEP)[0] for c in recipe.stack}
            if len(quantities) == 1 and quantities.issubset(summary.section_details):
                return next(iter(quantities))
    if recipe.stack and (layered := conventions.common_leaf(recipe.stack)) is not None:
        # 两层表头的下层就是量名；下层没写单位、单位写在单位行里（几列共同的那一个）→ 补上
        unit = adf.unit_key(layered) is None and not adf._NAME_BRACKET.search(layered)
        unit = adf.shared_row_unit(recipe.stack, summary) if unit else None
        return f"{layered} ({unit})" if unit else adf.axis_label(layered, None)
    if recipe.stack_xs:
        stem = recipe_mod.stack_x_name(recipe.stack, summary)
        if stem == "x":
            return _shared_label(recipe.stack, summary)
        named = adf.unit_key(stem) is not None or adf._NAME_BRACKET.search(stem)
        unit = None if named else adf.shared_row_unit(recipe.stack, summary)
        return f"{stem} ({unit})" if unit else adf.axis_label(stem)
    if recipe.stack_err:  # 几个系列各带误差列：共同的量名写成轴标题；没有就留空，不写合成的 `value`
        return _shared_label(recipe.stack, summary)
    if (
        recipe.stack_factors and recipe.stack_x is not None
    ):  # 同一个量的两个条件：量名就是两列共同的那一截
        found = conventions.condition_levels(recipe.stack)
        if not found or not found[1]:  # 没有共同的量名：轴标题不能只写一个单位（#2944）
            return ""
        label = adf.axis_label(found[1])
        if label != found[1] or adf._NAME_BRACKET.search(label):  # 量名自己写着单位
            return label
        # 单位写在单位行里（两列共同的那一个）或格子里的百分号：跟着量名走
        unit = adf.shared_row_unit(recipe.stack, summary)
        columns = [summary.per_column[c] for c in recipe.stack]
        if not unit and all(s.numeric and s.percent_numeric == s.numeric for s in columns):
            unit = "%"
        return f"{label} ({unit})" if unit and "%" not in label else label
    if recipe.stack and adf.unit_key(recipe.y[0]) is None:
        unit = adf.shared_row_unit(recipe.stack, summary)
        if unit:
            return f"{recipe.y[0]} ({unit})"
        if (
            recipe.y[0] == recipe_mod.STACK_VALUE
        ):  # 合成的名字不写到图上：有共同量名就写量名，没有就留空
            return _shared_label(recipe.stack, summary)
    return adf.axis_label(recipe.y[0], summary)


def _filled(expr: str, summary, prefix: str = "") -> str:
    """组名只写在每组第一行（`fill_down`）、附着汇总行（`stat_column`）的表才多包一层；其余逐字不变。"""
    if summary.frequency:
        return f"{prefix}frequency_table({expr}, {summary.frequency!r}, True)"
    if summary.indexed_traces:
        return f"{prefix}channel_table({expr}, {summary.columns!r})"
    if summary.clock_mode:
        return f"{prefix}clock_table({expr}, {summary.clock_mode!r})"
    fill = summary.fill_down
    if summary.stat_column is not None:
        return f"{prefix}drop_stat_rows({expr}, {summary.stat_column!r})"
    keep = f", {list(summary.fill_blank)!r}" if summary.fill_blank else ""
    return f"{prefix}fill_groups({expr}, {list(fill)!r}{keep})" if fill else expr


def _xlsx_reader_expr(entry, data: str, sheet: str, prefix: str = "") -> str:
    """XLSX 读表那一句（`prefix`：调用方经模块名调用时的前缀，见 `_reader_expr`）。"""
    return _filled(prefix + _xlsx_table_expr(entry, data, sheet), entry.summary, prefix)


def _layers_literal(s) -> str:
    """几层表头的读法写进脚本的字面量：列名与删掉的列，外加生成时各层表头的原文（重读时逐格核对）；
    多通道 / 编号横轴的表再带上读法名与首列下标，脚本重跑同一识别。"""
    depth, names, drop = s.header_layers
    items = [repr(depth), repr(list(names)), repr(list(drop))]
    kind = "channels" if s.trace_pairs else "numbered" if s.numbered_axes else None
    if s.header_cells is not None:
        items.append(repr(s.header_cells))
        if kind:
            bounds = adf.region_bounds(s.region) if s.region else None
            items += [repr(kind), repr(bounds[0] if bounds else 0)]
    return f"({', '.join(items)})"


def _xlsx_table_expr(entry, data: str, sheet: str) -> str:
    """摘要记了「跳过标题行、表头在第几行」才多写这一项，其余（常态）与此前逐字相同。"""
    if entry.summary.sections:
        details = f", {entry.summary.section_details!r}" if entry.summary.section_details else ""
        area = f", region={entry.summary.region!r}" if entry.summary.region else ""
        columns = f", columns={tuple(entry.summary.columns)!r}"
        return f"read_sections_xlsx({data}, {sheet}, {entry.summary.sections!r}{details}{area}{columns})"
    if entry.summary.spatial_grid:
        return f"read_spatial_xlsx({data}, {sheet})"
    row = entry.summary.header_row
    region = entry.summary.region
    guard = entry.summary.region_guard
    guard = f", {guard!r}" if guard else ""
    if (
        entry.summary.header_layers is not None
    ):  # 几层表头 / 分隔列（ADR 0246）：只在这种表上多写，其余逐字不变
        layers = _layers_literal(entry.summary)
        tail = f", {region!r}" if region is not None else ""
        return f"read_xlsx({data}, {sheet}, {row!r}, False, {layers}{tail}{guard})"
    if region is not None:  # 只读工作表里的一块（ADR 0247 P1）：同理，只在这种表上多写
        units = bool(entry.summary.units_row)
        return f"read_xlsx({data}, {sheet}, {row!r}, {units!r}, None, {region!r}{guard})"
    if entry.summary.units_row:  # 同理：只在认出单位行时才多写
        return f"read_xlsx({data}, {sheet}, {row!r}, True)"
    return f"read_xlsx({data}, {sheet})" if row is None else f"read_xlsx({data}, {sheet}, {row!r})"


def _reader_expr(
    entry,
    is_xlsx: bool,
    data: str = "DATA",
    sheet: str = "SHEET",
    *,
    prefix: str = "",
    raw: str | None = None,
) -> str:
    """脚本里读表那一句。文本表格的读法（编码 + 分隔符 + 显式表头行）取自摘要（`read_text_table` 嗅探 / 调用方指定的结果），以字面量写进脚本——
    脚本不嗅探；Tavotto 算期望值读表用的是同一组参数（同一个 `table_from_text`），所以脚本读出来的和预览 / 资格判定读出来的是同一张表。
    老读法（首行表头、按后缀分隔）写成 `read_delimited(DATA, ',')`，与此前生成的脚本逐字相同。
    `prefix` / `raw` 只给「模块别名 + 字符串路径」的调用方（整理 agent 的 `read_with`）：嵌套的运行时函数名前缀、取原始字节的表达式；不给 = 生成脚本的写法。"""
    merge = _merge_of(entry)
    if merge is not None:
        return _merged_reader_expr(merge)
    if is_xlsx:
        return _xlsx_reader_expr(entry, data, sheet)
    return _filled(_text_table_expr(entry, data, prefix, raw), entry.summary, prefix)


def _text_table_expr(entry, data: str, prefix: str, raw: str | None) -> str:
    s = entry.summary
    delim = s.delimiter or ("\t" if entry.path.lower().endswith((".tsv", ".tab")) else ",")
    args = [repr(delim)] + ([repr(s.header_row)] if s.header_row is not None else [])
    if (
        s.header_layers is not None or s.region is not None
    ):  # 按格子读（ADR 0247）：同理，只在这种表上才写
        text = f"{raw or f'{data}.read_bytes()'}.decode({(adf.script_codec(s.encoding) or 'utf-8-sig')!r})"
        layers = "None" if s.header_layers is None else _layers_literal(s)
        guard = f", {s.region_guard!r}" if s.region_guard else ""
        return (
            f"{prefix}read_grid({text}, {delim!r}, {s.header_row!r}, {bool(s.units_row)!r}, "
            f"{layers}, {s.region!r}{guard})"
        )
    if s.units_row:  # 只在嗅探到单位行时多写这一项：其余脚本逐字不变
        args = [*args[:1], repr(s.header_row), "True"]
    if s.no_header:  # 同上：只在嗅探到没有表头行时才多写
        args = [args[0], repr(s.header_row), "False", "True"]
    codec = adf.script_codec(s.encoding)
    raw = raw or f"{data}.read_bytes()"
    if entry.path.lower().endswith(adf.XVG_SUFFIXES):
        # `.xvg`：列名在 `@` 指令里，先经运行时函数 `xvg_text` 改写成带表头行的制表符文本（父进程读表是同一个函数），再按嗅探出的读法读
        text = f"{raw}.decode({(codec or 'utf-8-sig')!r})"
        return f"{prefix}table_from_text({prefix}xvg_text({text}), {', '.join(args)})[:2]"
    if entry.path.lower().endswith(adf.JSONL_SUFFIXES):
        # `.jsonl` / `.ndjson`：只认 UTF-8（可带 BOM）；先经运行时函数 `jsonl_text` 改写成带表头行的 CSV 文本（父进程读表是同一个函数），读法固定为逗号、表头第 1 行
        text = f"{prefix}jsonl_text({raw}.decode('utf-8-sig'))"
        return f"{prefix}table_from_text({text}, ',')[:2]"
    if codec is not None:
        # 非 UTF-8（GB18030 / 有 BOM 的 UTF-16）：编码由父进程定下、以字面量写进脚本，脚本不探测。字节原样 `decode`（不经平台换行转换），
        # 再交给公共模块里同一个 `table_from_text`——与父进程读出的是同一张表；公共模块不变（哈希不换）。
        return f"{prefix}table_from_text({raw}.decode({codec!r}), {', '.join(args)})[:2]"
    return f"{prefix}read_delimited({data}, {', '.join(args)})"


def _group_legend(style) -> list[str]:
    return [
        "    if GROUP:",
        "        axes[0][0].legend(",
        "            handles=[Patch(facecolor=PALETTE[i % len(PALETTE)], label=name) for i, name in enumerate(groups)],",
        f"            frameon={bool(style['legend_frame'])!r},",
        "        )",
    ]


def _tail(stem: str) -> list[str]:
    return [
        f"    fig.savefig(Path(__file__).resolve().parent / {stem + '.pdf'!r})",
        "",
        "",
        'if __name__ == "__main__":',
        "    main()",
        "",
    ]


# --------------------------------------------------------------------------- composition
def _composition_label(parts, summary) -> str:
    """构成图的纵轴标题：几列共同的量名 / 单位（同 `_shared_label`）；没有共同量名 = 空（不再只写 `(%)`，#2944）。"""
    return _shared_label(parts, summary)


def _render_share(entry, recipe, data_rel, stem, style) -> str:
    """占比图（`whole` / `one_whole`，ADR 0178 修订 2026-12-15）：各段换算成百分比后叠成 100% 的柱；图例按段上色，纵轴标题「计数列名 (%)」/「整体列名 (%)」。"""
    is_xlsx = _is_xlsx(entry)
    lw = style["line_widths_pt"]
    L = _header(entry, recipe, data_rel, "看各部分占整体的比例", is_xlsx)
    if is_xlsx:
        L.append(f"SHEET = {recipe.sheet!r}")
    L += [
        f"X = {recipe.x!r}",
        f"Y = {recipe.y[0]!r}",
        f"WHOLE = {recipe.whole!r}",
        f"ONE_WHOLE = {recipe.one_whole!r}",
        f"XLABEL = {typeset_units(('' if recipe.one_whole else adf.axis_label(recipe.x, entry.summary)), entry.summary)!r}",
        # 纵轴是「占整体的百分比」：一根柱时整体就是计数列的合计，用计数列名；部分 + 整体时用整体列名
        f"YLABEL = {typeset_units((recipe.whole or recipe.y[0]) + ' (%)', entry.summary)!r}",
        f"PALETTE = {palette_of(recipe)!r}",
    ]
    L += ["", "", "def main():"]
    main_at = len(L)
    L += _read_lines(recipe, _reader_expr(entry, is_xlsx))
    L += [
        "    d = share_data(header, rows, X, Y, WHOLE, ONE_WHOLE)",
        "    segs = d['order']",
        "    bars = composition_bars(d, segs, True)",
    ]
    L += _rc_lines(style, False)
    L += [
        f"    fig, ax = plt.subplots(figsize={_figsize(style, '1')})",
        "    for j, seg in enumerate(segs):",
        "        xs, bottoms, heights, width = bars[seg]",
        "        drawn = ax.bar(",
        "            xs, heights, width, bottom=bottoms, color=PALETTE[j % len(PALETTE)],",
        f"            edgecolor='white', linewidth={lw[0]!r}, label=make_label('stacked_bar', seg),",
        "        )",
        "        for bar, h in zip(drawn, heights):",
        "            bar.set_height(h)",
        "    ax.set_xticks(range(len(d['cats'])))",
        "    ax.set_xticklabels(d['cats'])",
        "    ax.set_xlabel(XLABEL)",
        "    ax.set_ylabel(YLABEL)",
        "    ax.set_ylim(0, 100)",
        "    if ONE_WHOLE:",
        "        ax.set_xlim(-1.0, 1.0)  # 只有一根柱：不让它撑满整个横轴",
        "    ax.legend(",
        "        handles=[Patch(facecolor=PALETTE[j % len(PALETTE)], label=seg) for j, seg in enumerate(segs)],",
        f"        frameon={bool(style['legend_frame'])!r},",
        "    )",
    ]
    L += _footer(recipe, style)
    L += _tail(stem)
    return "\n".join(L[:main_at] + _via_runtime(L[main_at:]))


def _render_composition(entry, recipe, data_rel, stem, style) -> str:
    """构成图：横轴每个类别一根柱，各部分按列的顺序叠起来（`stacked_bar`）或并排（`bar`）；图例按部分上色。"""
    if recipe.whole is not None or recipe.one_whole:
        return _render_share(entry, recipe, data_rel, stem, style)
    is_xlsx = _is_xlsx(entry)
    lw = style["line_widths_pt"]
    mark = recipe.layers[0].mark
    L = _header(entry, recipe, data_rel, "看整体由哪几部分组成", is_xlsx)
    ylabel = _composition_label(recipe.y, entry.summary)
    if entry.summary.frequency:
        ylabel = "Records (%)"
    part_names = _legend_names(recipe.y, entry.summary, ylabel)
    if entry.summary.frequency and entry.summary.frequency[0] == "codes":
        part_names = [p.removesuffix(" (%)") for p in recipe.y]
    if is_xlsx:
        L.append(f"SHEET = {recipe.sheet!r}")
    L += [
        f"X = {recipe.x!r}",
        f"PARTS = {list(recipe.y)!r}",
        *([f"PART_NAMES = {part_names!r}"] if part_names != list(recipe.y) else []),
        *([f"TOTAL_ERR = {recipe.total_err!r}"] if recipe.total_err is not None else []),
        f"XLABEL = {typeset_units(adf.axis_label(recipe.x, entry.summary), entry.summary)!r}",
        f"YLABEL = {typeset_units(ylabel, entry.summary)!r}",
        f"PALETTE = {palette_of(recipe)!r}",
    ]
    legend_src = "PART_NAMES" if part_names != list(recipe.y) else "PARTS"
    if entry.summary.frequency and entry.summary.frequency[0] == "cross":
        legend_src = "[header[header.index(part)].option for part in PARTS]"
    L += ["", "", "def main():"]
    main_at = len(L)
    L += _read_lines(recipe, _reader_expr(entry, is_xlsx))
    L += [
        "    d = composition_data(header, rows, X, PARTS)",
        f"    bars = composition_bars(d, PARTS, {mark == 'stacked_bar'!r})",
    ]
    L += _rc_lines(style, False)
    L += [
        f"    fig, ax = plt.subplots(figsize={_figsize(style, '1')})",
        "    for j, part in enumerate(PARTS):",
        "        xs, bottoms, heights, width = bars[part]",
        "        drawn = ax.bar(",
        "            xs, heights, width, bottom=bottoms, color=PALETTE[j % len(PALETTE)],",
        f"            edgecolor='white', linewidth={lw[0]!r}, label=make_label({mark!r}, part),",
        "        )",
        "        # 柱高按表里的数原样设：matplotlib 按这一组第一根柱的底换算高度，叠在上面的段会差在最后一位",
        "        for bar, h in zip(drawn, heights):",
        "            bar.set_height(h)",
        *(
            [
                "    # 顶上的误差线：表里给的各部分合计的误差",
                "    tops = [sum(col) for col in zip(*(d['parts'][p] for p in PARTS))]",
                "    errs = composition_data(header, rows, X, [TOTAL_ERR])['parts'][TOTAL_ERR]",
                "    ax.errorbar(range(len(tops)), tops, yerr=errs, fmt='none', ecolor='black',",
                f"                elinewidth={lw[min(1, len(lw) - 1)]!r}, capsize=2, capthick={lw[min(1, len(lw) - 1)]!r}, label='_total_err')",
            ]
            if recipe.total_err is not None
            else []
        ),
        "    ax.set_xticks(range(len(d['cats'])))",
        "    ax.set_xticklabels(d['cats'])",
        "    ax.set_xlabel(XLABEL)",
        "    ax.set_ylabel(YLABEL)",
        "    ax.legend(",
        f"        handles=[Patch(facecolor=PALETTE[j % len(PALETTE)], label=name) for j, name in enumerate({legend_src})],",
        f"        frameon={bool(style['legend_frame'])!r},",
        "    )",
    ]
    L += _footer(recipe, style)
    L += _tail(stem)
    return "\n".join(L[:main_at] + _via_runtime(L[main_at:]))


def _render_paired(entry, recipe, data_rel, stem, style) -> str:
    """配对：横轴是两个条件，每个对象一条灰色连线连起它的两个值，原始点叠在上面，每个条件一条均值短线。"""
    is_xlsx = _is_xlsx(entry)
    lw = style["line_widths_pt"]
    thin, thick = lw[0], lw[-1]
    L = _header(entry, recipe, data_rel, "前后 / 配对比较", is_xlsx)
    if is_xlsx:
        L.append(f"SHEET = {recipe.sheet!r}")
    L += [
        f"X = {recipe.x!r}",
        f"Y = {recipe.y[0]!r}",
        f"UNIT = {recipe.unit!r}",
        f"XLABEL = {typeset_units(adf.axis_label(recipe.x, entry.summary), entry.summary)!r}",
        f"YLABEL = {typeset_units(_value_label(recipe, entry.summary), entry.summary)!r}",
        f"PALETTE = {palette_of(recipe)!r}",
    ]
    L += ["", "", "def main():"]
    main_at = len(L)
    L += _read_lines(recipe, _reader_expr(entry, is_xlsx))
    L += ["    d = paired_data(header, rows, X, Y, UNIT)", "    levels = d['levels']"]
    L += _rc_lines(style, False)
    L += [f"    fig, ax = plt.subplots(figsize={_figsize(style, '1')})"]
    for layer, tag in zip(recipe.layers, _layer_tags(recipe)):
        if layer.mark == "paired_lines":
            L += [
                "    for u, xs, ys in paired_segments(d):",
                f"        ax.plot(xs, ys, color='0.65', linewidth={thin!r}, zorder=1, label=make_label({tag!r}, u))",
            ]
        elif layer.mark == "points":
            L += [
                "    xs, ys = paired_points(d)",
                "    if ys:",
                f"        ax.scatter(xs, ys, s=14, color=PALETTE[0], edgecolors='white', linewidths={min(lw)!r}, zorder=3, label=make_label({tag!r}))",
            ]
        elif layer.mark == "hline_summary":
            L += [
                f"    xs, ys = comparison_hlines(paired_cells(d), 0, 1, {layer.summary!r})",
                "    if ys:",
                f"        ax.plot(xs, ys, color='#333333', linewidth={thick!r}, zorder=4, label=make_label({tag!r}))",
            ]
    L += [
        "    ax.set_xticks(range(len(levels)))",
        "    ax.set_xticklabels(levels)",
        "    ax.set_xlim(-0.5, len(levels) - 0.5)",
        "    ax.set_xlabel(XLABEL)",
        "    ax.set_ylabel(YLABEL)",
    ]
    L += _footer(recipe, style)
    L += _tail(stem)
    return "\n".join(L[:main_at] + _via_runtime(L[main_at:]))


def _render_special(entry, recipe, data_rel, stem, style) -> str:
    return special_mod.render(entry, recipe, data_rel, stem, style, tpl=sys.modules[__name__])


def _render_interval(entry, recipe, data_rel, stem, style) -> str:
    """森林图：每行一个对象，名字在左、按表里的先后从上到下；横线是给出的置信区间、点是估计值，虚线是「没有效应」（`recipe.convention`）。
    比值用对数轴：0.5 与 2 离 1 一样远。区间不是我们算的，也不排序。"""
    is_xlsx = _is_xlsx(entry)
    lw = style["line_widths_pt"]
    L = _header(entry, recipe, data_rel, "森林图", is_xlsx)
    if is_xlsx:
        L.append(f"SHEET = {recipe.sheet!r}")
    L += [
        f"X = {recipe.x!r}",
        f"Y = {list(recipe.y)!r}  # 估计值、下限、上限",
        f"XLABEL = {typeset_units(adf.axis_label(recipe.y[0], entry.summary), entry.summary)!r}",
        f"PALETTE = {palette_of(recipe)!r}",
        "",
        "",
        "def main():",
    ]
    main_at = len(L)
    if recipe.convention == "null_one":
        L += ["    from matplotlib.ticker import MaxNLocator, NullLocator, ScalarFormatter", ""]
    L += _read_lines(recipe, _reader_expr(entry, is_xlsx))
    L += ["    d = interval_data(header, rows, X, Y)", "    n = len(d['names'])"]
    L += _rc_lines(style, False)
    L += [
        f"    w, h = {_figsize(style, '1')}",
        "    fig, ax = plt.subplots(figsize=(w, max(h, 0.6 + 0.2 * n)))",
    ]
    null = {"null_zero": 0, "null_one": 1}.get(recipe.convention)
    if null is not None:
        L += [
            f"    ax.axvline({null}, color='0.5', linewidth={lw[0]!r}, linestyle='--', zorder=1, label='_null')",
        ]
    for layer, tag in zip(recipe.layers, _layer_tags(recipe)):
        if layer.mark == "errorbar":
            L += [
                f"    ax.plot(d['seg_x'], d['seg_y'], color=PALETTE[0], linewidth={lw[min(1, len(lw) - 1)]!r}, marker='|',",
                f"            markersize=5, zorder=2, label=make_label({tag!r}))",
            ]
        else:
            L += [
                "    ax.scatter(d['est'], d['pos'], s=20, marker='s', color=PALETTE[0], linewidths=0, zorder=3,",
                f"               label=make_label({tag!r}))",
            ]
    if recipe.convention == "null_one":
        L += [
            "    ax.set_xscale('log')",
            "    lo, hi = ax.get_xlim()",
            "    ticks = [m * 10.0**k for k in range(-6, 7) for m in (1, 2, 5) if lo <= m * 10.0**k <= hi]",
            "    if len(ticks) >= 3:",
            "        ax.set_xticks(ticks)",
            "    else:",
            "        ax.xaxis.set_major_locator(MaxNLocator(5))",
            "    ax.xaxis.set_major_formatter(ScalarFormatter())",
            "    ax.xaxis.set_minor_locator(NullLocator())",
        ]
    L += [
        "    ax.set_yticks(d['pos'])",
        "    ax.set_yticklabels(d['names'])",
        "    ax.tick_params(axis='y', length=0)",
        "    ax.set_ylim(n - 0.5, -0.5)  # 第一行在最上面",
        "    ax.set_xlabel(XLABEL)",
    ]
    L += _footer(recipe, style)
    L += _tail(stem)
    return "\n".join(L[:main_at] + _via_runtime(L[main_at:]))


RENDERERS = {
    "comparison": _render_comparison,
    "trend": _render_trend,
    "relationship": _render_relationship,
    "distribution": _render_distribution,
    "composition": _render_composition,
    "paired": _render_paired,
    "matrix": _render_matrix,
    "interval": _render_interval,
    "special": _render_special,
}
if set(RENDERERS) != set(
    recipe_mod.RENDERABLE
):  # 两张表必须逐项相同：声明能画的就得真有模板，反之亦然
    raise RuntimeError("ai_data_recipe.RENDERABLE 与 ai_data_template.RENDERERS 不一致")


@dataclass(frozen=True)
class Rendered:
    """一次渲染的产物：脚本文本 + 它 import 的公共模块（文件名与字节，对所有图逐字节相同）。落盘是调用方的事（下一个 PR）：
    两个文件都只新建；公共模块已存在且字节相同就复用，存在但字节不同按损坏报错、不覆盖。"""

    script: str
    runtime_name: str
    runtime: bytes


def render_recipe_script(
    entry: adf.TableEntry,
    recipe: recipe_mod.FigureRecipe,
    *,
    data_rel: str,
    stem: str,
    style: dict | None = None,
    fits: list[dict] | None = None,
) -> Rendered:
    """配方 → 短脚本 + 公共模块。`entry` 是配方指的那张表（来自 `profile_folder`，不带行数据：脚本运行时自己读文件）；
    `data_rel` 是数据文件相对**脚本所在目录**的 POSIX 路径（调用方保证不出数据文件夹）；`stem` 决定输出 `<stem>.pdf`；
    `style` 缺省取 `profiles.load()` 的默认出版规范。调用方须先 `validate_recipe`；对不认识的组合抛 `TemplateError`。
    脚本里数据文字只以 `repr()` 字面量出现；公共模块不含任何数据。`fits`（可选，`fit_report` 的结果）：生成那一刻的拟合线系数，
    写成来源注释下面的一行注释（不给 / 为空时脚本逐字不变）。"""
    events = recipe.convention == "kaplan_meier"
    if not events:
        _check(entry, recipe)
    elif recipe.table != entry.path or recipe.sheet != entry.sheet:
        raise TemplateError("template_recipe_mismatch", "table")
    if style is None:
        style = style_from_profile()
    name, data = runtime_module()
    if recipe.stack_xs:  # 每两列是一组 x / y：横轴是转换后合成的那一列（原表里没有），渲染读它的类型 / 单位时给出合成后的摘要
        view = recipe_mod.stack_view(
            entry.summary, recipe.stack, None, recipe.stack_labels, recipe.stack_xs
        )
        entry = replace(
            entry,
            summary=replace(
                entry.summary,
                per_column={**entry.summary.per_column, recipe.x: view.per_column[recipe.x]},
                col_units=view.col_units,
            ),
        )
    renderer = _render_events if events else RENDERERS[recipe.family]
    script = renderer(entry, recipe, data_rel, stem, style)
    if fits:  # 拟合线的系数写在来源注释下面一行（`fit_report` 给的；内容是 ASCII JSON，不会把数据里的文字带出注释）
        lines = script.split("\n")
        at = next(i for i, ln in enumerate(lines) if ln.startswith(SOURCE_COMMENT_PREFIX))
        lines.insert(at + 1, fit_comment(fits))
        script = "\n".join(lines)
    return Rendered(script, name, data)


# =========================================================================== 期望数据指纹（父进程；与脚本同一批函数）
@dataclass(frozen=True)
class LayerCoverage:
    index: int
    mark: str
    checked: bool
    reason: str  # checked=False 时：为什么不核


@dataclass(frozen=True)
class Coverage:
    """这份配方哪些层能核、哪些不核。`raw_checked`：至少有一层带**原始数据**的可核层；`any_checked`：至少有一层可核。
    `any_checked == False` 时调用方要如实报告「这张图的数据没法核」，不能当成 verified。"""

    layers: tuple[LayerCoverage, ...]
    raw_checked: bool
    any_checked: bool

    def to_dict(self) -> dict:
        return {
            "layers": [
                {"index": c.index, "mark": c.mark, "checked": c.checked, "reason": c.reason}
                for c in self.layers
            ],
            "raw_checked": self.raw_checked,
            "any_checked": self.any_checked,
        }


_UNCHECKED = {
    "errorbar": "errorbar_has_no_label",  # 脚手架不承诺模板的容器身份，仍不可核
    "band": "fill_has_no_label",  # 同上；趋势图模板的误差带按容器身份核（`_fill_entry`）
    "box": "matplotlib_derived",  # 同上；模板的箱线整批核（`_box_entry`），小提琴按填充核
    "violin": "fill_has_no_label",
}
#: 公开别名：图表桥接层按图元查不可核原因；行为与 `_UNCHECKED` 完全相同。
UNCHECKED_MARKS = _UNCHECKED
_CHECKED_RAW = frozenset(
    {"points", "jitter", "ecdf", "field_map", "stacked_bar"}
)  # ecdf 的阶梯点就是排序后的全部原始值；构成图每一段的高就是表里的那一格


def fingerprint_coverage(
    recipe: recipe_mod.FigureRecipe, *, expected: list[dict] | None = None
) -> Coverage:
    """只给配方时列出可核图层。已有作图数据时，还要确认误差棒确实有可核的端点。"""
    out = []
    raw = False

    def errors(index, tag):
        reason = ""
        if recipe.family not in ("comparison", "distribution", "trend"):
            reason = _UNCHECKED["errorbar"]
        elif expected is not None and not any(
            "errorbar_axes" in e and e["label"].partition(" | ")[0] == tag for e in expected
        ):
            reason = "errorbar_no_segments"
        return LayerCoverage(index, "errorbar", not reason, reason)

    for i, (layer, tag) in enumerate(zip(recipe.layers, _layer_tags(recipe))):
        m = layer.mark
        if m == "errorbar" and recipe.family != "interval":
            out.append(errors(i, tag))
            continue
        if (m == "band" and recipe.family == "trend") or (
            m in ("box", "violin") and recipe.family in ("comparison", "distribution")
        ):
            kind = "box_axes" if m == "box" else "fill_axes"
            drawn = expected is None or any(
                kind in e and e["label"].partition(" | ")[0] == tag for e in expected
            )
            out.append(LayerCoverage(i, m, drawn, "" if drawn else f"{m}_not_drawn"))
            continue
        if (
            m in _UNCHECKED and recipe.family != "interval"
        ):  # 森林图的区间线是带 label 的折线，核得了
            out.append(LayerCoverage(i, m, False, _UNCHECKED[m]))
            continue
        out.append(LayerCoverage(i, m, True, ""))
        if (
            m in _CHECKED_RAW
            or (m in ("line", "step") and layer.summary == "none")
            or (
                m == "bar" and recipe.family == "composition"
            )  # 构成图并排的柱：每根的高也是表里的那一格
        ):
            raw = True
    if recipe.err is not None:
        # 取自现成误差列的误差线不是配方里的显式图层，单列在末尾。
        out.append(errors(len(recipe.layers), "errorbar"))
    return Coverage(tuple(out), raw, any(c.checked for c in out))


def _entry(label: str, part: str, flat: list[float], shape: tuple[int, ...]) -> dict:
    return {"label": label, "part": part, "digest": adf.digest(flat, shape)}


def _interleave(xs, ys) -> list[float]:
    return [v for pair in zip(xs, ys) for v in pair]


def _bar_entry(label, bottoms, heights, positions, width, *, edge=False) -> dict:
    """一次 `ax.bar`：底和高，加上每根柱的左边与宽（`spans`）。`edge` = 位置就是左边（直方图）。

    matplotlib 把宽换算成「第一根的位置 + 宽 − 第一根的位置」，末位会变，照它的浮点算法。"""
    w = (positions[0] + width) - positions[0]
    lefts = [x if edge else x - w / 2 for x in positions]
    n = len(heights)
    return {
        **_entry(label, "bars", _interleave(bottoms, heights), (n, 2)),
        "spans": adf.digest(_interleave(lefts, [w] * n), (n, 2)),
    }


def _errorbar_entry(
    label, axes, positions, centers, lower, upper, *, horizontal=False, xerr=None
) -> dict:
    """对齐 manifest 的 ErrorbarContainer.bars：每个点依次给出两端，每端是图上的 (x, y)。

    matplotlib 接收上下两侧的宽度。要用同样的浮点加减还原端点，不能直接对原表的界限取指纹。
    """
    flat = []
    # 分箱的 xerr 和 yerr 同属一个容器。manifest 按集合取线段，先取全部横段再取全部竖段。
    if xerr is not None:
        for x, y, left, right in zip(positions, centers, *xerr, strict=True):
            flat.extend((x - left, y, x + right, y))
    for x, y, low, high in zip(positions, centers, lower, upper, strict=True):
        a, b = y - low, y + high
        flat.extend((a, x, b, x) if horizontal else (x, a, x, b))
    return {**_entry(label, "bars", flat, (len(flat) // 2, 2)), "errorbar_axes": axes}


def _box_entry(label, axes, positions, stats, width) -> dict:
    """一次 `ax.bxp` 画出来的全部线：箱体、两根须、两个帽、中位线，有离群点时再加一条。

    这些线没有名字（起了名字会多出图例项），所以整批列出，由验证器在同一坐标区的无名线里逐条找。坐标照 matplotlib 的浮点算法。
    每根须都列，没有长度的也列：画面上看不看得见由清单按真实像素判断（`unseen_lines`），这里不猜。"""
    lines = []
    for x, s in zip(positions, stats, strict=True):
        left, right = x - width * 0.5, x + width * 0.5
        cap = [x - 0.5 * width * 0.5, x + 0.5 * width * 0.5]
        q1, q3, low, high = s["q1"], s["q3"], s["whislo"], s["whishi"]
        lines += [
            ([left, right, right, left, left], [q1, q1, q3, q3, q1]),
            ([x, x], [q1, low]),
            ([x, x], [q3, high]),
            (cap, [low, low]),
            (cap, [high, high]),
            ([left, right], [s["med"], s["med"]]),
        ]
        if s["fliers"]:
            lines.append(([x] * len(s["fliers"]), s["fliers"]))
    digests = [adf.digest(_interleave(xs, ys), (len(xs), 2)) for xs, ys in lines]
    return {"label": label, "part": "xy", "box_axes": axes, "digests": digests}


def _fill_entry(label, axes, xs, lower, upper, *, sideways=False) -> dict:
    """`fill_between(xs, lower, upper)` 填出来的多边形，逐个顶点；`sideways` 是 `fill_betweenx`（小提琴），坐标对调。

    三个数有一个缺就断开成两块；每一块从下边界的头走到尾，再沿上边界走回来，头尾各多记一次上边界的端点
    （matplotlib 的顶点次序），最后补上第一个顶点闭合。"""
    pts = []
    run = []
    for x, a, b in [*zip(xs, lower, upper), (math.nan,) * 3]:
        if x == x and a == a and b == b:
            run.append((x, a, b))
        elif run:
            first, last = run[0], run[-1]
            ring = [(first[0], first[2]), *((x, a) for x, a, _b in run)]
            ring += [(last[0], last[2]), *((x, b) for x, _a, b in reversed(run))]
            pts += [*ring, ring[0]]
            run = []
    flat = [v for pt in pts for v in (reversed(pt) if sideways else pt)]
    return {**_entry(label, "paths", flat, (len(pts), 2)), "fill_axes": axes}


# --------------------------------------------------------------------------- 大表：缩减的参数、对账与判据（父进程）
#: 缩减后画出的数值总数的预算（两个坐标一起算）：manifest 的 `FINGERPRINT_BUDGET` 的一半，另一半留给图上别的元素与余量
LARGE_POINT_BUDGET = 1_000_000
#: 每个系列的箱数上限（再多就是一个像素里画几个箱，没有意义）
LARGE_BINS_MAX = 2000
LARGE_BINS_MIN = 20
#: 折线每个系列每个 y 列最多保留多少段断开（见 `reduce_trend`）；更多的断开就不画折线（散点照常）
LARGE_GAP_RUNS_MAX = 200
#: 关系图每个系列留下的点数上限 / 下限（均匀抽样的点，另加 4 个极值点）
LARGE_POINTS_MAX = 20_000
LARGE_POINTS_MIN = 50


def large_spec(summary: adf.DataSummary, recipe: recipe_mod.FigureRecipe) -> dict:
    """缩减的参数（字面量写进脚本的 `REDUCE`）：只由配方与摘要里的**结构**事实定（系列数上界 = 分组 × 分面的取值个数），不含数据值。
    点数按预算反推：系列数 × 每系列最多留的点 × y 列数 × 层数 × 2 个坐标 ≤ `LARGE_POINT_BUDGET`——所以任何大表画出的数据总量都在
    manifest 的指纹预算以内，核对不会因超预算变成 unknown。趋势：按 x 分箱留包络（每箱最多 `2 + 3 × y 列数` 行）；关系：每系列均匀抽样 + 4 个极值点。"""
    keys = [c for c in (recipe.group, recipe.facet) if c is not None]
    series = 1
    for c in keys:
        series *= max(1, summary.groups.get(c, 1))
    ny = len(recipe.y)
    layers = max(1, len(recipe.layers))
    if recipe.family == "relationship":
        points = LARGE_POINTS_MAX
        points = min(points, LARGE_POINT_BUDGET // (series * layers * 2) - 4)
        return {
            "kind": "relationship",
            "x": recipe.x,
            "ys": list(recipe.y),
            "keys": keys,
            "points": max(LARGE_POINTS_MIN, points),
            "series_max": series,
        }
    lines = any(
        ly.mark in recipe_mod.POINTWISE_LINES and ly.summary == recipe_mod.SUMMARY_NONE
        for ly in recipe.layers
    )
    gap_max = LARGE_GAP_RUNS_MAX if lines else 0
    per_bin_rows = 2 + 2 * ny
    # 每系列最多 `bins × 每箱行数 + y 列数 × 断开段数` 行，每行在每个 y 列、每层各画一个点（x、y 两个坐标）
    rows_budget = LARGE_POINT_BUDGET // (series * ny * layers * 2) - ny * gap_max
    bins = rows_budget // per_bin_rows
    return {
        "kind": "trend",
        "x": recipe.x,
        "ys": list(recipe.y),
        "keys": keys,
        "date": summary.per_column[recipe.x].kind == "date",
        "bins": max(LARGE_BINS_MIN, min(LARGE_BINS_MAX, bins)),
        "series_max": series,
        "lines": lines,
        "gap_max": gap_max,
    }


def _large_reader_expr(entry) -> str:
    s = entry.summary
    delim = s.delimiter or ("\t" if entry.path.lower().endswith((".tsv", ".tab")) else ",")
    codec = adf.large_codec(s.encoding)
    tail = (", no_header=True" if s.no_header else "") + (
        f", tags={s.col_tags!r}" if s.col_tags else ""
    )
    return f"read_reduced(DATA, {delim!r}, {s.header_row!r}, {bool(s.units_row)!r}, {codec!r}, REDUCE{tail})"


_REDUCE_CACHE: dict = {}
_REDUCE_CACHE_MAX = 6
_REDUCE_LOCK = threading.Lock()


def gap_audit(values: adf.DataSummary, spec: dict, ords) -> int:
    """**独立于缩减**的断开对账（只在父进程、只在折线 + 有断开时多读一遍文件）：数「某个系列某个 y 列里，夹在两个有限值之间的连续非数行（一段断开）
    里一行都没被留下」的段数。缩减把断开弄丢（留下的点之间会被连成线）时它大于 0。不复用缩减里的任何状态，只用留下的行序号。"""
    keep = set(ords)
    xi = values.columns.index(spec["x"])
    yis = [values.columns.index(y) for y in spec["ys"]]
    kis = [values.columns.index(k) for k in spec["keys"]]
    state: dict = {}
    lost = 0
    with (
        open(values.large.path, "rb") as raw,
        io.TextIOWrapper(raw, encoding=adf.large_codec(values.encoding), newline="") as fh,
    ):
        _h, body = adf.iter_table(
            fh,
            values.delimiter or ",",
            values.header_row,
            values.units_row,
            values.no_header,
            values.col_tags or None,
        )
        for n, (_ln, r) in enumerate(body, start=1):
            if spec["date"]:
                good = adf.parse_when(r[xi]) is not None
            else:
                good = adf.parse_cell(r[xi])[0] == "numeric"
            key = tuple(r[k].strip() for k in kis)
            if not good or "" in key:
                continue
            sts = state.setdefault(key, [None] * len(yis))
            for j, yi in enumerate(yis):
                finite = adf.parse_cell(r[yi])[0] == "numeric"
                cur = sts[j]
                if finite:
                    if isinstance(cur, list) and not cur[0]:
                        lost += 1  # 这一段断开里没有任何一行被留下
                    sts[j] = True
                elif cur is True:
                    sts[j] = [n in keep]
                elif isinstance(cur, list) and n in keep:
                    cur[0] = True
    return lost


def large_reduce(values: adf.DataSummary, recipe: recipe_mod.FigureRecipe) -> tuple[list, dict]:
    """大表对这份配方的缩减结果 `(行, 信息)`（同一文件内容 + 同一参数的结果缓存，出备选的几个候选共用一遍）：父进程这一遍与脚本里的 `read_reduced`
    是同一份源码。**对账**：缩减那一遍读到的行数与每个 y 列的（有限数个数, 最小, 最大）必须等于概览扫描的整表统计（两遍是独立的累计）——
    对不上说明文件在两遍之间变了或缩减丢了行，抛 `TemplateError("template_recipe_mismatch")`。再判数据相关的资格（见 `LargeRuleError`）。"""
    info_s = values.large
    if info_s is None or not info_s.path:
        raise TemplateError("template_recipe_mismatch", "large")
    spec = large_spec(values, recipe)
    key = (values.sha256, json.dumps(spec, sort_keys=True))
    with _REDUCE_LOCK:
        hit = _REDUCE_CACHE.get(key)
        if hit is not None:
            _REDUCE_CACHE[key] = _REDUCE_CACHE.pop(key)
    if hit is None:
        total = values.size
        _header_cells, rows, info = reduce_file(
            info_s.path,
            values.delimiter or ",",
            values.header_row,
            values.units_row,
            adf.large_codec(values.encoding),
            spec,
            (lambda pos: adf.progress.tick("reduce", pos, total))
            if adf.progress.active()
            else None,
            no_header=values.no_header,
            tags=values.col_tags or None,
        )
        hit = (rows, info)
        with _REDUCE_LOCK:
            _REDUCE_CACHE[key] = hit
            while len(_REDUCE_CACHE) > _REDUCE_CACHE_MAX:
                _REDUCE_CACHE.pop(next(iter(_REDUCE_CACHE)))
    rows, info = hit
    if info["rows"] != info_s.rows:
        raise TemplateError("template_recipe_mismatch", "large_rows")
    stats = [(y, got) for y, got in zip(recipe.y, info["y"], strict=True)]
    if spec["kind"] == "relationship":
        stats.append((recipe.x, info["x"]))
    for col, (n, lo, hi) in stats:
        st = info_s.stats[col]
        if (n, lo, hi) != (st.numeric, st.lo, st.hi):
            raise TemplateError("template_recipe_mismatch", "large_stats")
    if spec["kind"] == "relationship":
        return rows, info
    if info["series"] == 0 or recipe_mod.trend_too_few_x(info["x_counts"]):
        raise LargeRuleError("trend_too_few_x")
    if spec["lines"]:
        if not (info["mono"] and not info["dup"]):
            raise LargeRuleError("line_duplicate_x_unconfirmed")
        if info["gap_over"]:
            raise TemplateError("template_option_unsupported", "large_gaps")
        if info["gap_runs"] and gap_audit(values, spec, info["ords"]):
            raise TemplateError("template_recipe_mismatch", "large_gaps")
    return rows, info


def large_reduce_pending(values: adf.DataSummary, recipes) -> int:
    """这批配方的缩减还要读几遍文件（同一参数的共用一遍，缓存里已有的不读）：给进度摊遍数用。"""
    todo = set()
    with _REDUCE_LOCK:
        for r in recipes:
            try:
                key = (values.sha256, json.dumps(large_spec(values, r), sort_keys=True))
            except (KeyError, ValueError):
                continue
            if key not in _REDUCE_CACHE:
                todo.add(key)
    return len(todo)


def large_unplotted(
    values: adf.DataSummary, recipe: recipe_mod.FigureRecipe
) -> tuple[int, list[int], dict]:
    """大表上画不出的行：`(总数, 前 100 个文件行号, 各原因的行数 {x, key, y})`，都取自缩减那一遍（精确）：横轴不是值（空 / NaN / 不是数或日期）、
    分组 / 分面 / 个体那一格是空的、散点类里纵轴不是数的。折线的纵轴空格是缺失（线在那里断开），不算没画。"""
    s = values.per_column[recipe.x]
    roles = [c for c in (recipe.group, recipe.facet, recipe.unit) if c]
    maybe = s.empty + s.nan + (s.text_count if s.kind != "date" else 0)
    maybe += sum(values.per_column[c].empty for c in roles)
    if recipe.family == "relationship":
        sy = values.per_column[recipe.y[0]]
        maybe += sy.empty + sy.nan + sy.text_count
    if maybe == 0:  # 概览扫描已经说明没有任何一格会让行画不出来：不用为计数再缩减一遍
        return 0, [], {"x": 0, "key": 0, "y": 0}
    _rows, info = large_reduce(values, recipe)
    counts = {"x": info["x_invalid"], "key": info["key_empty"], "y": info["y_invalid"]}
    return sum(counts.values()), list(info["examples"]), counts


def expected_fingerprints(values: adf.DataSummary, recipe: recipe_mod.FigureRecipe) -> list[dict]:
    """`[{label, part, digest}]`：按配方「这份脚本画出来应当是什么数据」，只含能逐字节算准的层（见模块文档与
    `fingerprint_coverage`）。`values` 是带行数据的摘要（对配方指的那张表 `inspect_data_source`）；与脚本调用同一批函数。"""
    if recipe.family not in RENDERERS:
        raise TemplateError("template_family_unsupported", recipe.family)
    if values.large is not None:
        # 大表：期望值按「缩减后的那张表」算——缩减用的就是脚本里的 `reduce_file`（同一份源码），之后与小表同一批函数
        rows, _info = large_reduce(values, recipe)
        values = replace(values, rows=rows, row_numbers=[], row_count=None, large=None)
    values = recipe_mod.with_cells_applied(
        values, recipe
    )  # 与脚本读表后套的是同一份规则、同一份源码
    return _expected_marks(values, recipe)


def expected_figure(values: adf.DataSummary, recipe: recipe_mod.FigureRecipe) -> list[dict]:
    """保存前核对用的全部期望：每个图元一项（`expected_fingerprints`），末尾一项坐标轴与误差文字（`_expected_axes`）。
    一个图元都核不了时不单给坐标轴：那会让整张图被说成「数据核对过」。"""
    out = expected_fingerprints(values, recipe)
    return [*out, _expected_axes(values, recipe)] if out else out


#: 汇总方式 → 误差的种类；其余（中位数与四分位距、没有汇总）不核误差文字
_ERR_OF_SUMMARY = {"mean_sd": "sd", "mean_sem": "sem", "mean_ci95": "ci95"}


def _expected_axes(values, recipe) -> dict:
    """坐标轴与文字该是什么：`names` = 每根类别轴上哪个位置是哪个名字，`scale` = 横轴、纵轴各是不是对数，`errors` = 画的是哪种误差。
    说不准的一项给空（不核）。`written` 是表头里本来就有的字：列名里写着 `± SD` 不等于图上说自己画的是 SD。"""
    if values.large is None:  # 大表只画折线与散点，没有类别轴
        values = recipe_mod.with_cells_applied(values, recipe)
    columns, rows = values.columns, values.rows
    names, scale = [], None
    sideways = recipe.orient == "h"
    if recipe.family in ("comparison", "distribution"):
        if recipe.x is not None and not {m.mark for m in recipe.layers} & VALUE_ON_X:
            d = comparison_data(
                columns, rows, recipe.x, recipe.y[0], recipe.group, recipe.facet, recipe.order,
                err=recipe.err, unit=recipe.unit, every_row=recipe.convention == "analytes",
            )  # fmt: skip
            names = [
                {"axes": pi, "axis": "y" if sideways else "x", "names": list(enumerate(d["cats"]))}
                for pi in range(len(d["panels"]))
            ]
    elif recipe.family == "matrix":
        d = matrix_data(columns, rows, recipe.x, list(recipe.y))
        for axis, key in (("x", "cols"), ("y", "names")):
            at = [(i + 0.5, name) for i, name in enumerate(d[key])]
            names.append({"axes": 0, "axis": axis, "names": at})
    elif recipe.family == "interval":
        d = interval_data(columns, rows, recipe.x, list(recipe.y))
        names = [{"axes": 0, "axis": "y", "names": list(zip(d["pos"], d["names"]))}]
    elif recipe.family == "paired":
        d = paired_data(columns, rows, recipe.x, recipe.y[0], recipe.unit)
        names = [{"axes": 0, "axis": "x", "names": list(enumerate(d["levels"]))}]
    elif recipe.family == "composition" and not (recipe.whole is not None or recipe.one_whole):
        d = composition_data(columns, rows, recipe.x, list(recipe.y))
        names = [{"axes": 0, "axis": "x", "names": list(enumerate(d["cats"]))}]
    elif recipe.family == "special":
        names = special_mod.expected_names(values, recipe)
    if recipe.family != "special" and not recipe.panel_scales:
        logs = [recipe.scale in (f"log_{a}", "log_xy") for a in "xy"]
        logs[0] |= recipe.convention == "null_one"  # 比值的森林图自己用对数横轴
        scale = logs[::-1] if sideways else logs
    kinds = {_ERR_OF_SUMMARY.get(m.summary) for m in recipe.layers} | {recipe.err_kind}
    return {
        "axis_facts": True,
        "names": names,
        "scale": scale,
        "errors": sorted(kinds & {"sd", "sem", "ci95"}),
        "written": list(columns),
    }


def _expected_marks(values, recipe) -> list[dict]:
    if recipe.convention == "kaplan_meier":
        return _expected_events(values, recipe)
    if recipe.family in ("comparison", "distribution"):
        marks = {layer.mark for layer in recipe.layers}
        if marks & VALUE_ON_X:
            return _expected_distribution_x(values, recipe)
        return _expected_comparison(values, recipe)
    if recipe.family == "relationship":
        if recipe_mod.is_field_recipe(recipe):
            return _expected_field(values, recipe)
        return _expected_relationship(values, recipe)
    if recipe.family == "composition":
        return _expected_composition(values, recipe)
    if recipe.family == "paired":
        return _expected_paired(values, recipe)
    if recipe.family == "matrix":
        return _expected_matrix(values, recipe)
    if recipe.family == "interval":
        return _expected_interval(values, recipe)
    if recipe.family == "special":
        return special_mod.expected(values, recipe, tpl=sys.modules[__name__])
    return _expected_trend(values, recipe)


def _expected_matrix(values, recipe) -> list[dict]:
    """热图的色阵：行 × 列、原值，与脚本调用同一个 `matrix_data`（`pcolormesh` 的数组按行展开，第一行画在最上面靠反转纵轴，不翻数据）。"""
    d = matrix_data(values.columns, values.rows, recipe.x, list(recipe.y))
    flat = [v for line in d["z"] for v in line]
    if not flat:
        return []
    return [
        _entry(make_label(_layer_tags(recipe)[0]), "array", flat, (len(d["z"]), len(d["cols"])))
    ]


def _expected_interval(values, recipe) -> list[dict]:
    """森林图：估计值的点与全部区间线（上下限），与脚本调用同一个 `interval_data`。"""
    d = interval_data(values.columns, values.rows, recipe.x, list(recipe.y))
    if not d["est"]:
        return []
    out = []
    for layer, tag in zip(recipe.layers, _layer_tags(recipe)):
        if layer.mark == "errorbar":
            flat = _interleave(d["seg_x"], d["seg_y"])
            out.append(_entry(make_label(tag), "xy", flat, (len(d["seg_x"]), 2)))
        else:
            flat = _interleave(d["est"], d["pos"])
            out.append(_entry(make_label(tag), "offsets", flat, (len(d["est"]), 2)))
    return out


def _expected_paired(values, recipe) -> list[dict]:
    """配对：每个对象的连线、全部原始点、均值短线——与脚本调用同一批函数。"""
    d = paired_data(values.columns, values.rows, recipe.x, recipe.y[0], recipe.unit)
    out = []
    for layer, tag in zip(recipe.layers, _layer_tags(recipe)):
        if layer.mark == "paired_lines":
            for u, xs, ys in paired_segments(d):
                out.append(_entry(make_label(tag, u), "xy", _interleave(xs, ys), (2, 2)))
        elif layer.mark == "points":
            xs, ys = paired_points(d)
            if ys:
                out.append(_entry(make_label(tag), "offsets", _interleave(xs, ys), (len(ys), 2)))
        elif layer.mark == "hline_summary":
            xs, ys = comparison_hlines(paired_cells(d), 0, 1, layer.summary)
            if ys:
                out.append(_entry(make_label(tag), "xy", _interleave(xs, ys), (len(ys), 2)))
    return out


def _expected_composition(values, recipe) -> list[dict]:
    """构成图每个部分一组柱：`(底, 高)`，与脚本调用同一批函数。"""
    if recipe.whole is not None or recipe.one_whole:
        d = share_data(
            values.columns, values.rows, recipe.x, recipe.y[0], recipe.whole, recipe.one_whole
        )
        ys = list(d["order"])
        bars = composition_bars(d, ys, True)
    else:
        ys = list(recipe.y)
        d = composition_data(values.columns, values.rows, recipe.x, ys)
        bars = composition_bars(d, ys, recipe.layers[0].mark == "stacked_bar")
    tag = _layer_tags(recipe)[0]
    out = []
    for part in ys:
        xs, bottoms, heights, width = bars[part]
        if heights:
            out.append(_bar_entry(make_label(tag, part), bottoms, heights, xs, width))
    return out


#: 脚本头里「拟合线系数」那一行注释的前缀（紧跟在来源注释后面；内容是一行 ASCII JSON）
FIT_COMMENT_PREFIX = "# tavotto-fit: "


def _fit_record(pool, logx: bool, logy: bool, group: str, panel: str, y: str) -> dict:
    """一条拟合线的系数（与 `fit_segment` 同一份数据、同一个 `linear_fit`）：在**画出来的坐标**里 `y' = intercept + slope · x'`，
    对数轴那一维 `x'` / `y'` 是 log10。描述性的最小二乘直线，不带显著性。"""
    xs, ys = finite_pairs(*pool)
    tx = [math.log10(x) for x in xs] if logx else xs
    ty = [math.log10(v) for v in ys] if logy else ys
    intercept, slope = linear_fit(tx, ty)
    return {
        "y": y,
        "group": group or None,
        "panel": panel or None,
        "n": len(tx),
        "intercept": intercept,
        "slope": slope,
        "log_x": logx,
        "log_y": logy,
    }


def fit_report(values: adf.DataSummary, recipe: recipe_mod.FigureRecipe) -> list[dict]:
    """这份配方画出来的每一条拟合线的系数（没有拟合线层 = 空）：`[{y, group, panel, n, intercept, slope, log_x, log_y}]`。
    与期望指纹走同一条路（同样的规则、同样的数据准备函数），所以报的就是图上那条线。大表不画拟合线（汇总类），回空。"""
    if not any(layer.mark == "fit_line" for layer in recipe.layers) or values.large is not None:
        return []
    values = recipe_mod.with_cells_applied(values, recipe)
    fits: list[dict] = []
    if recipe.family == "relationship":
        _expected_relationship(values, recipe, fits)
    elif recipe.family == "trend":
        _expected_trend(values, recipe, fits)
    return fits


def fit_comment(fits: list[dict]) -> str:
    """脚本头里的一行注释：生成那一刻的拟合线系数（之后数据变了它不会跟着变——脚本运行时仍然现算现画）。"""
    return FIT_COMMENT_PREFIX + json.dumps(
        {"at": "generation", "method": "least_squares", "fits": fits},
        ensure_ascii=True,
        sort_keys=True,
        allow_nan=False,
    )


def _expected_comparison(values, recipe) -> list[dict]:
    d = comparison_data(
        values.columns,
        values.rows,
        recipe.x,
        recipe.y[0],
        recipe.group,
        recipe.facet,
        recipe.order,
        err=recipe.err,
        unit=recipe.unit,
        every_row=recipe.convention == "analytes",
    )
    ng = len(d["groups"])
    tags = _layer_tags(recipe)
    out = []
    for pi, p in enumerate(d["panels"]):
        for gi, g in enumerate(d["groups"]):
            raw = comparison_cells(d, p, g)
            means = comparison_unit_cells(d, p, g) if recipe.unit else raw
            for layer, tag in zip(recipe.layers, tags):
                m, s = layer.mark, layer.summary
                cells = raw if m in ("points", "jitter") else means
                lab = make_label(tag, g, p)
                if m in ("points", "jitter"):
                    xs, ys = comparison_points(cells, gi, ng, m == "jitter")
                    if ys:
                        # 横向：散点的 offsets 是（值，位置）
                        flat = _interleave(ys, xs) if recipe.orient == "h" else _interleave(xs, ys)
                        out.append(_entry(lab, "offsets", flat, (len(ys), 2)))
                elif m == "hline_summary":
                    xs, ys = comparison_hlines(cells, gi, ng, s)
                    if ys:
                        out.append(_entry(lab, "xy", _interleave(xs, ys), (len(ys), 2)))
                elif m == "errorbar":
                    pos, centers, lower, upper = comparison_errors(cells, gi, ng, s)
                    if pos:
                        out.append(_errorbar_entry(lab, pi, pos, centers, lower, upper))
                elif m == "box":
                    pos, stats = comparison_boxes(cells, gi, ng)
                    if stats:
                        out.append(_box_entry(lab, pi, pos, stats, (0.8 / ng) * 0.6))
                elif m == "violin":
                    half = (0.8 / ng) * 0.45
                    for ci, x, grid, dens in comparison_violins(cells, gi, ng):
                        left, right = [x - half * v for v in dens], [x + half * v for v in dens]
                        name = make_label(tag, g, p, d["cats"][ci])
                        out.append(_fill_entry(name, pi, grid, left, right, sideways=True))
                elif m == "bar":
                    pos, heights = comparison_bars(cells, gi, ng, s)
                    if heights:
                        floor = [0.0] * len(heights)
                        out.append(_bar_entry(lab, floor, heights, pos, (0.8 / ng) * 0.85))
            if recipe.err is not None:
                if recipe.convention == "qualified_errors":
                    pos, centers, (lower, upper) = qualified_error_geometry(
                        values.columns, values.rows, recipe.x, recipe.y[0], recipe.err, d["cats"]
                    )
                else:
                    pos, centers, errs = comparison_error_points(d, p, g, gi, ng)
                    lower = upper = errs
                if pos:
                    out.append(
                        _errorbar_entry(
                            make_label("errorbar", g, p),
                            pi,
                            pos,
                            centers,
                            lower,
                            upper,
                            horizontal=recipe.orient == "h",
                        )
                    )
    # 排序点图的第 2、3 个数值列（同一行多个颜色的点）：脚本里是 `rank_more_cells` 之后逐列一次 `ax.scatter`，label 是 `make_label('points', 列名)`
    if len(recipe.y) > 1:
        for k, cells_k in enumerate(
            rank_more_cells(values.columns, values.rows, recipe.x, recipe.y[1:], d["cats"]), 1
        ):
            xs, ys = comparison_points(cells_k, 0, 1, False)
            if ys:
                flat = _interleave(ys, xs) if recipe.orient == "h" else _interleave(xs, ys)
                out.append(_entry(make_label("points", recipe.y[k]), "offsets", flat, (len(ys), 2)))
    return out


def _expected_field(values, recipe) -> list[dict]:
    """平面分布图画出来的数据：规则网格 = 色阵（纵 × 横，原值，没测的格子是 NaN）+ 各格的边界；否则散点的位置（N × 2）与颜色值（N）。与脚本调用同一批函数。"""
    d = field_data(values.columns, values.rows, recipe.x, recipe.y[0], recipe.color)
    xs, ys, cs = d["xs"], d["ys"], d["cs"]
    lab = make_label(_layer_tags(recipe)[0])
    if not cs:
        return []
    grid = field_grid(xs, ys, cs, d["gap_xs"], d["gap_ys"])
    if grid is not None:
        flat = [v for row in grid["z"] for v in row]
        edges = [*grid["x_edges"], *grid["y_edges"]]
        return [
            _entry(lab, "array", flat, (len(grid["z"]), len(grid["x"]))),
            _entry(lab, "edges", edges, (len(edges),)),
        ]
    return [
        _entry(lab, "offsets", _interleave(xs, ys), (len(cs), 2)),
        _entry(lab, "array", list(cs), (len(cs),)),
    ]


def _expected_relationship(values, recipe, fits: list | None = None) -> list[dict]:
    d = relationship_data(
        values.columns,
        values.rows,
        recipe.x,
        recipe.y[0],
        recipe.group,
        recipe.facet,
        every_row=recipe.convention == "analytes",
    )
    logx, logy = recipe.scale in ("log_x", "log_xy"), recipe.scale in ("log_y", "log_xy")
    tags = _layer_tags(recipe)
    out = []
    for p in d["panels"]:
        for g in d["groups"]:
            xs, ys = relationship_pairs(d, p, g)
            for layer, tag in zip(recipe.layers, tags):
                lab = make_label(tag, g, p)
                if layer.mark == "points":
                    if ys:
                        out.append(_entry(lab, "offsets", _interleave(xs, ys), (len(ys), 2)))
                elif layer.mark == "fit_line":
                    seg = fit_segment((xs, ys), logx, logy)
                    if seg:
                        out.append(_entry(lab, "xy", _interleave(*seg), (len(seg[0]), 2)))
                        if fits is not None:
                            fits.append(_fit_record((xs, ys), logx, logy, g, p, recipe.y[0]))
        if any(layer.mark == "identity_line" for layer in recipe.layers):
            lims = identity_limits(d)
            out.append(
                _entry(make_label("identity_line", "", p), "xy", _interleave(lims, lims), (2, 2))
            )
        for name in recipe.ref_lines:
            v = constant_value(values.columns, values.rows, name)
            out.append(_entry(make_label("ref_line", name, p), "xy", [0.0, v, 1.0, v], (2, 2)))
    return out


def _expected_distribution_x(values, recipe) -> list[dict]:
    d = comparison_data(
        values.columns, values.rows, None, recipe.y[0], recipe.group, recipe.facet, "as_given"
    )
    marks = {layer.mark for layer in recipe.layers}
    edges = hist_edges(all_values(d)) if "hist" in marks and all_values(d) else None
    tags = _layer_tags(recipe)
    out = []
    for p in d["panels"]:
        for g in d["groups"]:
            vals = pooled_values(d, p, g)
            if not vals:
                continue
            for layer, tag in zip(recipe.layers, tags):
                m = layer.mark
                lab = make_label(tag, g, p)
                if m == "hist":
                    counts = hist_counts(vals, edges)
                    width = edges[1] - edges[0]
                    heights = hist_heights(counts, len(vals), width, "density" in marks)
                    floor = [0.0] * len(heights)
                    out.append(_bar_entry(lab, floor, heights, edges[:-1], width, edge=True))
                elif m == "density":
                    grid, dens = density_curve(vals)
                    out.append(_entry(lab, "xy", _interleave(grid, dens), (len(grid), 2)))
                else:
                    xs, ys = ecdf_xy(vals)
                    out.append(_entry(lab, "xy", _interleave(xs, ys), (len(xs), 2)))
    return out


def _expected_trend(values, recipe, fits: list | None = None) -> list[dict]:
    x_is_date = values.per_column[recipe.x].kind == "date"
    endpoints = _uses_endpoints(values, recipe)
    d = trend_data(
        values.columns,
        values.rows,
        recipe.x,
        list(recipe.y),
        recipe.group,
        recipe.facet,
        recipe.unit,
        x_is_date,
        err=recipe.err,
        endpoints=endpoints,
        by_row=recipe.order == "by_row",
        negate=recipe.convention == "nyquist_negated",
        base=(recipe.y[1], 3) if recipe.peak_fit == "relative" else None,
    )
    draw = _series_draw(recipe, values)
    tags = _layer_tags(recipe)
    out = []

    def fill(label, axes, xs, lower, upper):
        spots = {
            (x, y)
            for x, *ys in zip(xs, lower, upper)
            if ys[0] == ys[0] and ys[1] == ys[1]
            for y in ys
        }
        # 只剩一个位置、上下界又相同时没有面积：画面上没有它，清单也不登记
        if len(spots) > 1:
            out.append(_fill_entry(label, axes, xs, lower, upper))

    for pi, p in enumerate(d["panels"]):
        for g in d["groups"]:
            for yi, y in enumerate(recipe.y):
                axes = recipe.panels[yi] if recipe.panels else pi
                ytag = y if len(recipe.y) > 1 else ""
                pool = trend_pool(d, p, g, y)
                means = trend_unit_pool(d, p, g, y) if recipe.unit else pool
                for layer, tag in zip(recipe.layers, tags):
                    m, s = layer.mark, layer.summary
                    if draw and draw[
                        d["groups"].index(g) if recipe.group else recipe.y.index(y)
                    ] == ("line" if m == "points" else "points"):
                        continue
                    lab = make_label(tag, g, p, ytag)
                    if m == "points":
                        xs, ys = finite_pairs(*pool)
                        if ys:
                            out.append(_entry(lab, "offsets", _interleave(xs, ys), (len(ys), 2)))
                    elif m in ("line", "step"):
                        if s == "none":
                            for u, uxs, uvals in trend_units(d, p, g, y):
                                if recipe.convention == "survival":
                                    uxs, uvals = finite_pairs(uxs, uvals)
                                ln = line_xy(uxs, uvals)
                                if ln:
                                    out.append(
                                        _entry(
                                            make_label(tag, g, p, ytag, u),
                                            "xy",
                                            _interleave(*ln),
                                            (len(ln[0]), 2),
                                        )
                                    )
                        else:
                            cx, cc, _lo, _hi = trend_centers(means, s)
                            ln = line_xy(cx, cc)
                            if ln:
                                out.append(_entry(lab, "xy", _interleave(*ln), (len(ln[0]), 2)))
                    elif m == "fit_line":
                        seg = fit_segment(
                            pool,
                            recipe.scale in ("log_x", "log_xy"),
                            recipe.scale in ("log_y", "log_xy"),
                        )
                        if seg:
                            out.append(_entry(lab, "xy", _interleave(*seg), (len(seg[0]), 2)))
                            if fits is not None:
                                fits.append(
                                    _fit_record(
                                        pool,
                                        recipe.scale in ("log_x", "log_xy"),
                                        recipe.scale in ("log_y", "log_xy"),
                                        g,
                                        p,
                                        y,
                                    )
                                )
                    elif m == "band":
                        cx, _cc, lo, hi = trend_centers(means, s)
                        band = band_xy(cx, lo, hi)
                        if band:
                            fill(lab, axes, *band)
                    elif m == "errorbar":
                        ex, ec, elow, ehigh = error_xy(*trend_centers(means, s))
                        if ex:
                            out.append(_errorbar_entry(lab, axes, ex, ec, elow, ehigh))
                    elif m == "hline_summary":
                        seg = hline_segment(means, s)
                        if seg:
                            out.append(_entry(lab, "xy", _interleave(*seg), (len(seg[0]), 2)))
                if recipe.peak_fit in ("relative", "absolute") and yi >= 3:
                    bx, bv = trend_pool(d, p, g, recipe.y[1])
                    fill(make_label("peak", g, p, y), axes, bx, bv, pool[1])
                if recipe.convention == "binned_errors":
                    ex, ey, dx, dy = bin_error_geometry(
                        values.columns, values.rows, recipe.x, y, recipe.err
                    )
                    out.append(
                        _errorbar_entry(
                            make_label("errorbar", g, p, ytag), axes, ex, ey, *dy, xerr=dx
                        )
                    )
                elif recipe.err is not None:
                    ex, ey, ee = trend_error_points(d, p, g, y)
                    if ex:
                        lo, hi = ee if endpoints else (ee, ee)
                        out.append(
                            _errorbar_entry(
                                make_label("errorbar", g, p, ytag), axes, ex, ey, lo, hi
                            )
                        )
        if recipe.convention == "unit_diagonal":
            out.append(
                _entry(
                    make_label("identity_line", "", p), "xy", _interleave([0, 1], [0, 1]), (2, 2)
                )
            )
    return out


# 让 ruff 知道这些只为被内嵌 / 被测试用而导入
_ = (datetime, re)
