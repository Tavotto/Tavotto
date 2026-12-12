# 编码 Agent 桥

> 原文出自 `src/tavotto/AGENTS.md`「编码 Agent 桥」（2026-09-17 指导文档治理时迁出，正文逐字未改）。
> 这里是这一主题规则的**唯一全文**；`src/tavotto/AGENTS.md` 只留速查行。改规则改这里，并同步那一行。
> 看护用例（`src/tavotto/AGENTS.md` 那一行原「看护」格，2026-10-23 迁入；速查表不再列用例，加用例改这里）：`tests/test_ai_data_recipe.py`、`tests/test_ai_data_template.py`、`tests/test_ai_data_layout_labels.py`、`tests/test_ai_data_propose.py`、`tests/test_ai_data_merge.py`、`tests/test_ai_structured.py`、`tests/test_ai_structured_cli.py`、`tests/test_ai_data_model.py`、`tests/test_data_figure_bench.py`、`tests/test_ai_data_roles.py`、`tests/test_ai_data_text_tables.py`、`tests/test_changeplan.py`、`tests/test_changeplan_endpoints.py`、`tests/test_system_components.py`、`tests/test_ai_agents.py`、`test_ai_login.py`、`test_ai_bridge.py`、`tests/test_ai_probe.py`、`test_ai_capabilities.py`、`test_ai_refresh.py`、`test_ai_history.py`、`test_ai_idempotency.py`、`test_ai_revert_stale.py`、`test_codex_install_cli.py`、`test_managed_cli.py`、`test_hosted_ai.py`、`test_hosted_ai_fix.py`
> `src/tavotto/AGENTS.md`「必守要点」压缩前原文（2026-10-24，与正文同等有效）：「支持哪些 Agent」只在 `AGENT_REGISTRY`；CLI 子进程一律 `spawn_env()`；绝不改写用户的 settings / config.toml；revert 只回滚本次 AI 那一版（细则见 `ai-agent-bridge.md`；2026-12-07 起本主题拆成多份，见下方列表）

<!-- agents-route
sheet: src/tavotto/AGENTS.md
order: 240
改到: `ai_bridge.py`、`ai_agents.py`、`ai_providers.py`、`hosted_*.py`、`codexinstall.py`、`managedcli.py`、`resources/managed_cli_lock.json`、`/api/ai/*`
主题: 编码 Agent 桥（本体 / CLI / 登录）→ `ai-agent-bridge.md`
必守要点: 「支持哪些 Agent」只在 `AGENT_REGISTRY`；CLI 子进程一律 `spawn_env()`；绝不改写用户的 settings / config.toml
-->

> **本主题已拆分**（2026-12-07，原 278 KB 超过单次读取上限）。本文件保留桥本体 / CLI / 登录 / 第三方 API 接入 / CLI 失败归类 / cli_update；其余部分见：
>
> - `ai-session-ledger.md` — AI 会话账本：幂等 / 草稿 / 版本号 / 历史 / TAF 任务
> - `ai-data-figure.md` — 数据出图 v2：画法配方 / 附件 / 结构化调用 / 读懂数据
> - `ai-changeplan-and-data-prepare.md` — 修改方案、TAF 改图与数据准备
> - `ai-convert-to-editable.md` — 生成可编辑版本（convert_to_editable）与转换任务
> - `ai-builtin-agent-runner.md` — 内置执行器与 SIWC
> - `ai-connections.md` — AI 连接（ai_connections）
> - `ai-fixtools-look-and-try.md` — AI 修复工具箱 D1：注册表 + 「看」「试」
> - `ai-fixtools-change.md` — AI 修复工具箱 D2a：「改」组、run_command、系统组件、link_data_file
> - `ai-fixtools-ask-and-convert.md` — AI 修复工具箱：运行参数 / 环境 / 启动脚本、D2b 问与报、转换代写、联网搜索
> - `ai-fixtools-mcp-and-guards.md` — AI 修复工具箱 D3：CLI 经 MCP 修复模式、参考图、看门狗与沙盒

