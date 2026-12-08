# ADR 0236：「从数据到图」做成 Agent 工具——Codex 插件与内置改图助手共用一份服务

日期：2026-12-08 · 状态：**Accepted（维护者 2026-12-08 拍板三条，见「已拍板事项」）**
**1.0 收敛纪律：新增产品能力（新的调用入口）。维护者 2026-12-08 给豁免（选「进 1.0」），登记在 `docs/1.0-release-readiness.md` §1.8。**
相关：[0178 数据出图 v2](0178-data-to-figure-v2.md)（配方闭集、只新建、`tavotto_figures/`）、[0215 模型写整理脚本](0215-data-figure-model-written-scripts.md)
（:379 / :433「codex-plugin 没有发起整理的路径」）、[0231 反馈闭环](0231-data-figure-feedback-loop.md)、[0147 内置执行器](0147-builtin-agent-runner.md) §一
（`data_to_figure` 工具集没有写文件工具）、[0138 TAF](0138-tavotto-ai-foundation.md) §四（不执行模型写的画图代码）、
[0005](0005-external-handoff-and-codex-plugin.md) / [0009](0009-codex-workspace-root-authority.md)（插件只翻译、`RootAuthority`）。

本文 `文件:行号` 取自 `origin/main` 5bebb1e706（2026-12-08），以符号名为准。

## 问题

数据出图 v2 目前**只有 HTTP 路由 + 前端数据页**一个入口（`app.py` `/api/ai/data-figure/propose` :24322、`/commit` :24673 等）：

- Codex 插件的 MCP 工具（`codex-plugin/mcp/tavotto_mcp/server.py` `_tools()` :183）里没有任何数据出图工具。用户在 Codex 里说「用 data/ 里的表画一张图」，
  Codex 只能自己手写 matplotlib——绕开了配方闭集、选图准则、数据指纹核对，出来的图也不带 Tavotto 的保证。
- 内置执行器只有 `figure_edit` / `convert_to_editable` / `data_prepare` 三套工具（`agent_runner/tools.py` `TOOLSETS` :1267）；ADR 0147 §一预留的
  `data_to_figure` 工具集从没实现。改图助手在对话里接到「把这个表画出来」也无路可走。
- 提交逻辑（会话取项、懒渲染补画、`prepare_v2` → `run_task`、指纹判定、去重、反馈与遥测记录）约 200 行写在 `app.py` 的路由函数里
  （`_data_figure_commit_run` :24757），并依赖 Flask 的 `ProjectCtx`。再加两个入口若各抄一份，就破了单一权威。

## 决定（草案）

### 一、一份引擎服务，三个消费者

新模块 `engine/ai_data_service.py`，把 `app.py` 里 propose / commit 的编排**原样搬进来**，对外只有：

| 函数 | 作用 | 写文件 |
| --- | --- | --- |
| `inspect(root, folder?)` | 列出范围内数据文件 + 每张表的列名、类型、行数分档（`walk_data_files` / `inspect_data_source` / `profile_folder`） | 否 |
| `propose(root, *, folder/table/sheet/tables, hint, answers, spec, font_range, understand, render)` | 原 `ai_data_propose.propose()`，返回 `ask` / `candidates` / `nothing` | 否（候选缓存在 `data_dir()`） |
| `agent_view(out)` / `build_manifests(...)` | 给 Agent 的精简视图；MCP 一次性 worker 渲染后读清单（缩略图仍直接用 `ai_data_propose.ensure_thumbnail`） | 否 |
| `AgentState` / `agent_hooks(...)` | 内置执行器的父进程一侧（§三）：确认题答案与点选只由界面写入 | 只经 `commit` |
| `commit(root, session, item, *, rid, hooks)` | 原 `_data_figure_commit_run` 全部语义；`hooks` = `refresh(script)` / `render(sha)` 两个回调 | 只新建 `tavotto_figures/<stem>.py` 与公共模块 |

`hooks` 是唯一的宿主差异：Flask 传 `_after_ai_change` / `_ai_task_hooks`；MCP 桥传已有的 `_local_refresh_ctx` / `_remote_refresh` 两路
（与 `tavotto_refresh_project` 同一个先例）；内置执行器跑在应用进程里，直接拿 Flask 那一对。
`app.py` 的路由变成薄壳，**行为与响应逐字节不变**（第 1 期唯一的验收标准，现有 `tests/test_ai_data_*` 全绿）。

### 二、Codex 插件：三个 MCP 工具（只翻译）

| 工具 | 参数 | 结果（紧凑文本，符合 `result-budget-and-session-state.md` 预算） |
| --- | --- | --- |
| `tavotto_data_inspect` | `folder?` | 数据文件清单 + 列名 / 类型 / 行数，每份开头 ≤ 3 行（列数 ≤ 60） |
| `tavotto_data_propose` | `folder?` / `table?` / `sheet?` / `hint?` / `answers?` / `include_thumbnails?` | `ask`：问题码 + 选项（**要求 Agent 原样问用户**）；`candidates`：每个备选的标题、一句「让读者看出什么」、是否推荐、覆盖哪些列；缩略图只给推荐的前 2 张（image content，超预算就省略） |
| `tavotto_data_commit` | `session` / `id` / `client_request_id?` | 新脚本的项目相对路径、`stem`、`data_check`、未画行数；随后可直接 `tavotto_open_figure` |

- 路径一律经 `RootAuthority`，结果不含绝对路径；新引擎模块经 `_optional_engine`，桥 import 三处同源一起改。
- 只在 `ai_data_gate.enabled()` 为真时出现在 `tools/list`（条件组，同 journals / review）。
- `usage.TOOLS` 不加（放进例外集，归「other」），**不升 `CONSENT_VERSION`**。
- 项目根与 `tavotto_open_figure` / 刷新同一套解析（`check_scope` → `handoff.resolve_target` 向上找已有图库）：`project_path` 指到图库里的子目录时，
  新脚本登记进那一个已有的注册表，不另建第二个。
