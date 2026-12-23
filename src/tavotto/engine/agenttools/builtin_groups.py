"""内置按需取工具各组的登记处：import 这个模块 = 把实现登记进 `ondemand`。

只由装配层（`app.py`）import。`ondemand` / `ai_bridge` 不许反过来引它：各组实现要调排版、期刊、诊断那一大片引擎服务，
而那一片又引得到 `ai_bridge`——从下层引就成了一个环（`tests/test_import_architecture.py`）。
"""

from __future__ import annotations

from . import (  # noqa: F401
    journaltools,
    layouttools,
    referencetools,
    reviewtools,
    runsettingstools,
    suggesttools,
)
