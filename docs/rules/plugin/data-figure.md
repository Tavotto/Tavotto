# 从数据到图的 MCP 工具（ADR 0236）

> 2026-12-08 新建（ADR 0236 第 2 期），不是从 `codex-plugin/AGENTS.md` 迁出的；速查行在 `codex-plugin/AGENTS.md` 的「按改动路径找细则」表里，这里是这一主题的唯一全文。
> 看护用例：`tests/test_mcp_data_figure.py`（真桥、真引擎服务、真 worker）、`tests/test_ai_data_commit_inflight.py`（提交的在途占位，服务层）、
> `tests/test_mcp_error_next.py`（`propose_session_expired` / `propose_candidate_unknown` 指回 `tavotto_data_propose`）。

<!-- agents-route
sheet: codex-plugin/AGENTS.md
order: 165
改到: `tavotto_data_*`
主题: 数据出图 → `data-figure.md`
必守要点: 编排只在 `ai_data_service`；确认题不替用户答
-->

- **只翻译**：查看 / 出备选 / 提交的编排唯一出处是 `engine/ai_data_service.py`（`inspect` / `propose` / `agent_view` / `commit` / `errors`），
  数据页（`app.py` 的 `/api/ai/data-figure/commit`）与内置 `data_figure_chat` 工具集（`agent_runner/data_figure_tools.py`，父进程一侧 `ai_data_service.agent_hooks`，只出画法、交给数据页，不经 `commit`）是同一份的另外两个消费者。桥只给 `commit` 注入宿主差异
  `CommitHooks`：刷新 = 运行中的 Tavotto 可达就委托（`_remote_refresh`），否则本地同一份刷新服务；提交后的渲染 = 经 `_spawn_worker(one_shot=True)`
  起的一次性 safe worker + `ai_data_service.build_manifests`（判据与数据页一致：执行的源码 sha256 必须等于刚写下的字节）。
- **开关**：三个工具只在 `bridge.data_figure_available()`（引擎有服务模块且 `ai.data_figure.enabled`）时出现；关着直接调用回 `data_figure_unavailable`。
  不进 `usage.TOOLS`（走 `other` 桶，不升同意版本）。`ai_data_gate` / `ai_data_service` 在 `OPTIONAL_ENGINE_MODULES`。
- **项目根**：`project_path` 经 `check_scope` → `handoff.resolve_target`（向上找已有图库）→ 再 `check_scope`；指到图库里的子目录时数据文件夹按它重算，
  新脚本登记进那一个已有的注册表。结果里没有绝对路径。
- **确认题（ADR 0236 §四）**：`tavotto_data_propose` 回 `ask` 且宿主声明了 `elicitation` 时，`Server._ask_data_questions` 在同一次 `tools/call` 里
  弹选择题（最多 `DATA_ASK_MAX` 道），用户所选选项的 `answer` 并进 `answers` 重出，结果带 `user_answers`；宿主不支持 / 用户取消 / 没回应 / 多列题
  （`mixed_cells`）原样返回 `ask`，工具说明要求 Agent 原样转问、不替用户选。重出时去掉 `client_request_id`（换了答案就不是同一个请求）。
- **不暴露**：`understand`（读懂数据）已拍板、尚未实现（ADR 0236 第 2b 期）；出备选一律 `understand=False`、`render="eager"`。
- **预算与文字**：整个 CallToolResult ≤ `DATA_RESULT_BUDGET_BYTES`（256 KiB），超了按缩略图 → 开头几行 → 文件清单 → 文字省，`session` / `items[].id` / `script` 不省；
  缩略图最多 `DATA_THUMBNAILS_MAX` 张、合计 `DATA_THUMBNAILS_BYTES`。引擎码只进 `structuredContent`；念给用户的那句话按码归类（`bridge._DATA_ERROR_TEXT`）。
