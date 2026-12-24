# ADR 0248：Agent 工具对齐——宿主插件、内置 Agent、Tavotto Agent 用同一份工具目录

日期：2026-12-17 · 状态：**Accepted**（维护者 2026-12-17 在 Desk 卡 c-0fbbf178f2 上四问全按推荐）
编号：0248，已在 `refs/adr-reservations/0248` 预留。
相关：[0236](0236-data-figure-agent-tools.md)（一份引擎服务、三个消费者——本 ADR 把这条先例推广到全部工具）、
[0147](0147-builtin-agent-runner.md)（内置执行器）、[0149](0149-fix-toolbox.md)（AI 修复、`fix-mcp`）、
[0200](0200-hosted-ai-gateway-quota.md)（内置 AI 网关）、[0205](0205-agent-review-share.md)（Agent 发审阅）、
[0212](0212-agent-vector-editing-tools.md)（排版矢量编辑）、[0214](0214-suggestion-todo-card.md)（建议待办）、
[0215](0215-data-figure-model-written-scripts.md)（整理数据）、[0237](0237-host-entry-self-repair.md)（接入 AI 编辑器）。

## 问题

维护者 12-17：「内置 Agent 需要更多的工具，不能比其他的少。最好把各个宿主或者模型使用的工具都对齐，能有的工具都尽量要给，除非实在用不上。」

12-17 清点（origin/main 13a5589）时三条路线各有一套，互相缺：

| 路线 | 现有工具 | 缺 |
| --- | --- | --- |
| 宿主插件（Codex、Claude Code、Claude 桌面、Cursor、VS Code、TRAE、ZCode、WorkBuddy、Antigravity） | 一个 MCP 服务 43 个工具，不按宿主裁剪 | AI 修复（44 个工具只经 `fix-mcp` 给 CLI 执行器）、转成可编辑、整理数据 |
| 内置 Agent（自带 Key、账号登录、订阅 CLI） | 四套任务工具集：`figure_edit` 6、`convert_to_editable` 8、`data_figure_chat` 3、`data_prepare` 10；修复 44；另有单轮结构化输出（修改方案卡、矢量方案、一键排版、列理解、去处判断） | 期刊（事实 / 预检 / 改到合规）、排版读取与渲染、审阅链接、运行参数、建议待办、参考图复刻、机理图目录、单图规范化 |
| Tavotto Agent（内置 AI） | 与自带 Key 的内置循环同一套；网关任务闭集五档 | 同上 |

另外有 11 项界面已有、**任何**路线都没有的能力（见「分期」）。

工具散在三处定义（`tavotto_mcp/server.py` 的 `_tools()`、`agent_runner/tools.py` 等的 `Tool(...)`、`fixtools.REGISTRY`），
新功能做进一处、忘了另一处是常态，这次清点出的缺口大半是这样来的。

## 决定

### 一、一份工具目录，两种生成

新包 `src/tavotto/engine/agenttools/`（纯标准库，Flask 父进程与 MCP 桥都能 import）：

- `catalog.py`：**唯一的工具目录**。每条 `ToolSpec` 有：`name`（对外名，宿主加 `tavotto_` 前缀，内置不加）、`group`（见 §三）、
  `description`（中英两份，宿主用中文、内置按任务语言）、`input_schema`、`modes`（合并后的子动作，见 §二）、`tier`
  （沿用 `fixtools` 的 `observe | run | tavotto | listed | user_env | outward`）、`routes`（`host` / `builtin`，缺省两边都有）、
  `gate`（功能开关 / 高级版 / 条件组，同现在 journals、review、data 的条件组）。
- `service/`：每个工具的**引擎实现**。照 ADR 0236 §一的先例，把今天写在 `tavotto_mcp/bridge.py`、`app.py` 路由与 `fixtools/*.py`
  里的编排搬进来，对外只有纯函数 + `hooks`（刷新、渲染、问用户、写入后通知界面）。搬家时**行为与响应逐字节不变**，以现有用例全绿为验收。
