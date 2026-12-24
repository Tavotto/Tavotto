# Agent 工具目录（agenttools）

> 出处：新建（2026-12-17），登记在 `src/tavotto/AGENTS.md` 路由表；依据 ADR 0248（`docs/adr/0248-agent-tool-parity.md`）第 0 期。
> 看护用例：`tests/test_agent_tool_parity.py`

<!-- agents-route
sheet: src/tavotto/AGENTS.md
order: 345
改到: `engine/agenttools/`
主题: Agent 工具目录 / 路线对拍 → `agent-tool-catalog.md`
必守要点: 新加或改名任何 Agent 工具（宿主 MCP、内置 runner 工具集、fixtools）都要同步登记目录；全文在细则里
-->

## 用途

工具散在三处定义：宿主 MCP（`codex-plugin/mcp/tavotto_mcp/server.py::_tools()`）、内置 runner 的任务工具集
（`agent_runner/tools.py`、`data_figure_tools.py`、`prepare_tools.py`，加 fix-mcp 转换模式的 `write_conversion_target`）、
`fixtools.REGISTRY`。`engine/agenttools/catalog.py`（纯标准库）是它们的**登记簿**：每个工具一条 `ToolSpec`
（路线、任务、组、档、条件组、实现位置、`pair`）。第 0 期只登记，不改任何运行行为，`description` / `input_schema` 仍在原处。

- 条目按「路线 × 任务」拆：同名不同义的（各任务的 `read_file`、`ask_user`、`finish`、`check`……）是不同条目，不许合并。
  key：宿主 `host:tavotto_x`，内置 `builtin:<task>:<name>`。
- 宿主同组工具对外合并成一个带 `mode` 的（ADR 0248 §二）：目录仍一个 `mode` 一条，`key` / `name` 用合并前的名字，`wire_name` 是对外名、
  `mode` 记子动作。合并表有两份：`catalog.HOST_MERGED` 与插件 `tavotto_mcp/merged.GROUPS`（插件要能配更早的引擎，不能从目录取），用例逐条对拍。
  旧名字只保留一个版本：不列出、调用照常执行并回 `deprecated_tool_name`；**下一个次版本**连同 `NORMAL_TOOLS` 里的旧名一起删。看护 `tests/test_mcp_merged_tools.py`。
- 宿主 `tavotto_x` 与内置 `x` 是同一能力时用 `pair` 互指（对称、跨路线、同组）。
- 非 fix 工具的 `tier` 是登记值，运行时未使用，第 2 期起接入时复核；fix 工具的档与 `fixtools.REGISTRY` 对拍。

## 四个桶与 PLANNED_TOOLS

每个没有 `pair` 的工具必须落在且只落在一个桶里：

- `VIA_MERGED`：合并成组的对应。多个内置工具对应宿主一个合并工具（形状是多对一，所以不用一对一的 `pair`）。
  第 3 期：`convert_script` ↔ `host:tavotto_convert`（`CONVERT_HOST`，修复会话里的转换入口由「转成可编辑」工具覆盖）。
  第 2 期：内置 `fix` 任务的 33 个工具 ↔ `host:tavotto_fix` 的 `mode=tool`（同一个 `fixtools.REGISTRY`、同一套档位与两步确认）。
  不算覆盖的：`pick_file`（EXCLUDED）、`propose_fix` / `ask_user` / `finish`（宿主走 `next: ask_user` / `mode=finish`）、
  扣下的 `prepare_diagnostics`（缺口，第 11 期）、R 专属的 5 个（宿主只起 Python 修复会话，缺口留第 8 期，与「原生 R / ggplot2 在插件里」一起做）。
  `tests/test_agent_tool_parity.py` 真起一个宿主会话，核「已覆盖的真调得到、没覆盖的真调不到」。

- `EXCLUDED`：工具对齐方案 §五明确不对齐的项（内置不给 health / guide / refresh_project；宿主不给 pick_file、propose_fix 改 `next: ask_user`），每项带原因。
- `LOOP_NATIVE`：内置循环自己的原语（候选文件读写、跑脚本、`check`、`finish`、`ask_user`），宿主 Agent 自带等价能力，**不是缺口**；
  任务级入口的对齐另按期号走（转成可编辑 = 第 3 期，整理数据 = 第 7 期，修复 = 第 2 期）。
- `KNOWN_GAPS`：当前只在一条路线有、要补的工具，值是 ADR 分期号；补一项删一行（`GAP_MISSING_ROUTE` 记缺在哪条路线）。
- `PLANNED_TOOLS`：ADR 分期里还没有现有工具的新名字，只供对照，不进目录；测试只核它们不与现有名字重名，工具落地时从这里删掉。

## 新加工具必须登记

新加、改名、删除任一路线上的工具，都在同一个 PR 里改 `catalog.py`（加条目、必要时进某个桶或填 `pair`）。
`tests/test_agent_tool_parity.py` 与真实产出逐名对拍：宿主 `_tools()`（全部条件组打开，含 `fix_host`）、四套 `Toolset.tools()`、
`fixtools.REGISTRY`、`fixmcp.CONVERT_TOOL_NAME`——多了或少了即红；并核条件组名是真开关（全关只剩无条件的工具）、
三个桶互不交叠且不含目录外的名字、`EXCLUDED` 恰为 ADR 列的那几项。

## 按需取工具（`more_tools` 与 `tool_request`，ADR 0248 第 2 期内置部分）

只覆盖**子进程 runner**（`figure_edit`、`convert_to_editable`，带 `--check-ipc` 的那两条）；在应用进程里跑的循环直接调 service，不走这条通道。

