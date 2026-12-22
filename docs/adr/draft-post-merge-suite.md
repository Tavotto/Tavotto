# ADR（草稿，未占号）：主线合入后跑全套检查

日期：2026-12-22 · 状态：**Proposed** · 编号：合入前用 `scripts/dev/adr-reserve.py` 预留后改名。

## 问题

合并组一次约 60 分钟、占 11–12 台 macOS。提速要把一部分腿移出合并组（macOS 后端里与系统无关的用例、
backend-fast 两个 Python 版本、只改界面的 PR 的全套后端），移走之前要先有一处在主线上照样跑全套、并能在红了时
说清从哪坏的。

## 决定

定时对 main 最新提交跑合并组的全套（从 `ci.yml` 生成镜像 workflow），独立的定时裁决器写 commit status、
开 issue、二分，只发信号与建议。规则全文 `docs/rules/ci/post-merge-suite.md`。

## 取舍

* 生成镜像而不是 `workflow_call` 复用：不改合并队列自己的定义，代价是一份大生成文件。
* 定时轮询而不是 `workflow_run`：后者不在已批准的事件闭集里。
* 每 3 小时而不是每个提交：macOS 并发要留给合并队列；代价是定位靠二分，发现最迟约 5 小时。
* 第一版不自动暂停入队、不自动撤回。