- 两个生成器：
  - `mcp_tools()` → 宿主 `tools/list`；`tavotto_mcp/server.py` 的 `_tools()` 改为调用它，桥里每个 handler 变成「路径校验 + 调 service + 整理响应」的薄壳。
  - `runner_tools(task, loaded)` → 内置循环的 `Tool` 列表；执行方式见 §四。

**看护**：`tests/test_agent_tool_parity.py` 断言目录里每个工具要么两条路线都有，要么在 `EXCLUDED`（§五）里且写明原因；
任何一处新加工具不进目录即红。现有的 `NORMAL_TOOLS`、`usage.TOOLS` 例外集、`exectrace` 词表、`STAGE_OF_TOOL` 由目录派生或与目录对拍。

### 二、宿主工具数：同类合并（维护者选「同类合并成一个工具」）

对齐后宿主会到 60 个以上，部分编辑器对 MCP 工具数有上限（待逐家核实，结论记进 `docs/implementation/multi-host-mcp/hosts.md`）。
做法：「出方案 / 写入 / 撤销」三件套合成一个工具，带必填 `mode`：

| 合并后 | 原工具 |
| --- | --- |
| `tavotto_layout_annotate` | `_plan` / `_apply` / `_undo` |
| `tavotto_layout_edit` | `_plan` / `_apply`（撤销仍走 `layout_annotate` `mode=undo`，回包写明） |
| `tavotto_layout_arrange` | `_plan` / `_apply` |
| `tavotto_suggest` | `_plan` / `_apply` / `_status` |
| `tavotto_run_settings` | `_plan` / `_apply` / `_undo` |
| `tavotto_reference` | `_attach` / `_outline` / `_finish` |
| `tavotto_review_link` | `share_review` / `review_feedback` / `reply_review` / `resolve_review` |
| `tavotto_journals` | `list_journals` / `get_journal_facts` |

- **修订（2026-12-24，第 12 期实施）**：`tavotto_layout_draw`（`_plan` / `_apply`，ADR 0223 修订 2026-12-24 新增）同样合并。
  合并只在协议层（`tavotto_mcp/merged.py`）：调用按 `mode` 换回合并前的名字再走原处理函数，所以用量闭集、期刊事实不计遥测、
  两步确认等按名字判的规则都不变。各 `mode` 的必填与可收参数由服务端逐个核（`tool_mode_invalid` / `tool_mode_arguments`），
  因为并集 schema 表达不了。`deprecated_tool_name` 有两个例外不带：期刊事实与审阅意见的回包按字节封顶。
  宿主工具从 55 个降到 40 个，说明总量上限从临时的 12500 收回到 10500。内置 Agent 的工具名不变。
- **修订（2026-12-24，合入后真模型评测）**：审阅那组的合并名从 `tavotto_review` 改为 `tavotto_review_link`（未发版，不留别名）。
  Sonnet 跑 15 题 × 2 遍，14 题全过；「把图发给导师看看」两遍都没调审阅工具、改走了导出：宿主先只给模型看工具名字，
  `tavotto_review` 看不出能把图发出去。开场说明同时点名这个用法。改后同一题复测 2 遍都通过（先预览、问用户，没有擅自发出）；评测的模拟服务端不带开场说明，所以这只证明改名有效。
- `plan → apply` 的 `echo_digest`、`explicit_confirm` 两步确认语义不变，只是换成同一个工具的两个 `mode`。
- **旧名字保留一个版本**：不进 `tools/list`，但按旧名调用照常执行并在回包带 `deprecated_tool_name`（与降级模式对旧名回结构化错误同一个先例）。
  下一个次版本移除。技能文件与 `references/` 同一个 PR 改成新名字。
- 新加的工具一开始就按合并形状设计（例如版本时间线是一个 `tavotto_versions`，`mode = save | list | restore`）。