- **看结构与点名一块（ADR 0249 第 3 期）**：`tavotto_data_layout` = `ai_data_service.layout`（与内置整理 agent 的 `look_table` 同一个 `ai_data_layout.table_layout`，目录里 `pair` 互指）；
  只认发现遍历列出的数据文件，返回里每个字符串过 `scrub_secret_shapes`。`tavotto_data_propose` 的 `reading`（`sheet` / `region` / `header_row`，要有 `table`）由桥换成引擎的
  `sheet` / `region` / `header_rows`；引擎核不过（块读不出表、表头行在块外）就当没给、重出一次，结果带 `reading.applied`（维护者 2026-12-21 Desk c-67018f696d：核过才照读）；形状写错是 `bad_arguments`。
  引擎没有 `layout`（旧版本）时 `reading` 记 `engine_too_old`、照常出备选。点名的块存进出备选会话（`Session.region` → `Selection.region`），提交按同一块重读。
- **看结构的回执有界**：条数 / 长度随文件增长的字段（`blocks` / `sheets` / `merges` / `reading.columns` 的列名）在 `server._trim_layout` 里收到固定大小、省掉多少记 `more_<字段>`；返回里新增这类字段要一起收（`_fit_data_budget` 不会省结构字段）。
- **措辞表 `dataask.py`**：选择题 / 选项 / 备选码的人话，只给 Agent 入口用；不是判据，缺了退回码本身。与引擎闭集的同源关系见 `same-origin-pairs.md`。

## 整理数据：`tavotto_data_prepare`（ADR 0248 第 7 期）

> 看护：`tests/test_preparehost.py`（引擎侧，脚本真跑）、`tests/test_mcp_data_prepare.py`（真 MCP 入口）。

- **分工**：表已整齐 → `inspect` / `propose` / `commit`；要先整理（多块表、轨迹、仪器导出、读不成表）→ 本工具，采用后 `next` 指向 `tavotto_data_propose`。
- **形状**：`mode = start | status | continue | adopt | discard`。**脚本由宿主的模型写**（`content`，≤ 200 KB），Tavotto 不调任何模型。
- **开关**：`ai.data_figure.enabled` 与 `ai.data_figure.prepare` 都开才出现（与桌面同一出处）；不需要 Tavotto 的 AI 连接。关着 / 旧引擎回 `data_prepare_unavailable`。
- **同一份代码**：`engine/preparehost` 只管会话表、累计上限、两步确认与清理；候选、试跑、校验、改稿、采用全是 `ai_data_prepare`
  （本机运行，与桌面同级：同一套沙盒 / 断网 / 读白名单，不放宽）。
- **上限**：每会话提交 `MAX_SUBMISSIONS`（= 桌面 `MAX_RUNS`，6）次、校验墙钟合计 `WALL_S`（900 s）。改稿没通过时上一份可用结果保留。
- **交给宿主 AI 的内容**（清单唯一出处 `preparehost` 模块说明；改它同步 ADR 0215 修订与隐私文字）：做法说明、解释器与可用包一行、
  文件相对标签与字节数、与 `data_inspect` 同一份结构事实（`ai_data_service.file_facts`，另过密钥形状脱敏）、失败时的短码与
  脱敏后的 stdout / stderr 尾部、通过时的列名 / 行数 / 脚本自报报告 / 开头几行。不发绝对路径与别的文件。
- **adopt 两步确认**：第一次只回会新建的两个文件（`<数据文件夹>/tavotto_figures/` 的脚本与表），带 `explicit_confirm=true` 再调才写；
  预览一次性、候选或文件名变了就作废；写入只认预览里的两个文件名（`dp.adopt(names=…)`），别的进程抢占后回新预览、不换名写。期望值取自本进程内存里核过的事实，所以进程重启后 `prepare_not_found`。原始数据不改、不拷贝。
- **清理**：`discard`、进程退出（atexit）删本会话的候选；进程被杀留下的、没留存的目录超过 1 小时在下次 `start` 时清。
  `cache/ai_prepare/` 与桌面共用，**只删带 `.tavotto-host` 标记的目录**。