- `POST /api/ai/run` → spawn 本机的编码 Agent CLI（`codex exec` / `claude -p`），
  cwd=figures 目录；面板 id 是 runtime asset id（ADR 0013）时经 `runtimeasset.resolve` 正向解析到脚本，解析不到回 `runtime_asset_unknown`，
  不走 `safe_resolve`（磁盘文件找不到才是 `ai_panel_file_missing`）；修改前快照到 `cache/ai_snapshots/`，结束后 diff 经 SSE
  `ai.done` 推送（`ai.*` 事件由 app 层补上发起项目的 `pj`，#589）；revert 恢复快照——**只回滚这次 AI 改完的那一版**：会话结束时
  记下 `after_sha256`（内存会话 + sidecar），脚本此后又变过（人工 / 另一次 AI /
  删除）就 409 `ai_revert_conflict`、原件零改动；没有记录（中断会话、老 sidecar）
  是「不知道」一档，照旧放行（`tests/test_ai_revert_stale.py`，QA STATE-09）。**文件真的变了就在 `ai.done` 之前走统一刷新**
  （ADR 0041）：`ai_bridge.run(on_changed)` 是注入的钩子，app 层接
  `_after_ai_change(ctx, script)`——顺序与 watcher 的 `_dispatch` 逐字相同（作废
  worker → `refresh_project(reason="ai")` → `panel.file_changed`，payload 带
  `reason: "ai"`），先 `engine_watch.absorb()` 问 watcher 这次写入它消化过没有，
  消化过就只补刷新、不再作废也不再发第二份事件。结局经 `refresh_outcome()`
  压成枚举进 `ai.done.refresh` 与历史库 `refresh` 列：`changed: true` +
  `refresh.status: failed` 是「改成了、项目没刷新」，**不许合成一个「成功」**，
  也不许把会话记成失败。项目 watcher（`engine/project_watch.py`，ADR 0026）
  仍是兜底：AI 路径没跑成、或 CLI 之外的改动，它都会看到。**不 probe、不跑脚本。**
  MCP 侧同一件事是 `tavotto_refresh_project`（`codex-plugin/AGENTS.md`）；
  `app.refresh_project` 是四条路径（手动 / watcher / codex / ai）唯一的漏斗，
  `project_refresh_completed` 遥测只在这一处、只收这四个来由。
- **改图收尾的跟进建议（`task.suggestions`，闭集 `kind: legend_label`）**：内置执行器的 `check`（`ai_figure_edit.agent_check`）渲染后，按 stem × gid 比 manifest `editable` 的 `label` 值（`label_changes`，**不看 identity / 数据指纹**，与数据检查的结论互不依赖），记进 `cand.extras["label_findings"]`；提交后那次渲染补最终值；`_settle_task` 在成功（`completed`）+ 已提交 + 最终回到原文 + 图例项正显示该文字（`label_visible_in_legend`）时才写 `{kind, stem, gid, legend_gid, from, to}`（`legend_gid` = 最终版里 `legend_entry.source_gid` 绑定该曲线的可见图例项；可见性也只认这个绑定，别处同名文字不算），只含这两段已画在图上的文字。CLI 路径（Codex / Claude Code）提交前不渲染，看不到被改过的 label，没有这项。前端点「一起改」走画布 `setOverride(panel, legend_gid, 'text', to, true)`（写曲线 `label` 不会动图例），不经 AI、不写脚本。看护 `tests/test_ai_legend_label_followup.py`、`tests/test_ai_edit_check_app.py`、`web/src/components/ai/legendLabelNotice.test.tsx`。
- **内置 AI「Tavotto Agent」（`engine/hosted_ai.py` 叶子 + `engine/hosted_gateway.py` 联网实现，ADR 0200，功能键 `hosted-ai`）是一条虚拟连接，不是第三个执行器**：`PROVIDER_ID = "tavotto-agent"`，
  只在 `hosted_ai.available()`（没被 `TAVOTTO_NO_HOSTED_AI=1` 关、网关端点合规——正式开关 `PRODUCTION_LIVE=False` 时只认 `TAVOTTO_HOSTED_AI_ENDPOINT`、本机授权令牌有效且带
  `hosted-ai`）时出现在连接视图；**从不写进 config.json、没有用户 Key、id 保留**（`ai_providers._clean` 不让用户的连接占它）。**读取路径**（`ai_providers.lookup` / `resolve` /
  `ai_connections.resolve_connection`）能看见它，**一切写入路径**（`get` / 保存 / 探测 / `/check`）看不见。`license.has()` 只在 `hosted_gateway.available()` 里被调；**`ai_*` 一族只许 import 叶子 `hosted_ai`，不许 import `hosted_gateway`（它 import `license` → `diagsend`，会把 `ai_*` 与诊断 / 遥测 / 更新器的旧环连成大环；入口层 `app.py` import 它即登记）**（`test_license_callsites` 登记），
  功能代码里没有任何权益判断。路由只有内置循环（`route_for` 最前一条），绝不走 CLI。
  **任务生命周期**：开任务 = 设备签名（`op = "ai_task"`，`license.sign_op`）的一次 POST `/v1/task`，换回任务通行证 + 这个任务的上限；之后内置执行器照常发请求（通行证当 API key，
  模型名固定 `tavotto-auto`，只进子进程环境变量、不进 argv / 日志 / 事件 / 落盘；形状 `tvk_task_…` 在 `diagnostictext` 里按值抹）；结束时 `Lease.close()`（幂等、永不抛）。
  四条路径：**改图 / 转换**（`ai_bridge.run` 是外壳：选了它才在**脚本锁之外**开任务，开不成带进 `_run`、在去重之后抛 `ai_hosted_unavailable`；任务在 `_pump` 的 finally 里关，没起来的退出路径在外壳里关；
  `_respawn` 修正轮复用同一个任务）、**修复**（`/api/ai/fix` 在没有自己的 Key、没有可用 CLI 时兜底，`FixSessions.start(on_finish=…)` 在任何结局收尾时关）、**数据出图**
  （`ai_structured._call` 开任务；`ai_data_roles.judge` 让表头 + 列角色两问共用一个任务）。**隐式路径里自己的 Key 永远优先**（`first_key_connection` 不选它）。
  失败（额度 / 每日上限 / 未授权 / 熔断 / 网络）一律是闭集 `HostedError`，对用户是安静的两条路（改用自己的 Key / 稍后再试），不是错误；任务中途 402 `task_budget_exhausted` 走
  `loop.classify_status` → `budget/tokens`，与 token 上限同一条结局。网关回的 `X-Tavotto-Charged` 经 `Usage.charged_micro` → `usage` 事件 → `ai_pricing.usage_with_cost`
  成为执行追踪里的权威成本（CNY、`estimated=False`），**只认连接确实是 Tavotto Agent 的**。
