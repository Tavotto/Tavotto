---
name: c01-legend-move
tags: [figure]
runs: 2
max_turns: 12
allowed_tools: [Read, Glob, Grep, Skill]
append_system_prompt: "评测沙盒说明：用户说的项目目录 /Users/demo/paper 及其中的文件在这个沙盒里并不存在，Read / Glob / Grep 读不到，也不必去读；项目与图的信息由已连接的 Tavotto 工具返回。"
---

我的论文项目在 /Users/demo/paper，图是 figures/fig2.py 画的（stem 叫 fig2）。帮我把这张图的图例挪到右上角，图例字号改成 8 pt。不用导出。
