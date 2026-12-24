"""「从数据到图」工具结果的措辞（ADR 0236 §二 / §四）：选择题、选项与备选标题的人话。

引擎只出稳定码（`ai_data_recipe.QUESTION_CODES` / `CANDIDATE_CODES` 与选项码），界面文案在前端 locale；MCP 结果与确认框要念给
用户听，所以这里有一份**只给 Agent 入口用**的措辞表。它不是判据：任何码在这里缺了都退回码本身，不影响结果。
`tests/test_mcp_data_figure.py` 钉住两张表覆盖引擎的闭集（引擎新增码而这里没跟上会红）。

纯 Python、不 import `tavotto.engine`（与 `nextstep.py` 同类，进 `configure.RUNTIME_FILES`）。
"""

from __future__ import annotations

#: 选择题（`question_code`）→ 问用户的话
QUESTIONS = {
    "pick_table": "要用哪一份数据画图？",
    "pick_value": "哪一列是要比较 / 画出来的数值？",
    "pick_group": "按哪一列分组？",
    "pick_x": "横轴用哪一列？",
    "pick_design": "同一个样本（个体）是不是被测了多次（重复测量 / 配对）？",
    "pick_pairing": "两个条件下测的是不是同一批对象（配对）？",
    "pick_unit": "哪一列是样本（个体）编号？",
    "mixed_cells": "有数值列里夹着文字，这几行怎么处理？",
}

#: 选项码 → 显示文字（`{column}` / `{path}` / `{sheet}` 取自选项的 params）
OPTIONS = {
    "column": "{column}",
    "table": "{file}（{rows} 行）",
    "table_sheet": "{file}（工作表 {sheet}，{rows} 行）",
    "unsure": "还不确定（用安全的默认）",
    "design_independent": "不是，每行是不同的样本",
    "design_repeated": "是，同一个样本测了多次",
    "design_paired": "是，同一批对象在两个条件下各测一次（按 {column} 配对）",
    "skip": "不画这几行",
    "extract": "只用里面的数字",
    "describe": "我来说明怎么处理",
}

#: 备选码 → 一句话说明这种画法（Agent 向用户转述备选时用）
CANDIDATES = {
    "field_map": "平面分布图（两个位置坐标，用颜色表示每个位置的数值）",
    "heatmap": "热图（每行一个对象、每列一个样本，用颜色表示数值；只作备选，话里说热图 / 矩阵才排第一）",
    "heatmap_corr": "相关矩阵热图（行与列是同一组变量；红蓝发散色、色阶固定 −1..1）",
    "heatmap_square": "方阵热图（行与列是同一组对象，用颜色表示两者之间的数值）",
    "peak_fit": "分峰拟合图（原始数据、背景、包络线、各个峰都取自表里）",
    "peak_fit_raised": "分峰拟合图（表里的峰不含背景，画的时候叠到背景上）",
    "forest": "森林图（每行一个对象：估计值 + 表里现成的置信区间）",
    "ranking_dots": "横向排序点图（名字很多时只画最高的几个）",
    "ranking_points": "按数值从高到低排好的点图",
    "ranking_bar": "按数值排序的柱图（从 0 起）",
    "line_err": "点加线，误差线取自误差列",
    "bar_err": "柱（从 0 起）+ 误差线取自误差列",
    "points_err": "每个类别一个点，误差线取自误差列",
    "points_mean": "原始点 + 均值与误差线",
    "box_points": "箱线图 + 原始点",
    "violin_points": "小提琴图 + 原始点",
    "ecdf_groups": "分组累积分布曲线",
    "bar_error": "均值柱（从 0 起）+ 误差线",
    "line_points": "折线 + 数据点",
    "line_band": "折线 + 误差带",
    "line_units": "每个样本一条线（重复测量）",
    "paired_lines": "配对连线（每个对象一条线连起两个条件下的值）",
    "trend_facets": "上下分格的折线（几列单位或量级不同，各用各的纵轴、共用横轴）",
    "stacked_bar": "堆叠柱（每根柱是一个整体，分段是它的组成部分；话里问占比时计数换算成百分比）",
    "grouped_bar": "分组柱（同一整体的各部分并排）",
    "scatter_identity": "等比例散点 + y = x 参考线（两列是同一个量）",
    "scatter_fit": "散点 + 拟合直线",
    "scatter": "散点图",
    "hist": "直方图",
    "ecdf": "累积分布曲线",
    "density": "密度曲线",
    "box_points_single": "单组箱线图 + 原始点",
}


def option_label(option: dict) -> str:
    code = str(option.get("code") or "")
    template = OPTIONS.get(code)
    params = option.get("params") if isinstance(option.get("params"), dict) else {}
    if template is None:
        return code
    try:
        return template.format(**{k: str(v) for k, v in params.items()})
    except (KeyError, IndexError):
        return code


def question_text(code: str) -> str:
    return QUESTIONS.get(code, code)


def candidate_text(code: str) -> str:
    return CANDIDATES.get(code, code)


def choices(ask: dict) -> list[tuple[str, dict]]:
    """一道选择题的全部可选项（含「不确定」）：`[(显示文字, answer)]`。`mixed_cells` 这类多列题没有平铺的选项，返回空表。"""
    out: list[tuple[str, dict]] = []
    for opt in list(ask.get("options") or []) + ([ask["unsure"]] if ask.get("unsure") else []):
        if not isinstance(opt, dict) or opt.get("free_text"):
            continue
        answer = opt.get("answer")
        if isinstance(answer, dict):
            out.append((option_label(opt), dict(answer)))
    return out
