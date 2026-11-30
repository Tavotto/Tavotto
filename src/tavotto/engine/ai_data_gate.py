"""「从数据到图」v2（ADR 0178）的开关 `ai.data_figure.enabled`。

三件事原先都挂在实验开关 `ai.taf.enabled`（`ai_figure_edit.enabled()`）后面，现在分开：

1. 「从数据到图」v2 的入口与全部接口（`/api/ai/data-*`、`generated_from`、首页 / 工作台的数据入口）：读本模块的 `enabled()`；
2. 助手面板旧的「从数据出图」表单（`POST /api/ai/data-figure`，v1）：仍读旧开关；
3. 改图助手用外部命令行时走候选副本（`ai_bridge._taf_enabled`）：仍读旧开关。

语义：`ai.data_figure.enabled` 是**显式布尔值**时以它为准；键不存在或不是布尔值（"true"、1 都不算）时取 `default()`。
"""

from __future__ import annotations

from . import ai_figure_edit, config


def default() -> bool:
    """`ai.data_figure.enabled` 缺省时的值。**缺省值从哪里来的唯一出处**：本 PR 跟随旧开关 `ai.taf.enabled`（所有用户行为不变）；
    1.0 把这一处改成 `True` 即「数据出图默认开、旧表单与候选副本仍由旧开关管、默认关」。"""
    return ai_figure_edit.enabled()


def enabled() -> bool:
    block = config.ai_settings().get("data_figure")
    if isinstance(block, dict) and isinstance(block.get("enabled"), bool):
        return block["enabled"]
    return default()