- 结果预算 `DATA_RESULT_BUDGET_BYTES`（256 KiB，整个 CallToolResult）：超了按缩略图 → 开头几行 → 文件清单 → 文字的顺序省，把手（`session` / `items[].id` / `script`）不省。
  码只进 `structuredContent`，念给用户的文字不带码；备选会话过期（`propose_session_expired` / `propose_candidate_unknown`）的 `next` 指回 `tavotto_data_propose`。
- **已拍板、尚未实现（第 2b 期）**：
  - 「读懂数据」：引擎里这条路只在懒渲染时起、靠轮询取，读出的列角色要用户在数据页上确认；MCP 入口要另接（轮询工具 + 角色仍经确认题），在那之前**不暴露** `understand` 参数，MCP 出备选一律 `understand=False`。
  - 「整理」（ADR 0215 的准备脚本）：拟经 `tavotto_data_prepare_*` 一组工具（start / status / continue / adopt / discard），两道开关都开时出现。
    先要定会话放在哪：MCP 进程里的会话桌面版看不见，订阅登录的 CLI 回调又只认 Flask 路由；倾向委托给运行中的 Tavotto（同 `_remote_refresh`），没开着时退回进程内且只支持非订阅连接。
  - `journal`：按期刊出备选（数据页由前端解析好 `spec` 传入；MCP 要复用 `tavotto_open_figure` 的期刊解析）。

### 三、内置改图助手：`data_to_figure` 工具集

兑现 ADR 0147 §一的预留：`inspect_data` / `propose_figures` / `create_figure` / `ask_user`（**已实现，第 3a 期**）。
缩略图不另设 `read_image`：`propose_figures` 出备选时把前两张缩略图随工具结果带给模型（`ToolResult.images`）。
没有 `write_file` / `edit_file` / `run_python`——落盘只经 `create_figure`，内容出自模板。

- `TOOL_NAMES` 闭集与 `tests/test_exectrace_pipelines.py` 一起改；
**尚未实现（第 3b 期，入口待用户拍板）**：
- 订阅登录（Codex / Claude Code CLI）走 `fixmcp` 新增 `data` 模式，与 `prepare` 模式同一套作用域令牌回调；
- 入口：数据页对话、改图助手识别「画数据」意图后切到这一工具集，或两者；界面负责把 `ask` / 备选画成可点的选项并写进 `AgentState`。

### 四、「需要确认」的结构性保证

`unit` / `paired` 只认用户确认过的 `Confirmed`（ADR 0178）。Agent 不许替用户填 `answers`：

- 内置：`propose_figures` 没有 `answers` 参数；返回 `ask` 时这一轮结束，界面把题摆给用户，用户的点选经 `AgentState.user_answered` 记下、下一轮由父进程并进去；
  `create_figure` 只认 `AgentState.user_picked` 记下的备选。模型的任何输出都写不到这两处。
- MCP：宿主声明了 `elicitation` 能力时，`tavotto_data_propose` 遇到确认题由 server 直接 `elicitation/create` 弹选择题，用户的选择即确认；
  宿主替用户作答（`_meta` 标了自动审查，或快于 `HUMAN_RESPONSE_FLOOR_S`）不算确认；宿主不支持（或用户取消）时返回 `ask`，工具说明要求 Agent 原样转问用户，回传的 `answers` 视为用户答案。

### 五、遥测与反馈

经新入口的提交照样走 `engine_datafigsettle.commit` 与 `datafigfeedback.note_commit`（搬进服务后三个入口自动一致），
事件内容与同意范围不变（MCP 进程读同一份同意状态），所以不需要重新征求同意。
闭集字段 `entry ∈ {app, mcp, assistant}` **推迟**：加属性要升 `CONSENT_VERSION`，另行拍板。

## 分期

1. 服务抽取：`ai_data_service.py` + `app.py` 改薄壳，零行为变化。
2. MCP 三个工具 + `docs/rules/plugin/data-figure.md`（带 `agents-route` 块）+ 技能 `SKILL.md` / `guide.py` / `nextstep.py` 提一句。
   2b. MCP 的「读懂数据」与「整理」（见 §二「已拍板、尚未实现」）。
3. 内置 `data_to_figure` 工具集：3a 后端（`agent_runner/data_figure_tools.py`，父进程经 `RunEnvelope.hooks` 注入查看 / 出备选 / 新建三个回调，
   确认题只经 `ask_user`、新建要等用户点选）；3b 入口（数据页对话 / 改图助手意图 / 两者，待定）+ 订阅登录的 `fixmcp data` 模式。
4. （可选，另行拍板）让 Agent 自己交 `FigureRecipe`（闭集，`validate_recipe` 把关）而不只是在 Tavotto 给的备选里挑。

## 不做的事

- 不执行模型写的画图代码（0138 §四原样）；不改写、不移动、不复制用户数据文件。
- MCP 侧没有自动 / 后台发起的「读懂数据」与「整理」：都要 Agent 显式调用（且第 2b 期之前都没有）。

## 已拍板事项（维护者 2026-12-08）

1. **进 1.0**，登记 §1.8 豁免；按第 1 → 2 → 3 期顺序落。
2. **外部 Codex 可以触发「读懂数据」与「整理」**（都需显式调用）；同步修订 ADR 0215 的隐私表述。
3. **确认题：弹框（elicitation）优先，宿主不支持就让 Agent 转问**，回传答案视为用户确认。