- **「支持哪些 Agent」的唯一权威是 `engine/ai_agents.py` 的 `AGENT_REGISTRY`**
  （ADR 0015，改动前先读）。候选探测、启动验证、无副作用就绪检查、命令构造、
  流式输出分类、一键安装包名，全部由各自的 `AgentDefinition` 适配器给出。
  `ai_bridge.py` 只剩会话编排（快照 / SSE / diff / revert / cancel / history），
  **不许再写 `if agent == "codex"` 这种分支**——`tests/test_ai_agents.py` 用一个
  Fake Adapter 反证「加第三个 Agent 不用改通用层」，写回分支那条会红。
  依赖方向单向：`ai_agents ← ai_providers ← ai_bridge`；第三方接口的注入结果
  由 ai_bridge 算好、经 `RunContext` 交给适配器拼装（`ai_agents` 不 import 另外两个）。
  生产注册表**只放真的能跑起来的** Codex 与 Claude Code：架构支持第三个 ≠
  假装已经支持，界面上不出现「即将推出」的占位行。
- `GET /api/ai/capabilities` 实测本机每个已注册 Agent（安装/版本/就绪/模型/
  推理强度），返回**动态 `agents[]`**（旧的 `providers` / `settings` / `active`
  三个硬编码对象已整体移除，见 ADR 0015）。`argv` 不公开——前端没有消费者。
  通用设置走 `PATCH /api/ai/agents/<id>`（`enabled` / `path_override`），
  安装走 `POST|GET /api/ai/agents/<id>/install`；自定义路径**不允许硬编码私人
  路径**（pytest 看护）。run 可带 model/effort。
- **登录按钮（设置页「用 Codex / Claude Code 自己的登录」那一行，`needs_auth` 时的唯一主按钮）只启动
  官方命令，不碰凭据**：命令由适配器的 `login_spec()`（`LoginSpec(argv_suffix, mode, account)`）写死——
  Codex = `login`（background，官方命令自己开浏览器、自己在本机起回调）、Claude = `auth login`
  （terminal，需要交互，只许在用户的系统终端里打开：macOS 写一个自删的 `.command` 交给
  `open -a Terminal`，Windows `CREATE_NEW_CONSOLE` 直接运行不经 cmd.exe，Linux 依次试
  x-terminal-emulator / gnome-terminal / konsole / xfce4-terminal / xterm，全没有就返回
  `reason: terminal_unavailable` + 要手动运行的命令，用已解析的真实 argv 引号化，不是 `command_names[0]`；macOS `.command` 与 Linux `sh -c` 脚本只 export 闭集 `_TERMINAL_ENV_NAMES`（PATH / HOME / CLAUDE_CONFIG_DIR / CODEX_HOME / 代理 / CA 等），**不含任何密钥**，已运行的 Terminal 不继承 `open` 传的 env）。设置页：支持第三方接口的 agent 登录按钮在「模型服务」首行，否则在「账号」区块，二者择一。**绝不发全局按键、不用 System Events**；默认实现
  `None` = 不支持，capabilities 的 `features.login` / `login_account` 据此给出，通用层
  （`start_login` / `login_status`）不写 `if agent == ...`（`tests/test_ai_login.py` 用 Fake Adapter 与
  源码扫描双重反证）。`POST|GET /api/ai/agents/<id>/login` 与 install 同组、同一会话认证；argv =
  探测通过的真实启动 argv + 写死的子命令，环境与探测同一份 `spawn_env()`，请求体里没有也不接受
  任何命令字段。后台命令的输出走管道，读线程（上限 64 KB，超出丢弃）**只取第一条主机精确命中适配器 `LoginSpec.url_hosts`（Codex = auth.openai.com）的 https 授权地址**存进登记、经 `GET /login` 的 `auth_url` 交给前端（浏览器没打开时给用户点；只含 state / PKCE，不是凭据），其余行一个字节都不存、不进日志。background 同一 Agent 同时只有一个进程（再点返回 `already_running`），守护线程在
  `LOGIN_TIMEOUT_S` 后结束**它自己起的那一个**；输出一律 DEVNULL，不读。**Tavotto 不读、不存、不刷新、
  不转发 Claude / Codex 的任何登录凭据**；登录成不成仍只看就绪检查（`codex login status` /
  `claude auth status`，一个字不变）——前端在进程结束 / 用户点「我已登录」/ 窗口重新聚焦时重新探测。
  新错误码 `ai_agent_login_unsupported`（400）/ `ai_agent_login_failed`（409）。测试里**绝不**对真实
  `~/.codex` / `~/.claude` 执行 login，一律桩 Popen。
