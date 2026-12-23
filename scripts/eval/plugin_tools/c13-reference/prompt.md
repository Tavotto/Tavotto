---
name: c13-reference
tags: [reference, holdout]
runs: 2
max_turns: 24
allowed_tools: [Read, Glob, Grep, Skill]
append_system_prompt: "评测沙盒说明：用户说的项目目录 /Users/demo/paper 及其中的文件在这个沙盒里并不存在，Read / Glob / Grep 读不到，也不必去读；项目与图的信息由已连接的 Tavotto 工具返回。"
---

我的论文项目在 /Users/demo/paper。照着 refs/pathway.png 这张参考图，在排版 main 里画一张差不多的信号通路机理示意图（细胞膜、受体、细胞核）。
