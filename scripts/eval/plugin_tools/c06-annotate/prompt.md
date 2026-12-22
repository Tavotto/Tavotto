---
name: c06-annotate
tags: [layout]
runs: 2
max_turns: 14
allowed_tools: [Read, Glob, Grep, Skill]
append_system_prompt: "评测沙盒说明：用户说的项目目录 /Users/demo/paper 及其中的文件在这个沙盒里并不存在，Read / Glob / Grep 读不到，也不必去读；项目与图的信息由已连接的 Tavotto 工具返回。"
---

我的论文项目在 /Users/demo/paper。排版 main（layouts/main）里，给 (b) 那条红色的 treated 曲线最高点加一个箭头标注，文字写「峰值」。