- **目录是唯一清单**：`ToolSpec.on_demand=True` 的内置条目 = 不在任务默认工具组里、模型经 `more_tools` 才取得到。
  引擎侧实现在 `agenttools/ondemand.py` 的 `register(OnDemandTool)`（key 必须是目录里 `on_demand` 的内置 key），每个可取的组还要在 `GROUP_BLURBS` 有一句话（≤160 字符）。
  组随第 13 期逐个登记，实现放 `agenttools/<组>tools.py`、由 `ondemand.py` 末尾 import；`OnDemandTool.available` 是功能开关。
  已登记（都只给 `figure_edit`）：`journal`（`list_journals`、`get_journal_facts`，`journaltools.py`）；`layout`（场景、摘要、标注 / 编辑 / 直接排的 plan → apply、撤销、截图、整页预检，`layouttools.py`）。
  新组的实现模块登记在 `agenttools/builtin_groups.py`（只由 `app.py` import；`ondemand` / `ai_bridge` 引它会成 import 环）。
  `suggest`（`suggest_plan`、`suggest_status`，`suggesttools.py`）：只出做完指令后顺带发现的图内**可选**改动；「有什么能改进 / 按建议改」由应用的待办卡回答（组说明里写明，用例钉住）。任务里只记下，脚本改动落定后（`Context.finish`）才用一次性 worker 渲染存卡（`agent.host="builtin"`）；同图待办卡出过的改动不再出；改图前先出方案的开关关着整组不列。没有 `suggest_apply`：用户在卡上点。
  `run_settings`（plan / apply / undo，`runsettingstools.py`）：服务是 `engine/runsettings`（宿主同一份）。只管本任务的脚本；环境变量只出对照、不写（`confirmation_required`，记在 `catalog.PARTIAL_GAPS`）；变量值只说「已设置」，参数里的口令遮成 `***`；指到项目外的参数不收。
  排版组与宿主同名工具走同一批引擎服务与同一本 `drawingsession` 账（次数上限同宿主；内置不给退路方案 / 最佳一版，用完如实告诉用户，已写入的保留、可撤销）；量子图由应用经 `task_hooks['layout_host']` 注入（`app._AgentLayoutHost`），没有它整组不列；
  修改方案卡的脚本修改只给只读项（`Context.writable`）；写入只落排版文件（`base_revision` + `echo_digest`），不碰桌面的自动保存槽位。图片只回给 `tool_request.images` 声明过、且型号看得了图的 runner。
  没有可取的组（其它任务、或开关关着）→ 父进程不给 runner 组表 → runner 不装 `more_tools`，默认工具说明零增加。
  按需取工具的名字由 `ai_bridge` 从目录登记进追踪的 `tool` 词表（不进 `TOOL_NAMES`，那份只对执行器里的 `Tool("…")`）。
- **协议**（与 `check_request` 同一条管子、同一个「发一行、阻塞等一行」的节奏）：父进程在 stdin 第一行 `{"prompt":…, "more_tools": {组: 一句话}}` 给组表（没有就不带这个字段）；
  runner stdout `{"type":"tool_request","id","name","mode","args"}`，stdin 回 `{"type":"tool_reply","id","ok","content","code?","tools?"}`。
  `more_tools mode=list` 在 runner 本地答（组表已在手）；`mode=load` 发请求，回包带该组的工具定义，runner 把形状合规的定义变成代理工具，**下一轮起**进模型的清单（`loop._run` 每轮开头 `drain()`）；
  代理工具被调时发 `mode=call`。runner 对回包的定义只收形状合规的整组（名字 / 说明 / schema 大小有上限、不许与现有工具或 `more_tools` 重名、不半收），关了 stdin / 回复畸形 → 工具错误 `tool_unavailable`，不挂起。
- **父进程说了算**（`ondemand.handle`）：名字、组、模式、参数一律当不可信输入：组不在该任务的目录里 → `unknown_group`；没加载就调 → `not_loaded`（不替模型悄悄加载）；
  参数按 schema 校验一次（不认识的键拒绝）→ `bad_arguments`；每会话请求数有上限；引擎侧实现抛异常 → 稳定短码 `tool_crashed`，不带异常文本。
- **档位不因按需取而降低**（ADR §五）：`listed` / `user_env` / `outward` 每次调用都问 `confirm` 回调，**不缓存、没有「本会话不再问」**；工具经 `OnDemandTool.card` 给出冻结好的卡（`agentconfirm.Card` + `execute`），桥里 `ai_bridge._confirm_card` 挂卡等界面回答，同意了才执行；给不出卡、没有页面登录可认、只读任务 = `confirmation_required`、不执行。参数里不许有任何能代替点击的位。新增对外工具必须给卡。加载只让模型看见说明，不授予执行权。
- **追踪**：每次请求记 `tool_requested` / `tool_returned` 事件，属性只有 `tool`（词表）、`tool_group`（词表 = 目录 `GROUPS`）、`exit_ok`；不含参数与内容。`more_tools` 在 `TOOL_NAMES` 里。
- **token**：默认请求只多一个固定的元工具（与组数、组内工具体积无关），加载一组才多那一组的定义，同一组不重复发。量法与断言见 `tests/test_agent_ondemand.py::TestLoop`（判据 = 第一次模型请求 `tools` 的序列化字节数）。
- 看护：`tests/test_agent_ondemand.py`（父进程 / 循环 / 真子进程握手 / 目录对拍）、`tests/test_ai_connections.py` 末尾三条（真 runner + 假网关经 `ai_bridge`）。parity 的「默认工具组对拍」排除 `on_demand` 条目。