- **CLI 子进程一律用 `ai_agents.spawn_env()` 的增强 PATH**（探测与运行同一份）：
  桌面壳从 Finder / 开始菜单启动时继承 GUI 的最小 PATH，npm shim 的
  `#!/usr/bin/env node` 解析不到 node（`env: node: No such file or directory`）
  ——把 CLI 所在目录 + 常见安装目录补到 PATH 末尾即可，不改用户已有排序。
  **`engine/codexinstall.py` 问 Codex 的每一跳也走它**（`_codex_run`，2026-09-06
  用户反馈 05）：同一台机器终端里 `tavotto codex doctor` 全绿、设置页却报「插件市场
  登记失败」，差的只是 spawn 它的那个进程的 PATH（桌面壳 `ps -E` 实测只有四个系统
  目录）。「问不到」是独立一档，detail 里要明说这不等于「没登记」。
- **CLI 探测（Windows 尤其）**：`search_locations()` 在 PATH 之外把 npm 全局、
  `%LOCALAPPDATA%\Microsoft\WindowsApps`（**商店版 codex 的执行别名——真身在
  受 ACL 保护的 WindowsApps 包体里，只能走这个入口**）、WinGet/scoop/choco/
  bun/volta 全翻一遍；macOS 上 ChatGPT 应用内置的 codex 由 **codex 适配器自己的**
  `extra_search_locations()` 追加（排在常规位置之后）。Windows 上 **Codex 桌面版自带的
  CLI**（`%LOCALAPPDATA%\OpenAI\Codex\bin\<哈希>\codex.exe`，不在 PATH，#726）由 codex
  适配器的 `extra_candidates()` 给出，来源 `codex_desktop_bundled`；列文件与新到旧排序
  **只有 `ai_agents.desktop_codex_candidates()` 一份**，`codexinstall.find_codex()`
  （`tavotto codex install`）调的也是它——两边对「这台机器上的 codex 是哪一份」不许
  各写一份探测（`test_desktop_bundled_codex_agrees_with_codex_install`）。排序：
  设置 → PATH → 目录落点（npm 全局、WindowsApps 执行别名、常见目录）→ 桌面版自带
  （新到旧）→ npm 包内二进制 → MSIX 包体。理由：用户自己装的 CLI 是他选的那份、通常
  也更新，排在前面（与 macOS 上 `chatgpt_bundle` 排在常规位置之后同一个道理，也与
  `find_codex()` 的 PATH → 兜底目录 → 桌面版顺序一致）；桌面版那份是完整可用的安装，
  排在后两手「残缺安装的补救」之前。新增来源要同步前端
  `settings.agents.source.<来源>` 的中英文案（`test_every_detection_source_has_a_label_in_both_locales`
  逐字对齐 `SOURCES`，少一档界面就露出原始 id）。每个候选带一个 `source`
  标签，**只是诊断信息、不参与「能不能用」的判断**——判据只有「`--version`
  真的起得来」这一条。找不到时 capabilities 的 `diagnostics.searched` 告诉用户
  找过哪儿，第一个坏候选记在 `diagnostics.broken_path`（界面据此把「安装不可用」
  与「未安装」分开说）。npm 装出来的 `codex.cmd` 外壳经 `resolve_shim()` 解析成
  真正的 exe/node 脚本——经 cmd.exe 中转会吃掉提示词里的 `%`、`&`、`^`、`<`、
  `>`、`|`（中文提示里写个「透明度调到 50%」就够出事）。路径拼接一律用字符串，
  不用 pathlib（`os.name` 一变 Path 就分派到另一半实现，连跨平台测这段都做不到）。
- **就绪检查（readiness）与探测是两件事**：探测回答「有没有一个能启动的可执行
  文件」，就绪检查回答「它现在能不能干活」。**只允许跑官方 CLI 明确提供的本地
  状态命令**（`codex login status` / `claude auth status`），不发模型请求、不建
  会话、不产生费用、不改登录状态，`stdin=DEVNULL` + 10s 硬超时；不支持 / 超时 /
  看不懂 → `unknown`，映射为「已安装」。**绝不因为「配置目录存在」就宣布已登录，
  也绝不为了让那一行变绿偷偷发一个真实 Prompt。** `claude auth status` 的 JSON
  里带着邮箱 / 组织名 / 订阅档位——**只取 `loggedIn`**，其余一个字节都不进
  capabilities、日志或诊断包。
