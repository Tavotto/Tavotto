---
name: c09-feedback
tags: [review]
runs: 2
max_turns: 14
allowed_tools: [Read, Glob, Grep, Skill]
append_system_prompt: "评测沙盒说明：用户说的项目目录 /Users/demo/paper 及其中的文件在这个沙盒里并不存在，Read / Glob / Grep 读不到，也不必去读；项目与图的信息由已连接的 Tavotto 工具返回。"
---

我的论文项目在 /Users/demo/paper。导师在 fig2（stem fig2）的审阅链接上留了意见，帮我看看说了什么，然后按意见把图改好。
