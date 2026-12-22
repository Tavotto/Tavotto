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
| `AgentState` / `Handoff` / `agent_hooks(...)` / `listing_text(...)` | 内置执行器的父进程一侧（§三）：懒模式出画法、记下交给数据页的表与列 | 否 |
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

### 三、内置助手：`data_figure_chat` 工具集与助手面板入口（已实现，第 3a / 3b 期）

**用户 2026-12-08 拍板（看过方案页后）**：入口放助手面板；替换旧的 v1「从数据出图」表单；助手选好表和列之后**交给数据页**，用户在数据页的草稿标签里看缩略图、选图、新建；
引擎的确认题不在对话里问，留在数据页右栏；订阅登录这一期一起做。

**用户 2026-12-09 改（看过交接版之后）**：「能不能把结果的几个备选直接在对话框内用卡片的形式展示出来呢」；确认题选「也搬进对话里，作为卡片上的选项直接点」；
「从对话里新建图之后，右边面板留在助手页」。上一段的「交给数据页」「确认题留在数据页右栏」由下面的「对话里的备选卡片」取代。

- **工具集**（`agent_runner/data_figure_tools.py`，兑现 ADR 0147 §一的预留）：`inspect_data` / `propose_figures` / `ask_user`。**没有**写文件、执行、网络工具，
  也**没有「新建」**（3a 曾有 `create_figure`，交接方案定下后删掉：新建只有用户点的那一处——数据页与对话里的备选卡片走同一条路）。名字是 `data_figure_chat`，不是 `data_to_figure`——那是 v1 的任务名
  （`ai_data_task.TASK_TYPE`、历史行的 `task_type`、前端 `isDataFigureSession` 都按它认 v1 的轮次）。
- **模型只给话，列由引擎选**：`propose_figures(table, hint)`，父进程用懒模式出画法（不渲染、每个问题先用默认、不起「读懂数据」），`hint` 里按词点名的列由
  `ai_data_recipe` 的既有规则选定。有画法 = 父进程记下交接（表 + `x` / `y` / `group`），放掉候选会话，这一轮结束。模型看到的只有表名、工作表、行数、列名、列类型
  和画法的名字：**没有单元格的值、没有缩略图**（3a 设想的随结果带缩略图不做）。数据清单由父进程放进第一条消息。
- **会话**（`engine/ai_data_chat.py`）：一句话一轮，结局是 `handoff` / `asking`（模型 `ask_user`，选项可点）/ `answered`（只回了话）/ `failed` / `cancelled`；
  只在内存里、按项目隔离、不写文件、不进 Task Core 与历史库。路由 `/api/ai/data-chat/{availability,start,<sid>,<sid>/reply,<sid>/cancel}`。
- **连接**与「让 AI 整理数据」同一套解析（`ai_data_prepare_session.pick_connection` / `make_model(kind)`，含数据页「用哪个 AI / 不用 AI」的选择；「不用 AI」= 入口不出现）。
  内置 AI 的网关任务记在 **`data_roles`** 档（`hosted_ai.KINDS` 是网关认的闭集，新增要网关一起改；这类任务与「读懂数据」同性质：读列名、给列映射）。
  **订阅登录不另开 `fix-mcp data` 模式**：`ai_data_prepare_cli.run_round(toolset=…, addendum=…, mcp_name="tavotto_data")` 借整理数据的 CLI 通道——同一对回调端点
  `/api/ai/data-prepare/<sid>/mcp/*`、一轮一枚的令牌、适配器的 `build_prepare_command`（不给 CLI 自带工具，只放行这一个 MCP 服务）；整理数据的调用逐字不变。