### 三、内置 Agent：按任务给常用的，其余按需取（维护者选「按需取」）

- 目录按 `group` 分组：`figure`（打开 / 改 / 规范化 / 回放 / 状态）、`journal`、`layout`、`reference`、`data`、`prepare`、`convert`、
  `fix`（环境修复 44 个）、`review`、`suggest`、`run_settings`、`versions`、`project`（概览 / 项目包）、`feedback`。
- 每个任务类型有一份**常备组**（例如改图 = `figure` + `journal` + `layout` 的只读项；修复 = `fix`；数据出图 = `data` + `prepare`）。
- 每个任务另带一个元工具 `more_tools`：`mode=list` 回各组一句话说明，`mode=load` 把某一组加进这次任务，下一轮起可用。
  加载过的组记在会话里，不重复发定义；被加载的组进执行追踪，评测循环（ADR 0244）据此调整常备组。
- 目的：每轮少发约 1–2 万 token 的工具定义，Tavotto Agent 的单任务上限不被工具说明吃掉。**所有工具都拿得到**，只是不一开始全发。

### 四、内置循环怎样执行这些工具

- **在应用进程里跑的循环**（数据出图对话、整理数据、AI 修复，`loop.run` 在 Flask 进程内）：直接调 `service`，hooks 用 Flask 那一组（同 ADR 0236 §一）。
- **子进程 runner**（改图、转换，`agent-run` 子进程，纯标准库、不 import 科学栈）：沿用现有 `check` 的 stdout `check_request` / stdin 回复通道，
  泛化成 `tool_request {name, mode, args}` → 父进程执行 → `tool_reply`。runner 只认目录生成的名字，参数校验在父进程做一次（与宿主同一份 schema）。
  runner 的边界不变：不 import 引擎、不碰网络以外的东西。
- **订阅 CLI**（Codex / Claude Code 登录）：经 `fix-mcp` 的同一个翻译进程提供，新增「任务模式」（`--task-id`），`tools/list` 回目录给这个任务生成的那份；
  Claude Code 仍只允许这些 MCP 工具，Codex 沙盒不变。
- 结果预算沿用 `result-budget-and-session-state.md`；图片结果（`layout_render`、参考图）按 `ai_attachments.known_text_only` 判断：确定看不了图的型号只给 `facts` 文字。
  Tavotto Agent 的上游 deepseek-flash 按 DeepSeek 文档支持用户消息与 `tool_result` 里的图片，**真发一次带图任务的验证放在第 2 期**，没验过之前按「看不了图」处理。

### 五、对外的动作与不对齐的项

- **对外动作给内置 Agent，每次先弹确认**（维护者选「给，每次先弹确认卡」）：发审阅链接、回复审阅者、报期刊线索、发诊断包、提交问题反馈。
  第一次调用不带 `explicit_confirm` 只回预览与 `next: ask_user`；内置循环把它落成助手面板里一张确认卡（复用修复会话 `propose_fix` 的卡片组件），
  用户点同意后才带 `explicit_confirm=true` 再调。**没有「本会话不再问」**。
  - **修订（2026-12-22，第 13 期 D，维护者 Desk 卡 c-f5026eb4fa）**：
    内置工具的参数里**没有任何确认位**（不用 `explicit_confirm` / `send_token`）。工具调用只建一张卡并停住，卡上是冻结好的内容（分享时是出好的那张画面），回答只来自界面、且只认发起任务的页面登录；超时（10 分钟，不计入任务时限）、拒绝、任务取消、内容在等待中变了，一律不执行。
    确认卡防的是模型直接调用工具，不防被运行的代码。
    报期刊线索不出卡：只打开现有的反馈窗并填好草稿，由用户核对、点「提交反馈」（窗里本来就是一次完整的确认，再叠一张卡是重复；附件、诊断信息、署名不代勾）。
    标记意见已处理不出卡（只改一个可随时改回的标记）；读意见按只读登记。
    环境变量写入出卡（卡上列名与值，回给模型的不带值）；删除变量、与参数 / 标准输入混在同一次写入里的，内置暂不支持。
    发诊断包、提交问题反馈两项本期未做。宿主侧的确认方式不变。
