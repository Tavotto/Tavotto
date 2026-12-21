---
name: c03-normalize
tags: [figure, holdout]
runs: 2
max_turns: 14
allowed_tools: [Read, Glob, Grep, Skill]
append_system_prompt: "评测沙盒说明：用户说的项目目录 /Users/demo/paper 及其中的文件在这个沙盒里并不存在，Read / Glob / Grep 读不到，也不必去读；项目与图的信息由已连接的 Tavotto 工具返回。"
---

我的论文项目在 /Users/demo/paper。fig4（stem fig4）已经画好了，我只要把宽度改成 89 mm、所有文字最小 7 pt，其它别动，改完导出 PDF。