- **入口没有单独的按钮，就是助手平时那个输入框**（用户 2026-12-08 看过带按钮的版本后改：「不要这个按钮」，选「按文件名判断 + `@` 选数据文件」）。
  **规则说不清的交给模型判**（用户 2026-12-09：「方案一和方案二都做吧，方案一不明确的时候就用方案二」；看过带去处标签的版本后：「界面尽量少一些新增按钮」「就跟用户在使用 codex 一样无感」）。去处在 `AiPanel.tsx` 的 `route`，
  跟随 `ai.data_figure.enabled` 且此刻有能用的 AI（不再看 `ai.taf.enabled`）：
  - 没有目标（没选图、没选矢量对象、不是整张画布）：输入框可用，说的话都进从数据出图；空态多一句提示；
  - 有目标时，规则说得清的直接定：`@` 了项目里的数据文件 = 从数据出图；没点名数据文件（且 AI 没在等回答）= 改当前的。
    不认去掉扩展名的名字（图的脚本常与数据同名，「把 growth 的线加粗」不能被拉去出新图）。判据是纯函数 `lib/dataMention.ts`（`namedDataFiles` 分出是不是 `@` 点的）；
  - **说不清的两种**——有目标而正文只写出了数据文件名（没用 `@`，「改成读 data/b.csv」与「用 b.csv 比较三组」），或从数据出图的 AI 在等回答时打的话——
    发出时问一次模型（`engine/ai_data_route.py`，`POST /api/ai/data-chat/route`）：单轮、无工具、只回 `{"route": "edit"|"data"}`
    （`ai_structured.call_structured`，连接与从数据出图同一套解析，网关档 `data_roles`）。给模型的只有这句话、点到的文件名、当前图的脚本文件名与它读的数据路径
    （`databinding.relative_path_literals`）、等回答的那句问题——没有单元格、没有脚本正文。判不成（没有连接 / 超时 / 订阅 CLI 不支持单轮调用 / 回复不合格）
    按规则 = 从数据出图（与之前的文件名判据一致），从不因此报错。**判的时候看上去就是平常的发送**：这句话马上作为气泡出现在对话末尾（带平常的思考小球），
    输入框显示为空（字仍在输入框的状态里，草稿与账本不动），发送钮是平常的「中止」——点了这句不发、字回到输入框；判的途中换了项目或目标（含同一张图里换了选中的元素 / 子图 / 范围）结果作废。从数据出图那边没收下（网络 / 被拒）时这句话放回原来那份输入框（用户已接着打字就不盖）。
    附了参考图 / 文件时不判，按改当前的。
    改当前的此刻发不出去（没有改图用的 AI / 这张图在改）就不问，直接从数据出图；从数据出图忙着就不问，直接改当前的；
  - **界面上没有任何去处控件**（不做发出前的去处标签：用户看过后否掉）。只有去处是模型判的那一轮，结果后面一句很淡的文字链接（`RerouteHint`）：
    判去从数据出图的，交接卡片后面「想改当前这张图？」（选着画布对象时「想改选中的对象？」），点了按原话走「重新发送」那条路改当前的；
    判去改图的，那一轮后面「想从数据出新图？」，点了停掉还在跑的那次修改、把原话发给从数据出图。只留最近一次（`dataChatStore.hint`），
    下一次从输入框发送、结束对话、换项目都清掉；规则定的去处不显示；
  - 能从数据出图时输入框总是可用（没有改图用的 AI 也能 `@` 数据文件出新图；改图的话发送钮照旧禁用）；
  - `@` 弹出数据页同一份文件清单（`dataFigureStore.files`），上下键 / 回车 / Tab / Esc；焦点留在输入框（`aria-activedescendant`）。
  对话是对话流末尾的一段（`DataChatThread.tsx`，「结束」收起），不是第二个输入框；会话 store `dataChatStore.ts`。