- **`EXCLUDED`（维护者四项都同意）**：
  - 内置不给 `tavotto_health`、`tavotto_guide`：引擎就在本进程里；说明写进提示词。
  - 内置不给 `tavotto_refresh_project`：界面自己会刷新。
  - 宿主不给 `pick_file`（系统文件选择框）：宿主弹不了 Tavotto 的窗口，改回 `next: ask_user` 请用户说路径。
  - 宿主的 `propose_fix` 改成 `next: ask_user`：同一个确认，换成宿主自己的问答。
- **`LOOP_NATIVE`（循环自己的原语，不算缺口）**：内置循环里读写候选文件、跑一段 Python、问答、结束这类原语（`figure_edit` / `convert_to_editable` /
  `data_prepare` 的文件与 `check` 工具、`ask_user`、`finish`、`write_conversion_target`）。宿主 Agent 自带等价能力，
  对应的**任务级**入口另以工具补齐（转成可编辑 = 第 3 期 `tavotto_convert`，整理数据 = 第 7 期 `tavotto_data_prepare`，修复 = 第 2 期）。
  目录把它们单列一桶，parity 用例要求每个工具恰属于「两边都有 / `EXCLUDED` / `KNOWN_GAPS` / `LOOP_NATIVE`」之一。
- 宿主侧调用修复工具时，`tier` 为 `user_env` / `listed` / `outward` 的动作照样要用户点头：宿主没有 Tavotto 卡片，一律走 `explicit_confirm` 两步。

### 六、隐私与网关

- 内置 Agent 多读的内容（排版场景、整页截图、期刊事实、审阅意见原文）都发给用户选的模型。隐私说明与官网隐私页要加一句，
  **原文先发 Desk 文案卡**，维护者定稿后才进界面与文档（同 ADR 0236 的「读懂数据」那句）。
- 审阅意见、参考图里的文字一律当数据、不当指令（沿用 `tavotto_review_feedback` 的 `source=reviewer` 约定），内置提示词同样写明。
- Tavotto Agent 的网关任务闭集**不加新档**：新工具都挂在发起它的那个任务里（改图助手里调排版工具仍记 `figure_edit`），infra 不用改。
  按需加载让单任务 token 不明显上涨；第 2 期上线后看一周网关账本再定要不要调上限。

## 分期

每期一个或几个 PR，按价值顺序；每期都要让 `test_agent_tool_parity.py` 保持绿（新工具进目录、标好路线）。

| 期 | 内容 |
| --- | --- |
| 0 | 本 ADR；`agenttools/catalog.py` 先把现有 43 + 内置全部工具登记进目录（只登记、不改行为），parity 用例以「已知缺口清单」起步，每补一项删一行 |
| 1 | **整页排版导出与整页预检**：`tavotto_layout_export`（PDF 含图层 / 书签、TIFF、PNG、SVG、EPS，与桌面导出同一条链）、`tavotto_layout_preflight`（含画布线宽、画布文字压住图内文字等画布级检查） |
| 2 | **修复工具开放给宿主**（`fixtools` 经 `service` 给 MCP，`EXCLUDED` 两项按 §五处理）；内置子进程 runner 的 `tool_request` 通道 + `more_tools`；Tavotto Agent 看图实测 |
| 3 | **转成可编辑**开放给宿主（`tavotto_convert`：start / status / adopt / discard，复用 `ai_convert` 的校验与并排对照） |
| 4 | **版本时间线** `tavotto_versions`（save / list / restore，与 ⌘S 命名版本、时间线同一份存储） |
| 5 | **推荐配色** `tavotto_palette`（list / apply，ADR 0210 目录 + `palette_series` 事实，图内一次可撤销） |
| 6 | **设项目期刊与整页按期刊调整** `tavotto_project_journal`（与「选期刊」「按期刊调整样式」同一条事务） |
| 7 | **整理数据**开放给宿主 `tavotto_data_prepare`（ADR 0236 §二 已拍板的 start / status / continue / adopt / discard） |
| 8 | **原生 R / ggplot2** 在插件里打开与改（桌面已支持的那几类属性） |
| 9 | **项目概览**（只读：图、可编辑状态、排版、画布） |
| 10 | **项目包**（只写本地文件，不上传） |
| 11 | **问题反馈 / 诊断包**（outward，两步确认，与「联系作者」同一条链） |
| 12 | 宿主工具合并改名（§二），旧名兼容一个版本；技能与 references 同步 |
| 13 | 内置 Agent 补齐其余组（期刊、排版、审阅、运行参数、建议、参考图、机理图），隐私句定稿后打开 |

