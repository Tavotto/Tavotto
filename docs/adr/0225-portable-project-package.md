# ADR 0225：便携项目包——封装、检视与安装

日期：2026-11-30 · 状态：**已采纳（2026-11-30 用户裁决）**
**1.0 收敛纪律：这是扩大产品能力的例外。用户 2026-11-30 接手 #2067 时裁决「就这样继续。然后给豁免」，登记在 `docs/1.0-release-readiness.md` §1.8。**
合同：[#1921 `.tavotto` 便携包格式](https://github.com/Tavotto/Tavotto/issues/1921)、[#1922 运行参数导入](https://github.com/Tavotto/Tavotto/issues/1922)；吸收 [#1885](https://github.com/Tavotto/Tavotto/pull/1885) 的 ZIP 校验与安装事务。
相关：[0182 计算图表](0182-svg-computational-chart-editing.md) §4、[0008 本地会话认证](0008-unified-local-session-auth.md)、[0176 拖／粘贴文件进画布](0176-canvas-file-intake.md)（界面只有一个「导入项目包」入口）、
[0211 始终保存](0211-always-saved-project-local-history.md)、[0127](0127-execution-policy-and-unified-retry-guard.md)；同批 [0224](0224-native-r-ggplot2-figures.md)、[0226](0226-canvas-pdf-panel-layers-bookmarks-attachment.md)。

## 问题

用户要把一份排版交给同事或换一台电脑接着看、接着导出。原来的项目包只覆盖普通排版，计算 SVG 的来源、Matplotlib／ggplot2 的 Figure 归档、画布顺序和运行参数建议带不走，
接收方打开后图不一致或根本没有图。#2067 补上这条路，但没有 ADR。

## 决定

1. **一个入口，按内容分流**：界面仍是「导入项目包」。新格式包 `layout.json` 的 `schema = 4`，`package_manifest.json` 带 `kind = "tavotto-package"`、`version = 1`、`document_format = "v4"`；
   没有这个标记的旧包继续走原导入路径，一字不动。容器版本、文档格式、排版 schema 是三条独立的轴，读侧不得用其一推断另一个（合同 #1921）。
2. **三段分开**：封装（`POST /api/package`，排版菜单的「导出项目包」，也可「仅打包当前画布」）、
   检视（`POST /api/package/inspect`，只验证资源关系，不安装不执行）、安装（`POST /api/package/install`，独占发布到一个**新的**项目目录）。
   打开（`/api/package/open`）按内容分流到新旧两条路。
3. **安装只发布资源，正文由原写入路径保存**：安装完成后，用户选择打开该项目，排版经现有保存流程写入工作副本（ADR 0211 的路径）。资源发布与工作副本保存各有回执，互不替代。
4. **运行参数本机优先**：包里的 `execution.runs` 只作「运行参数建议」导入本机登记表；同 ID 冲突、命中本机敏感项、超容量，都是跳过并计数，其余照常导入、安装成功，界面说一句（合同 #1922）。

## 边界

包里有：多画布排版、普通素材、Matplotlib／ggplot2 的 Figure 归档配对、计算 SVG 的来源附件（`chartSource`）、脚本源码成员、已声明的输入字节、运行参数建议。
成员只认 `layout.json`、`package_manifest.json` 和 `assets/`、`scripts/` 两个命名空间，其余前缀一律 `unknown_member`。容量由 `engine/packagebudget.py` 一处定义，消费者不复制数字。

明确不做：

- **不执行包里任何脚本**。归档里的路径与历史执行收据不授予本机运行权限，不继承他机授权，不设本机默认运行配置。
- 不安装缺失依赖。「缺失」只指包内资源缺，不是目标机缺 Python／R 依赖；缺依赖仍走既有的受控依赖修复。
- 不覆盖已有目录；不做路径重定位与「采纳」（`packagerelocation` 属 #1885 待拆分项，合同明确不批准，已从本层剔除）。
- 缺 R 源（目标机没有 R 或没有原脚本）时保留已确认的图形供查看和导出，原生 ggplot2 的图内编辑需要本机运行原脚本。

## 安全边界

- **会话认证**：封装、检视、安装都在 ADR 0008 的同一道会话认证之内，没有无认证入口。
- **`data_dir`**：检视的私有 staging 建在 `config.data_dir()` 下，安装的 stage 建在目标目录的父目录里，随后原子发布；上传的包不进入用户项目，除非安装成功。
- **ZIP 校验**：成员路径语法、NFC／大小写折叠别名键拒重复与文件／目录冲突；六项预算（总字节、成员数、目录字节、正文／清单字节等）超限返回 413；损坏的压缩流落到 `invalid_member`，不再以裸 `zlib.error` 变成 500。
- **用户脚本**：包内脚本只作为项目文件发布，不执行、不改写；用户机器上已有的脚本不受安装影响（安装只写新目录）。
- **重放验证用调用方现有环境**，从不使用包里自带的解释器或 `.venv`。

## 写回事务

安装是「prepare → verify → commit」，commit 之前任一步不过，**目标目录、安装 stage、本机运行参数登记表零改动**：

1. **prepare**：目标必须是绝对路径、父目录真实存在；`inspect_project_package` 报告的缺失资源必须为空（`installation_resources_missing`）；
   `runconfig.validate_portable` 校验运行参数形状、身份、argv、UTF-8（校验前移到发布之前）。
2. **verify**：在 stage 里对每个计算面板调用 `_render_chart_snapshot` 完整重放，`verify` 回调必须可调用（`verification_required`），
   对计算来源缺失报 `chart_source_missing`。反证：跳过重放校验，安装用例随即失败。
3. **commit**：`atomicio.publish_directory_if_absent(stage, destination)` 一次独占发布；之后才落运行参数库。目标已存在（含符号链接）→ **409 `installation_target_exists`**，发布前即拒，零改动。
   发布**之后**的耐久性或配置失败不回滚已发布的目录，响应里带已发布的状态与 `configuration_error`，状态不是就绪时返回 503，由调用方决定后续（合同既有条款）；本机已有同项目元数据时状态为 `needs_review`，仍按成功返回。

## 失败时用户看到什么

- 包超限：413；包损坏、成员不合法、缺资源、重放不过：422，带稳定错误码，界面给一句话。
- 目标目录已存在：409，请换一个新目录。
- 目标父目录不可写、磁盘问题：503「暂时无法安装项目包」，不留半截项目。
- 运行参数与本机冲突或超容量：安装照常成功，提示「跳过了几条」。
- 想看却缺 R 源的原生图：能看、能导出，图内编辑入口给出需要本机原脚本的说明。

## 关闭与回退

不导出、不导入 `.tavotto` 项目包时没有任何变化；旧格式（无 `document_format` 标记、schema 2／3）的包仍走原路径，行为逐字不变。
新格式包在旧版本里会被判为不认识的信封而拒绝，不会被半读。没有运行时开关；回退办法是不再提供新格式的导出（前端「导出项目包」对计算图表排版的分支），导入侧保持。

## 与已有 ADR 的关系

- **0182**：吸收其 §4 的包层，并把「建议」改为已落地的合同；计算 SVG 的来源附件与 RenderCore 重放沿用该 ADR。
- **0008**：全部端点沿用本地会话认证。
- **0176**：只有一个「导入项目包」入口，格式由内容分流。
- **0211**：安装之后的正文保存走它的保存路径；Windows 上恢复列表被短暂占用时保存在锁内重试，持续占用仍返回 503 `session_unavailable` 且保留原记录。
- **0224**：原生 R 图在包里只带归档，不带执行权限，回到另一台机器按 0224 的条件才能继续图内编辑。

## 已知不足与后续

- 安装 stage（`.tavotto-install-*`，建在目标父目录）在正常失败路径由 `finally` 清掉，但进程被强杀时会残留，审查未见启动时清扫。
- stage 由 `mkdtemp` 建出，根目录权限是 0700；发布后项目根目录也是 0700，与用户通常的目录权限不一致，需要在发布前按 umask 调整。
- #1885 里的 relocation／adoption 仍待拆分、另立合同。
- 运行参数的「另机来源」不在界面显示（合同已定）；后续若要追查来源再议。
- 首轮 Windows 后端曾遇一次未能复现的 `503 session_unavailable`，已加锁内重试，原因仍未确认。