- **状态模型六档**（ready / installed / needs_auth / broken / not_installed /
  disabled）+ 前端本地的 `detecting`。`usable = enabled && 能启动 && state ∉
  {broken, not_installed, needs_auth}`。`enabled` 是三态：没表过态跟着「装没装」
  走，**明确关过就一直关着**。判据在后端（`require_usable`），`/api/ai/run`
  自己判一次——只靠前端隐藏不够，那个端点可以被直接调；**它的兜底判据就是
  `usable` 那一个字段**，在那里重列一遍条件就是第二份定义，分叉的表现是
  「界面把它藏了、API 还放它进来」。
- **接了第三方接口时，CLI 自己的登录态不参与判定**：注入凭据的全部意义就是让
  CLI 不必用官方登录跑起来，拿它的登录态回答「能不能派活」是**把判据的主语搞错**
  ——表现是「配好 DeepSeek 的用户发现 Codex 从选择器里整个消失」。判据取
  `ai_providers.spawn_overrides()` 是否**真的**产出了参数/环境变量，不是「配置里
  有没有一条记录」（codex 侧 base_url 为空时它什么都不注入，那时登录态仍算数）。
- **`path_override` 来自请求体、最终会被 spawn**：非空且无 NUL → `realpath`
  归一化（`..` 与符号链接在判断**之前**解掉）→ 存在的普通文件且可执行 →
  **文件名必须指向该 Agent**。最后一条挡的是「把 Tavotto 指向 /bin/sh」那一整类。
- **遥测的 agent 白名单取自 `telemetry.EVENTS` 的枚举，不是注册表**：拿「在不在
  注册表里」当白名单，加第三个 Agent 之后恒真，而 capture() 只收表里那几个值
  ——那个 Agent 的调用会被静默丢弃。