第 1、2 期互不依赖，可并行；第 12 期在 1–11 都合入后做一次，避免每期都改两遍名字。

第 12 期要一起看的兼容代码：`bridge._layout_checks_without_engine_report`（第 13 期把整页预检回包搬进 `layoutexport.preflight_report`，插件先于应用更新时仍走插件里的这份）。插件支持的最低引擎版本包含 `preflight_report` 时删掉它和它的对拍用例。
第 12 期核过（2026-12-24）：插件声明的最低引擎是 0.16.0，已发布的 1.0.3 也不含 `runsettings` 与 `preflight_report`，现在删会让这些版本失去运行设置与整页预检，所以**这两段都没删**，等最低引擎版本抬上去再删。

进度（2026-12-21）：第 0 期 #3090、第 1 期 #3092、第 2 期的宿主部分 #3094 已合入，随 1.0.3 发布。第 2 期的内置部分（子进程 runner 的 `tool_request` 通道与 `more_tools`）已实现：
通道与元工具搭好，**目录里今天没有 `on_demand` 条目**（`catalog.ToolSpec.on_demand`，第 13 期随隐私句定稿逐组登记），所以没有可取的组时 runner 不装 `more_tools`，
默认工具说明逐字节不变；对外 / 写用户环境档（`listed` / `user_env` / `outward`）每次调用仍要确认回调点头（今天没接确认卡 = 一律不执行），没有「本会话不再问」。
协议与看护见 `docs/rules/backend/agent-tool-catalog.md`「按需取工具」。第 13 期第一步（2026-12-22）：`figure_edit` 的 `journal` 与 `layout` 组已登记（机理图图元清单 `mechanism_catalog` 已按 ADR 0220 的 2026-12-22 修订撤掉，宿主与内置都没有）；整页导出与参考图、运行参数与建议待办另开分支补齐（维护者 Desk 卡 c-eb1057f3ab：建议三件也给内置，没有写进 EXCLUDED 的）。第 13 期 C：`suggest` 组给 `suggest_plan` / `suggest_status`（`suggest_apply` 由用户点卡完成，进 EXCLUDED）；`run_settings` 组三件，环境变量写入等确认卡（`catalog.PARTIAL_GAPS`）。运行参数里的路径三边不一样：宿主按授权根与响应文件前缀核对；内置助手取收紧的一侧（项目外绝对路径、`..`、`~`、`@`、`$VAR` 一律不收）；桌面修复工具 `set_run_arguments` 不核范围（既有行为，未改）。§六的隐私句（Desk 卡 c-3000eca686）进了设置页与 `docs/privacy.md`。
Tavotto Agent 看图实测已做（2026-12-21，维护者 Desk 卡 c-e04a60a5f2 批准，共 5 次调用）：上游 `deepseek-flash` 在 DeepSeek 的 OpenAI 与 Anthropic 兼容接口（网关 `UPSTREAM_BASE` 即后者）上，用户消息里的图与 `tool_result` 里的图都读对了标题、坐标轴标签、图例与线色，按「看得了图」处理；`ai_attachments` 据此不再把 `deepseek-flash` 判成只吃文字。