- **对话里的备选卡片**（`ChatCandidates.tsx`，用户 2026-12-09）：交接一到，最近那一次交接调 `dataFigureStore.previewFromAssistant(表, picks, 会话 id:第几项)`——与数据页**同一份状态**，
  只是不开抽屉、不翻临时标签（「安静的草稿」，`chatKey`）。卡片就是数据页的 `CandidateStage`（`compact`：主图矮、切换格窄、「创建可编辑图」放在说明下面），
  预览 / 确认 / 新建调数据页同一组动作（`selectPreview` / `setConfirm` / `draw`），**没有第二套出图**，新建仍只有一处代码路径。
  - 确认题（误差线种类 / 是否重复测量）的判据抽成 `lib/dataConfirm.ts`，数据页右栏与卡片共用；卡片上是一排按钮，不预选，只给明确的答案（「不确定」不放：点它什么都不变）；
    点了 = `setConfirm`，重出备选，这一题收起。「目的」、点数太少、混合单元格、换列都走卡片底部的「在数据页调整」（`showChatDraft`：翻出同一份，不重出）。
  - 安静的草稿**不起「读懂数据」**（`understand: false`，含确认后的重出；连上 AI 后的补跑也不做）：它外发文字样本与数值范围，超出对话里「AI 只看到文件名、列名和列的类型」那句话。
    翻到数据页之后按数据页的规矩。没成的结局（新建失败等）留在卡片里一句话，不把画布换成草稿页。
  - 只有最近一次交接是活的（`chatKey` 等于自己、表还是这一份）；更早的交接、或数据页上换了文件之后，退成静态摘要 +「在数据页打开」（`openFromAssistant`，同上）。
    数据页原来开着的草稿照常存起来（切回去原样放回）；数据页正在出图时不接（返回 false，退成静态摘要）。
  - 新建成了：新图在画布上打开，卡片收成一行「已新建」（`dataChatStore.made`）；右栏**留在助手页**（`uiStore.holdAssistant`：出图期间与打开后 5 s 内，
    新图被选中不触发「回到属性页」，只在此刻停在助手页时生效）。
  交接的 `answers` 只写 `x` / `y` / `group`（等同用户在右栏选了这几列），确认键（`ConfirmKey`）不经交接。旧表单 `DataFigureForm.tsx` 删除；v1 后端路由 `POST /api/ai/data-figure` 与历史里 v1 轮次的显示不动。
- 不做：每句话都让模型判去处（多一次调用；只在规则说不清时判）；发出前的去处标签 / 「正在判断」状态（打扰，用户否掉）；把从数据出图的工具直接并进改图的执行器（改图走外部编码 CLI、方案卡与草稿账本，合并的波及面太大，改为发出前判一次去处）。

### 四、「需要确认」的结构性保证

`unit` / `paired` 只认用户确认过的 `Confirmed`（ADR 0178）。Agent 不许替用户填 `answers`：

- 内置：`propose_figures` 没有 `answers` 参数（模型硬塞的在工具层就丢掉）；懒模式不问确认题；交接只带 `x` / `y` / `group`，
  确认题（数据设计 / 样本编号 / 误差类型 / 看图目的）只由用户点：对话里备选卡片上的按钮或数据页右栏，两处都直接进 `setConfirm`，
  对话 AI 的请求（start / reply）里永远没有这些答案，模型也看不到这些题（`assistantDataChat.test.tsx` 钉住）。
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
3. 内置 `data_figure_chat` 工具集：3a 后端（`agent_runner/data_figure_tools.py`，父进程经 `RunEnvelope.hooks` 注入回调）；
   3b 助手输入框入口（`@` / 文件名判据，说不清时模型判去处、事后一句可纠正）+ 会话（`ai_data_chat.py`）+ 交给数据页 + 订阅登录（借整理数据的 CLI 通道）——见 §三。
   3c 对话里的备选卡片（与数据页同一份状态，确认题就地点、在对话里新建）——见 §三。
4. （可选，另行拍板）让 Agent 自己交 `FigureRecipe`（闭集，`validate_recipe` 把关）而不只是在 Tavotto 给的备选里挑。

## 不做的事

- 不执行模型写的画图代码（0138 §四原样）；不改写、不移动、不复制用户数据文件。
- MCP 侧没有自动 / 后台发起的「读懂数据」与「整理」：都要 Agent 显式调用（且第 2b 期之前都没有）。