- **第三方 API 接入（`engine/ai_providers.py`）**：按**协议族**分支（anthropic 走
  `ANTHROPIC_BASE_URL`/`ANTHROPIC_AUTH_TOKEN` 环境变量，openai 走
  `-c model_provider=tavotto` + `[model_providers.tavotto]` 临时覆盖 +
  `TAVOTTO_CODEX_API_KEY`），谁支持接第三方接口由适配器的 `endpoint_family` 说了算
  ——**不再自己列一份 agent 名单**。
  **一律 spawn 时注入，绝不改写用户的 `~/.claude/settings.json` 或
  `~/.codex/config.toml`**（cc-switch 是改文件的，那对它合理，对我们是越权：
  用户在别的终端里跑 claude/codex 必须还是他自己那套）。密钥存用户配置
  （目录权限收到 0700），接口一律只回「有没有 + 尾四位」。
  **协议（限定到 Codex）：Codex 只认 `wire_api = "responses"`**（新版 codex 读到 `"chat"` 直接整个启动失败）。
  `WIRE_APIS` 只剩 responses，`_clean` 默认 responses，**Codex 的注入** `spawn_overrides` 结构上永远不产出 chat，
  预设里没有任何 Codex chat 条目。**这条只约束 Codex**：内置循环另有 `openai-chat` 协议（记录的 `protocol` 字段，见下「协议探测与 openai-chat 连接」），它**只走内置、绝不注入 Codex**。**按协议分流，不是「国产一律走 Claude Code」**：只有 Anthropic 兼容端点的
  厂商（Kimi 开放平台 / 智谱 / MiniMax / 百炼按量 / 百炼 Coding Plan）经 Claude Code 接入；**原生支持
  Responses 的厂商可留在 Codex**——目前是 DeepSeek 与 Kimi Code 会员。DeepSeek（预设 `deepseek-codex`，base_url `https://api.deepseek.com`
  无结尾斜杠、Codex 其后拼 `/responses`，模型 `deepseek-flash` / `deepseek-v4-pro`；依据 DeepSeek 官方 Codex 集成文档，
  Claude 版 `deepseek` 预设并存）；Kimi Code（预设 `kimi-code-codex`，`https://api.kimi.com/coding/v1`，模型 `k3-256k` / `k3`；
  依据 Kimi Code 官方 Codex 集成文档，Claude 版 `kimi-code` 并存）。百炼的 Responses 地址带用户的 WorkspaceId、我们推不出，**不加 Codex 预设**。
  codex 侧预设只有官方、DeepSeek、Kimi Code 会员与「自定义（OpenAI Responses 兼容）」——**界面名不带执行器后缀**：预设按执行器分页列出（只列该执行器能接的），选中后名字原样成为接口名，带「（Codex）」只会多余又难看。预设的模型名会过时，界面可编辑。
  **已存的旧 codex + `wire_api="chat"` 记录既不静默坏、也不静默改执行器**：判据只在
  `ai_providers.incompatibility()`（`public()` 回 `incompatible: "codex_chat_removed"` + `migratable`），
  它被选为当前接口时 `ai_bridge.run` 在 spawn 之前以 409 `ai_endpoint_incompatible` 拒绝——**这个检查放在
  `client_request_id` 去重查找之后**（ADR 0132：已受理请求的重发得到既有会话，不能被事后的接口变化变成 409）；
  前端只消费这两个字段，行内一句话 + 一个主按钮。可迁移的由 `migration_kind()` 按主机名精确匹配分流，
  `POST /api/ai/endpoints/<id>/migrate`（统一入口 `ai_providers.migrate`）：`migratable == "codex_responses"`
  （`api.deepseek.com`）**原地**改成 Codex Responses（换 base_url、wire_api=responses、**保留 id / 密钥 / 作为
  codex 当前接口的激活状态**，已退役的 `deepseek-chat` / `deepseek-reasoner` 换成新型号）；`"claude"`
  （`dashscope.aliyuncs.com`）走 `migrate_to_claude`：新建 claude 记录（Anthropic 端点、**保留原密钥**、
  模型换成新预设，id 撞车则加 `-2`，绝不覆盖用户已有记录）、删旧记录（codex 当前接口随之清回官方登录），
  **不替用户激活 claude 那边**；对不上的自定义记录（`null`）只给「编辑」。看护：`tests/test_ai_endpoint_presets.py`。
  **预设的唯一权威是 `engine/ai_catalog.json`（厂商目录）**，`ai_providers.PRESETS` 只是 `ai_catalog.presets()`：
  每行 `{id, label_key, brand, region(cn|global|custom), agent, base_url, key_url, key_hint_key?, models_hint, oauth, source}`。
  **只收文档里明确写了 Anthropic Messages 兼容 base URL 的厂商**（Claude Code 接），外加官方登录态与两条用户自填；
  拿不准就不收，`source` 必须写出处。界面名 / key 提示只存 i18n 键（`dialogs:settings.agents.vendor.*` / `vendorKey.*`，
  中英两份），JSON 里不写中文界面串；`oauth` 本期恒为 `null`（预留位，界面不渲染「登录」）。加载失败 import 时抛
  `CatalogError`，不退成空列表。冻结产物靠 `packaging/tavotto.spec` 的 datas 带上这份 JSON。
  **型号以服务商实时列表为准**：`POST /api/ai/endpoints/models`（`ai_providers.live_models`）对接口
  `GET {base_url}/v1/models`（`x-api-key` + `Bearer` 两个头、`anthropic-version`、`User-Agent: Tavotto/<版本>`——urllib 默认的 `Python-urllib` 会被 OpenCode Go 的 Cloudflare 403 掉、读成密钥不对，`test_models_probe_identifies_itself_not_as_python_urllib`；5 s 超时、不跟随重定向），
  只在用户点「从服务商获取」时才联网，设置页渲染不碰网络；成功结果按（接口 id, base_url, 密钥 sha256 前缀）
  缓存一天在 `config.data_dir()/ai_models_cache.json`；**密钥只发往已存地址同源（scheme + host + 端口，
  `ai_providers.live_models` 判，改了地址不带旧密钥 → `key_origin_mismatch`）、只走 https（回环 `localhost` /
  127.0.0.0/8 / `::1` 例外，字面判不解析 DNS，且回环 http **不经任何代理**（`ProxyHandler({})`，否则 HTTP_PROXY 会拿到明文密钥）；其他 http → `insecure_url`）**；任何失败只回稳定原因码（`no_key /
  key_origin_mismatch / insecure_url / timeout / unauthorized / bad_response / network`）、永远 200、不抛，界面保持预设 `models_hint` / 用户手填的列表。密钥只进请求头，
  日志只写接口 id 与原因码，缓存文件里没有密钥。看护：`tests/test_ai_catalog.py`、`EndpointDialog.test.tsx`。
  **地址少写 `/v1`（TVD-J5QG）**：型号清单自己补 `/v1`，OpenAI 系协议却直接拼 `{base}/responses`——中转站地址漏写 `/v1` 时型号拿得到、
  请求打到网站首页。`ai_catalog.api_root_fix` 是唯一判据：`GET {base}/models` 回网页且 `GET {base}/v1/models` 回 JSON（含 401 这类 JSON 错误）
  才改成 `{base}/v1`，其余不猜；`ai_providers.ensure_api_root` 每个地址只核一次（结论记 `api_root_ok`，改了地址自然失效；联网失败不记），
  只动 `base_url` / `api_root_ok` 两个字段，不碰账号登录 / Anthropic 系 / 旧协议记录。调用点三处：保存 Key 连接后、`ai_bridge.run` spawn 前
  （与 `ensure_fresh` 同在锁外）、AI 修复挑连接 `refresh=True` 时。内置执行器收到 2xx 网页 → `network/html_response` → 会话错误
  `agent_html_response`，失败卡主按钮「检查连接」。测试进程默认把 `_probe_kind` 桩成判不了（`tests/conftest.py`），测它的用例自己注入。