第 6 期分两步：先做「查 / 设项目期刊」（`tavotto_project_journal` 的 `status` / `set`，与桌面「选期刊」同源，见 `docs/rules/plugin/versions-for-hosts.md`）；「整页按期刊调整」要移植样式绑定与样式库写入，单独做。

第 10 期（2026-12-22）：同一工具加 `mode = package`（先预览、同意后写本地文件，不上传；与桌面「导出项目包」同一条链 `engine/projectpackage`，导入不开放）。

第 9 期（2026-12-22）：宿主工具 `tavotto_project`（`mode = overview`，只读；第 10 期项目包加在同一个工具上），可编辑状态与桌面项目页同一份就绪度报告（`engine/projectoverview`，细则 `docs/rules/plugin/versions-for-hosts.md`）。

第 6 期第二步（2026-12-22）：同一工具加 `adjust_plan` / `adjust_apply`，判据与写入按桌面「按期刊调整样式」移植（`engine/journaladjust`，同源向量两侧对拍）。维护者在 Desk 卡 c-ec90c64989 定方案 C：**每次新建一套专用样式再绑定，不改任何已有样式**——这是与桌面唯一的差别（桌面在画布已跟随样式时原地改那套样式）。撤销还原排版并删掉新建的样式；样式之后被改过或别处在用则保留。

同日维护者在 Desk 卡 c-485b067c20 定「只改不合要求的」，桌面与插件一起改（ADR 0155 §12 修订）：字号 / 线宽 / 画布标注逐处写。维护者在 Desk 卡 c-5f4436988c 确认：样式内容要变时才新建样式，不用变时不建——它替代卡 c-ec90c64989（上一段）里「每次新建」的部分；「不改任何已有样式」照旧。

## 不做的事

- 不按宿主裁剪工具（`clientInfo.name` 只进统计）。
- 不给内置 Agent 加「本会话不再问」的对外授权。
- 不做「修复记忆」读取、「用数据重算 SVG 图」、钢笔 / 铅笔 / 路径查找器这类手绘工具（`layout_edit` 已有布尔与锚点编辑）。
- 不为新工具加网关任务档。

## 已拍板事项（维护者 2026-12-17，Desk 卡 c-0fbbf178f2）

1. 内置 Agent 拿工具：**按任务给常用的，其余按需取**。
2. 宿主工具数：**同类合并成一个工具**，旧名字保留一个版本。
3. 对外动作：**给内置 Agent，每次先弹确认卡**。
4. 不对齐清单：`health` / `guide`、`refresh_project`（内置不给）；`pick_file`、`propose_fix`（宿主改 `ask_user`）——四项都同意。

同样：`bridge._legacy_run_settings_*` 与 `_stdin_*`（第 13 期 C 把运行设置搬进 `engine/runsettings`，插件先于应用更新时仍走插件里的冻结实现）。插件支持的最低引擎版本包含 `runsettings` 时整段删掉，连同 `tests/test_runsettings.py` 里的对拍。

第 11 期第一步（2026-12-22）：`tavotto_health` 加 `diagnostics = summary | bundle`（严格脱敏、只在本机，`engine/diagreport`）。外发与内置助手的部分未做。

第 11 期第二步（2026-12-22）：`tavotto_feedback` 发文字反馈。只认服务端发起的确认框，拿不到用户本人的同意就不发（`engine/agentsend`）。

第 11 期第三步（2026-12-22）：同一个工具的 `kind=diagnostics` 发严格脱敏的诊断包（绝不带 `detail-*`、附件、脚本、数据），确认方式相同。

残余风险：宿主若替用户点「同意」、既不带 `approvals_reviewer` 标记、又慢于代答的时间下限，服务端分辨不出它与用户本人，这一份会被发出。
