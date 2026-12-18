"""Agent 工具目录（ADR 0248）：宿主插件、内置 Agent、Tavotto Agent 共用的一份工具清单。纯标准库。

第 0 期只登记、不改任何运行行为：`catalog.py` 记录现有每个工具在哪条路线、属于哪一组、
实现在哪里；`tests/test_agent_tool_parity.py` 把目录与三处真实定义逐名对拍。
"""
