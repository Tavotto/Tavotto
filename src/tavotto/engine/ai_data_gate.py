"""「从数据到图」v2（ADR 0178）的开关 `ai.data_figure.enabled`。

三件事原先都挂在实验开关 `ai.taf.enabled`（`ai_figure_edit.enabled()`）后面，现在分开：

1. 「从数据到图」v2 的入口与全部接口（`/api/ai/data-*`、`generated_from`、首页 / 工作台的数据入口）：读本模块的 `enabled()`；
2. 助手面板旧的「从数据出图」表单（`POST /api/ai/data-figure`，v1）：仍读旧开关；
3. 改图助手用外部命令行时走候选副本（`ai_bridge._taf_enabled`）：仍读旧开关。

语义：`ai.data_figure.enabled` 是**显式布尔值**时以它为准；键不存在或不是布尔值（"true"、1 都不算）时取 `default()`。
"""

from __future__ import annotations

from . import config


def default() -> bool:
    """`ai.data_figure.enabled` 缺省时的值，**缺省值的唯一出处**。1.0 起为 `True`：「从数据到图」默认打开（维护者 2026-11-30 拍板）；
    要关掉就把 `ai.data_figure.enabled` 显式设成 `false`。旧表单（v1）与改图助手的候选副本仍由旧开关 `ai.taf.enabled` 管、默认关，不受这里影响。"""
    return True


def enabled() -> bool:
    block = config.ai_settings().get("data_figure")
    if isinstance(block, dict) and isinstance(block.get("enabled"), bool):
        return block["enabled"]
    return default()


def feedback_enabled() -> bool:
    """子开关 `ai.data_figure.feedback`（ADR 0231 一期）：只认显式的 `True`，缺省关。关着时不记「最近一次出图尝试」、诊断包没有数据出图一节、数据页没有反馈入口。
    还要「从数据到图」本身开着才算开（`enabled()`）。"""
    if not enabled():
        return False
    block = config.ai_settings().get("data_figure")
    return isinstance(block, dict) and block.get("feedback") is True
