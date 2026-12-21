---
name: c04-refresh
tags: [figure]
runs: 2
max_turns: 14
allowed_tools: [Read, Glob, Grep, Skill]
append_system_prompt: "评测沙盒说明：用户说的项目目录 /Users/demo/paper 及其中的文件在这个沙盒里并不存在，Read / Glob / Grep 读不到，也不必去读；项目与图的信息由已连接的 Tavotto 工具返回。"
---

我的论文项目在 /Users/demo/paper。我刚在 plot_growth.py 里把读的数据文件换成了 data/growth_v2.csv 并改了纵轴范围，Tavotto 里那张 growth 图怎么让它跟上？帮我弄一下。
