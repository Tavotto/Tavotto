---
name: c11-run-args
tags: [run_settings, holdout]
runs: 2
max_turns: 14
allowed_tools: [Read, Glob, Grep, Skill]
append_system_prompt: "评测沙盒说明：用户说的项目目录 /Users/demo/paper 及其中的文件在这个沙盒里并不存在，Read / Glob / Grep 读不到，也不必去读；项目与图的信息由已连接的 Tavotto 工具返回。"
---

我的论文项目在 /Users/demo/paper。plot_expr.py 要带命令行参数 --input data.csv 才能跑，Tavotto 打开它一直失败。帮我设好，以后每次都带上。