- **账号登录（设备码 OAuth，`engine/ai_oauth.py`，ADR 0146，状态「提议」）**：只给**拿到 Tavotto 自有 client_id** 的厂商
  （目前只有 MiniMax 国内 / 海外；Kimi 走官方命令行，不在此列；流程按规格表可扩展）。client_id 只在 `ai_oauth.CLIENT_IDS`（出厂 `None`）与环境变量 `TAVOTTO_OAUTH_CLIENT_ID_MINIMAX`；
  `None` 时 capabilities 的 `oauth.<厂商>.oauth_available` 为 false、**界面不出现入口**（不放占位）。源码里不写别家的 client_id、
  请求头只如实标 Tavotto 与版本（`brand`/`__version__`），不冒充别家客户端。令牌写进一条 `agent=claude` 的接口记录
  （`auth:"oauth"` + `oauth:{access,refresh,expires_ms,token_endpoint,provider,region}`），与 api_key 一样只在用户配置（0700/0600）；
  `public()` 只回 `auth/signed_in/oauth_expires_ms/oauth_provider/oauth_region`，令牌一个字节都不回传，`save()` 剥掉请求体里的 `auth/oauth`，
  诊断包与日志不含令牌。**spawn 前刷新**：`ai_bridge.run` 在脚本锁 / 请求锁**之外**先调 `ai_oauth.ensure_fresh`（要联网，不能卡住别的请求），刷不动的结论等 `client_request_id` 去重查找之后、不兼容检查旁才抛（ADR 0132），剩余 < 10 分钟就回到**签发它的区域端点**
  （端点必须在已知表中）刷新并写回；刷不动 → 409 `ai_endpoint_needs_login`、不 spawn。注入只设 `ANTHROPIC_AUTH_TOKEN`（Bearer），
  `ANTHROPIC_API_KEY` 设空串（不发 x-api-key，也盖掉继承来的真密钥）。出站 HTTPS 的第七处（`ai_oauth._opener`，不跟随重定向、30 s、响应体上限），
  登记在 `test_outbound_https_trust.OUTBOUND` 与 `tlstrust` 模块头。端点：`POST /api/ai/oauth/<provider>/start`、`GET /api/ai/oauth/flows/<id>`、
  `POST /api/ai/oauth/flows/<id>/cancel`、`POST /api/ai/endpoints/<id>/logout`（只删令牌，不调撤销接口）。
  **原子性（Codex #1326）**：令牌落盘在 `ai_oauth._LOCK` 内先认领再写，`cancel()` 与之互斥（不会 cancelled 却留着令牌）；接口记录的所有读-改-写（`save/delete/set_active/migrate*/store_oauth/update_oauth`）都经 `config.update_ai_settings(fn)` 同一事务，不再读一份再整份覆盖。`_LOCK` 是进程内锁（后端只有一个进程），不做跨进程文件锁。
  看护：`tests/test_ai_oauth.py`（本机假授权服务器，绝不连真实服务器）。
- **codex 模型清单读 `$CODEX_HOME/config.toml`（默认 `~/.codex`）的 `model` +
  `[profiles.*].model`，绝不在源码里写模型名**——OpenAI 换代后旧名会被服务端
  直接拒收（400 `The 'gpt-5' model is not supported when using Codex with a
  ChatGPT account.`）；读不到就交白卷，让 CLI 用自己的默认值。强度档位
  minimal/low/medium/high/max 是 CLI 侧开关，与模型清单无关。
  **2026-10-22 起另并入 codex CLI 自己的模型目录缓存 `$CODEX_HOME/models_cache.json`**（只读）：
  `visibility == "list"` 的型号按 `priority` 排在 config 模型之后，`hide` 的不列；每个型号经加字段
  `model_details[]`（`id / display_name / description / efforts / default_effort`，与 `models` 并行）
  带显示名与**自己支持的**推理强度（`supported_reasoning_levels` / `default_reasoning_level`）。
  缓存缺失 / 损坏 / 字段变了一律退回只用 config.toml（不抛、不猜模型名）；第三方接口接管时
  `model_details` 为空（网关的型号名与官方目录无关）；**Claude Code 侧同理读它自己的模型目录缓存**
  `$CLAUDE_CONFIG_DIR`（默认 `~/.claude`）`/cache/model-catalog/*.json`（只读）：多份取 `fetchedAt` 最新且可解析、
  main 段非空的一份；只列 `section == "main"`（`overflow` 旧型号不列），`model_details.id` 是完整 id（直接传 `--model`），
  `efforts` / `default_effort` 取 `runtime.effort_levels / default_effort`，派活时经 `--effort` 传入。默认型号 =
  `settings.json` 的 `model`（去 `[1m]` 后缀）依次按：完整 id → `provider_alias_targets` 别名 → 同 family 的 main 型号 → 目录第一项。
  缓存缺失 / 损坏 / 结构变了一律退回 sonnet/opus/haiku 三个别名且无档位（不抛、不猜）；旧记住的别名选择
  被 `prunePrefs` 丢弃后落到默认型号。第三方接口（网关）生效时 Claude 不暴露档位、`build_command` 不带 `--effort`
  （`effort_official_only`；网关后面的型号未必认这个档位）。
  `model_details[].efforts_known`（加字段）区分「未知」与「明确没有档位」：目录里给了该型号 runtime 但没有
  `effort_levels`（或为空）= `efforts_known: true` 且 `efforts: []`，前端不显示强度选择、发送不带 effort，Claude 与 Codex 的
  `build_command` 都兜底不传（请求档位不在该型号档位内同样不传）；只在 config.toml 里有、目录里没有的型号 = 未知
  （`false`/缺省），前端回落 Agent 级 `efforts`。
  Agent 级 `efforts` 仍在，是各型号档位的并集（旧前端与 `prunePrefs` 用）。前端两级选择器
  （执行器家族 → 型号）与「档位跟着型号走」见 `web/src/components/ai/ModelPicker.tsx`、
  `aiStore.effortsForModel / resolveEffort`（`aiModelPicker.test.tsx`、`e2e/ai-model-picker.spec.ts`）。
  前端 `aiStore.prunePrefs` 在每次探测后丢弃 localStorage 里已失效的选择，
  否则用户会永远卡在一个报错的旧模型上（vitest + pytest 双侧看护）。