## 已拍板事项（维护者 2026-12-08）

1. **进 1.0**，登记 §1.8 豁免；按第 1 → 2 → 3 期顺序落。
2. **外部 Codex 可以触发「读懂数据」与「整理」**（都需显式调用）；同步修订 ADR 0215 的隐私表述。
3. **确认题：弹框（elicitation）优先，宿主不支持就让 Agent 转问**，回传答案视为用户确认。

## 修订（2026-12-13）：`propose_figures` 加列角色参数 `x` / `y` / `group`（外部评审 2026-12-11 P1 改法 6）

问题：模型只能把用户的意思写进一句 `hint`，引擎再按词点名取列；话里点名的列一多、或列名彼此是子串时，取出来的横轴 / 纵轴与用户的意思对不上，而模型这一轮已经结束、没有机会改。

1. **参数**：`propose_figures` 多三个可选参数——`x`（横轴列名，或 `none` = 不要横轴）、`y`（1–8 个列名的列表，一列也可以给字符串）、`group`（分组列名），都是逐字列名。形状不对（不是字符串、空、重复、超过 8 列）在工具层就报参数错，不调父进程，让模型改。
2. **与右栏选列同一条路**：父进程（`ai_data_service.agent_hooks.propose_cb`）把它们作为 `answers` 的 `x` / `y` / `group` 交给 `propose`，由列角色规则核（`multi_y_ok` 等），不合格的当没给；并核对响应里实际用上的列角色，没被采纳的那几项剔掉再出一次（只是「当没给」却仍占着键时，那句话里点名的多列纵轴会不再推断，Codex #2844 P1），一项都没采纳就只按那句话出。不带 `axes: user`：那是用户亲手选列的标记，模型给的与自动套用的都不带。
3. **兜底**：照模型给的列角色出不了画法（报错、出问题、一个都没有）时，退回只按 `hint` 出——与没给这三个参数逐字相同，多给的参数不会把能画的表变成画不出。
4. **§四 不变**：这三项是列角色，不是确认题。数据设计 / 样本编号 / 误差类型 / 看图目的仍然没有参数，模型硬塞的在工具层丢掉；交接仍只带 `x` / `y` / `group`。
5. **评审稿原文的偏差**：评审稿写「回复里的横轴、纵轴与用户的意思不符时，用结构化参数再调一次」。出了画法这一轮就结束（交接给数据页），模型没有第二次调用的机会，所以改为系统提示里让模型在用户的话已经说清楚列角色时**第一次就**给出，拿不准就不给。
6. 看护 `tests/test_agent_data_figure.py`（列角色传得到、确认题传不到、形状不对报错）、`tests/test_ai_data_chat.py`（交接的就是模型给的列、不合格时与只给 `hint` 相同）。

## 修订（2026-12-22）：看表结构与点名读哪一块（ADR 0249 第 3 期）

宿主加第四个数据工具 `tavotto_data_layout`（只读，与内置整理 agent 的 `look_table` 同一个函数），`tavotto_data_propose` 加可选参数 `reading`（`sheet` / `region` / `header_row`）。
引擎 `inspect_data_source(region=…)` 只读点名的那一块（只认 XLSX），出备选会话与提交按同一块读；核不过当没给，结果说明用没用上。全文见 ADR 0249 与 `docs/rules/plugin/data-figure.md`。

## 修订（2026-12-22）：整理数据的宿主工具落地（ADR 0248 第 7 期）

§二「已拍板、尚未实现」里的整理，落成一个工具 `tavotto_data_prepare`（`mode = start | status | continue | adopt | discard`，按 ADR 0248 §二合并）。
当时的倾向是「委托给运行中的 Tavotto、用 Tavotto 的连接」；按 ADR 0248 的宿主任务级入口（与第 3 期 `tavotto_convert` 同一形状）改为
**脚本由宿主模型写**，会话就在 MCP 进程里，不依赖桌面在运行、不需要连接。细则见 `docs/rules/plugin/data-figure.md`。