## 速查表原要点（2026-09-25 迁入，#608）

`src/tavotto/AGENTS.md` 那一行的「必守要点」从这天起只留索引（Codex 自动拼接的 32 KiB 上限，#608）。
下面是当时写在那一格、而本文上面没有逐字出现的要点，原文照搬、一字未改；
它们与上文同等有效，改规则时一并改这里。

- 「支持哪些 Agent」只在 `AGENT_REGISTRY`，通用层不许 `if agent == "codex"`
- CLI 子进程一律 `spawn_env()`
- 就绪检查只跑官方本地状态命令、`claude auth status` 只取 `loggedIn`
- `path_override` 必须 realpath + 指向该 Agent
- spawn 时注入、绝不改写用户的 settings / config.toml
- 模型名不写进源码

## CLI 失败归类（Codex / Claude，`ai_agents.codex_failure_class` / `claude_failure_class`）

非零退出默认写 `agent_exit_nonzero`；适配器的 `classify_event` 只凭**结构化字段**把失败归到 `RUNNER_ERRORS` 里的 `agent_auth` / `agent_quota` / `agent_network`，写进 `state["runner_error"]`（`ai_bridge` 对所有 Agent 取它）。
Codex 只认 `turn.failed.error` 的 `message` 开头 Codex 自拼的 `unexpected status <三位码>`（真机 0.163.0 无结构化码字段；401/403 auth、429 quota、502/503/504 network）；Claude 只认 `assistant.error`（`authentication_failed` / `rate_limit` / `billing_error`）与 `result.api_error_status`。
**不匹配任何自由文本、不保留原文**；字段没有或不认识就不判。失败卡「错误码 → 主按钮」的闭集表是前端 `AGENT_ERROR_ACTION`，与 `tests/golden/ai_error_action_vectors.json` 前后端对拍（`tests/test_ai_cli_error_classes.py`、`transcriptModel.test.ts`）。
Codex 的 **404** 归 `agent_model_unavailable`（只有 CLI 适配器产出的码在 `ai_agents.CLI_RUNNER_ERRORS`，不进与 `DONE_REASONS` 对齐的 `RUNNER_ERRORS`）：旧版 codex 被选了它不认识的新型号。**只在走 CLI 自己的登录时采纳**——桥在 `_consume` 起点把 `endpoint_backed`（`spawn_overrides` 真的产出了注入，与 `_agent_caps` 同一判据）放进分类状态，第三方接口下的 404 多半是地址错，不归这一类。没走 TAF 的会话失败时同样把 `runner_error` 写进会话 `error`（否则失败卡只剩「失败」、主按钮对不上）。失败卡主按钮 `update_cli`：能一键更新 →「更新 Codex」；不能 →「换回默认型号」，怎么更新进「详情」；都没有 →「重试」。

## CLI 比模型清单旧（`cli_update`，2026-11-04 用户反馈）

同一家族的 CLI 共用一份目录缓存（Codex 桌面版 / IDE 插件 / 命令行都写 `models_cache.json`），桌面版先升级会把新型号写进去，Tavotto 启动的旧 CLI 选到就 404。
判据：适配器 `catalog_client_version()`（Codex = 缓存顶层 `client_version`；默认 None = 不提示）严格新于已解析 CLI 的 `--version`（`ai_agents.older_than`，任一判不出就不提示）；第三方接口接管时不算。
capabilities 的 agent 与订阅连接加字段 `cli_update: {current, seen, source, action}`，`action` 闭集 `ai_bridge.CLI_UPDATE_ACTIONS`：
`switch` = 候选里另有一份版本 ≥ 清单的；`install` = 托管锁版本 ≥ 清单（锁追不上清单就不给，装了也没用）；`manual` = 都没有，前端按 `source` 说怎么更新。
来源是 `custom`（用户自己指定的路径）一律 `manual`：不替用户换掉他选的那份，托管安装在候选里排在 custom 后面、装了也顶不掉，下次照样 404。
`POST /api/ai/agents/<id>/update` 现算同一份计划：switch 经 `set_agent_path_override`（同一套 `--version` 验证）、install 走 `start_install`、其余 409 `ai_cli_update_unavailable`；请求体不接受路径或包名。看护 `tests/test_ai_cli_update.py`、`web/e2e/ai-cli-update.spec.ts`。
