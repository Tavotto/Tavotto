# AI 修复工具箱：运行参数 / 环境 / 启动脚本、D2b 问与报、转换代写、联网搜索

> 本细则由 `ai-agent-bridge.md` 拆出（该文件原出自 `src/tavotto/AGENTS.md`「编码 Agent 桥」）（2026-12-07，原文件 278 KB 超过单次读取上限，按主题拆成多份各自一次读完；正文逐字未改）。
> 出处、完整看护用例清单与「必守要点」压缩前原文见 `ai-agent-bridge.md` 头部。
> 看护用例：`tests/test_fixtools_importpath.py`、`tests/test_fixtools_run_args.py`、`tests/test_convert_write_tool.py`、`tests/test_fix_guardrails.py`

<!-- agents-route
sheet: src/tavotto/AGENTS.md
order: 246
改到: `fixtools/ask.py`、`fixtools/importpath.py`、`fixtools/change.py`、`fixsession.py`、`convertwrite.py`
主题: 修复工具箱 D2b 问与报 / 转换代写 → `ai-fixtools-ask-and-convert.md`
必守要点: 改修复工具箱运行配置类工具、问与报、转换代写、联网搜索前先读本细则；全文在细则里
-->

### `ignore_import_folder`：脚本自带的私有依赖文件夹为别的 Python 版本装的（`fixtools/importpath.py`，ADR 0154，2026-10-31）

看护 `tests/test_fixtools_importpath.py`（工具 / 回滚 / 方向路由）、`tests/test_foreign_abi_path.py`（识别、过滤器、端到端）。

- **失败码 `import_folder_abi_mismatch`**（报告 `error.code` / `params.folder|abi|current`）：换 Python 版本救不了——那个目录永远是为别的版本装的（TVD-ZCR4 里 AI 两轮 `change_python` 要 3.12 都是 `python_change_unavailable`）。
  系统提示 3h 明令不换版本、不在它上面装包，改用本工具；`change_python` 在报告错误码是它时直接 `python_change_not_applicable`（不打快照、不建环境）；`pyversionfix.FAILURE_CODES` 不含它，`failure_from_report` / `required_span` 认不出。
- **失败码 `image_format_mismatch`**（TVD-3MWS；`params.claimed|actual|ext` + 可选 `file`）：图片内容与扩展名不符，直接用 Python 跑同样失败。系统提示 3i：不怀疑安全运行 / 环境、不改脚本、不动用户图片，请用户换成真正的文件；`change_python` 对它直接 `python_change_not_applicable`。
- **失败码 `module_blocked_by_os_policy`**（TVD-4H2M；`params.policy|winerror` + 可选 `module`）：Windows 的系统安全策略（智能应用控制 / WDAC / AppLocker）拒绝装载编译扩展，
  换 Python、装包、装系统组件、改脚本都必败。系统提示 3l：什么都不改、一句话说明后 `not_fixed`；3k 收窄为 `DLL load failed` 只在点名 VCRUNTIME140 / MSVCP140 / VCOMP140
  或带 `needs_system_component` 时才算缺系统组件（`install_system_component` 的描述同步）；`change_python` 对它直接 `python_change_not_applicable`。看护 `tests/test_os_policy_block.py`。
- **工具不收路径**：忽略哪个文件夹由失败那一刻 Tavotto 登记（`pathignore.latest_path`，随令牌签发），模型指认不了任意目录；没有登记 = `no_foreign_folder`，不打扰用户。
- **一律问**（approve 卡 = 一句话 `summary` + 折叠 `details`，如实说明这是对「与终端里一致」的偏离、脚本与文件夹都不动、可撤销）。没有 `ctx.ask` / 非 yes = `needs_approval`，名单与快照都不写。
- **同一条路径**：写入只经 `pathignore.remember`（失败卡主按钮的令牌端点调的也是它）；名单变了才调 `FixContext.on_ignored_paths_changed`（应用侧 = 收掉这个项目的会话，`--ignore-paths` 是 spawn 时交的）。
  快照 `settings_keys()` 含 `ignored_import_paths`，回滚精确恢复（含「原来没有」），名单变了同样通知。

### `set_run_arguments`：AI 填运行参数（`fixtools/change.py`，T03 运行配置，2026-11-19）

- 与界面「运行参数」框**同一份**运行配置（`runconfig.selection_for`）：原样 token、`validate_argv` 校验、不拆空格；空列表 = 不带参数。原脚本不动，`tavotto` 档。
- 应用侧（`app._fix_application_verification` 的 `on_run_arguments_changed`）把修复会话的验证换到「同一脚本目标 + 这组参数」的准备会话（`SESSIONS.check`）；
  修复会话持有的是 `{"sess": …}` 盒子，`try_run`、`read_run_report` 都跟着盒子走。快照记下当时的参数，`rollback` 换回去。
- 修好（`fixed`）且本会话改过参数：状态带 `run_argv`，前端（`aiFixStore`）把它写进这个脚本的「运行参数」草稿再按它重跑验证——用户看得见、改得了。
- 看护：`tests/test_fixtools_run_args.py`（工具 / 回滚 / 真准备会话登记表里 build 拿到参数且报告换到新会话 / 只有 fixed 且改过才带 `run_argv`）、`web/src/store/aiFixStore.test.ts`。
### `set_run_environment`：AI 设项目的运行环境变量（`fixtools/change.py`、`engine/runenv.py`，ADR 0221 修订 §九-2，2026-11-30）

- `tavotto` 档、`waits_for_user`：每次经 `change.approve` 弹卡，`details` 逐条列出要设的变量 / PATH 前置目录 / DLL 目录（**不脱敏**：用户批的就是这些原文），`PYTHONPATH` 另有一句提示（卡片字段 `note_pythonpath`）；批准后才打快照、才写、才通知 `ctx.on_run_environment_changed`（应用侧接 `cwd_changed` = 收掉这个项目的会话）。给出的字段整个替换该字段，没给的不动，`clear: true` 全清。
- 存项目设置 `run_environment`（`config.project_settings`，不是 `runconfig`：那是按脚本 + argv 的不可变登记；也不是 `environment`：那是项目用哪个解释器）。`snapshots.settings_keys()` 含它，`rollback` 精确恢复（含「原来没有」），前后不同同样通知。
- 拒绝只有一个出处 `runenv.check_key`（大小写折叠）：`PYTHONHOME` / `PYTHONSTARTUP` / `PYTHONINSPECT` / `PYTHONIOENCODING` / `PYTHONWARNINGS` / `LD_PRELOAD` / `LD_AUDIT` / `DYLD_*` / `TAVOTTO_*` / `PATH`（走 `path_prepend`）、凭据形状键名（`readscope.is_credential_name`，与 `scrub` 同一张表）；上限 16 个变量 / 值 512 字符 / 各 8 个目录；目录写入时必须是已存在的绝对目录。拒绝码都在 `REFUSED_BEFORE_ACTING`，不算「尝试过修复」。
- 审计行只记 `<dict>` / `<list>`，值不落盘。看护：`tests/test_run_environment.py`。

### 两道护栏：用户侧失败不当缺陷报、预算过半要动手（ADR 0149 修订，2026-11-19，兼容性评测的发现）

- `prepare_diagnostics` 带产品缺陷草稿（`issue`）时：本会话**一个改动都没试过**（`FixContext.changes_attempted == 0`，由 `run_tool` 计数：
  `tavotto` / `listed` / `user_env` 档、未被策略挡下、参数合法；报告 / 回滚不算），且失败属于用户侧（码在 `ask.USER_SIDE_CODES`，或 traceback 是
  `os.environ` 的 KeyError / 无父包的相对导入 / `input(` 的 EOFError）→ 回 `not_a_product_defect` 并指向对应动作，不弹「发送」卡。只交摘要（不带 `issue`）不拦。
- `FixToolset.budget_hint`：预算过半 / 过四分之三时 `loop.run` 追加「别再巡视，做最匹配原因的那一个改动再 try_run，没有可做的就 not_fixed」。
- 看护：`tests/test_fix_guardrails.py`。

### `write_launcher`：启动脚本（`engine/launchscript.py`、`fixtools/change.py`，ADR 0194 §二，2026-11-18）

- 启动脚本放 `tavottofile/launchers/<stem>-<路径摘要>.py`，每个脚本至多一份，只认普通文件（符号链接 / 链接目录一律当没有、拒写）；64 KiB 上限、写前本机 `compile` 校验。
- 有启动脚本的脚本：safe 经 `--script-source`、native 经 bridge 同名参数执行启动脚本的字节，身份（`__file__` / `argv[0]` / 描述符）仍是原脚本；入口恒 `__main__`、
  不做运行前路由、不换入口；`preparation._script_revision` 末尾加 `:L<摘要>`（改 / 删启动脚本 = 计划过期；第一段仍是原脚本摘要）。
- 工具 `tavotto` 档（只写 Tavotto 自己的目录），写前打快照，`rollback` 写回旧内容或删除。原脚本与用户代码文件夹一个字节不动。
- 看护：`tests/test_launchscript.py`、`tests/test_launchscript_e2e.py`（真 sidecar：无启动脚本没有图 / 有启动脚本出图且原文件不变 / safe 被拦 native 也执行启动脚本）。

### D2b：「问与报」组 + 修复会话 + `POST /api/ai/fix`（`fixtools/ask.py`、`engine/fixsession.py`）

- **五个工具都 `waits_for_user=True`**：`propose_fix`（`approve` 卡，详情列 `ctx.reads` 的 `~/…` 写法与「没读：敏感目录」）、`ask_user`（`choice` 卡，回选项 id；`other` / `skip` 是保留 id）、
  R 修复会话里 `propose_fix(r_plan={packages, runtime, clear_locks})` 是「修复计划」卡（`template: r_plan`，ADR 0239 D4-2）：各项先过各工具弹卡前的校验、不为出卡启动未获批的 Rscript；批准范围逐项记在 `ctx.r_plan_grant`，装包 / 改运行时 / 删锁执行时各自核对并取走（`rtools._take_plan_*`），核不上走原单项卡。
  `pick_file`（`pick` 卡；回答是路径，**先过 `ReadScope.grant` 的敏感硬拦**才加进本会话可读根，只放这一个路径，文件系统根不放）、
  `prepare_diagnostics`（`outward` 档，`send` 卡；工具**只弹卡**，打包与上传全走现成的「发送问题反馈」对话框，用户不点「发送」就不发，永不附源码——`include_source` 只是卡片上的提示）、
  `finish`（非阻塞，把结局交给会话）。`ctx.ask is None` / 回答畸形 / 抛异常 = 「未获同意」（`needs_approval`），超时 / 取消 = `no_answer`，绝不默认通过。
- **会话**（`fixsession.SESSIONS`）：同一时刻一个；id 是 `secrets.token_urlsafe`、比较 `compare_digest`、按项目 id 作用域（别的项目 404）。循环在**本进程**线程里跑（工具要碰应用状态），
  模型只有 `HttpModel` 一条出站路径；密钥只在内存，卡片文字过 `Redactor` + `readscope.scrub`，SSE `ai.fix` 只带 `{pj, fix_id}`（「重读」提示），状态以 `GET /api/ai/fix/<id>` 为准。
  卡片回答 `POST …/answer {card_id, answer, text?}` 按卡种类校验（坏回答 400、过期卡 409）；`POST …/cancel` 唤醒阻塞中的工具。预算：80 轮 / 60 分钟（含用户思考时间）/ 120 万 token（ADR 0221 §十一，2026-11-30 翻倍）；`finish` 之后不再请求模型。
- **连接**：`connection()` 只认当前选中的第三方 API 接口（有地址 / 密钥 / 型号、地址过 `check_base_url`）；只连了 CLI 时由 D3 的 MCP 接法接手（见下一节），`ai_fix_available` 随之为真。
- **应用验证（2026-10-25，ADR 0149 修订）**：生产 `try_run` 的 `script` 模式经 `fixverification` 消费同一准备会话的
  check → 单次运行批准卡 → 原 action id/config_revision → launch/finalize/report；不自批安装或运行意图，不切解释器。
  卡片披露真实 cwd/写入范围/执行方式，旧临时副本授权不代替这次批准；取消只管本次 action，过期/被替代即拒。
  同一次修复里同一句卡面（运行方式 / 工作目录 / 写入模式都在句子里）批准过一次不再问（`FixContext.run_verification_approved`，ADR 0239 D4-1）；卡面变了、拒绝过的都再问。
  `switch_workdir` 经明确批准与快照走已有 `workdir.set_mode`，改动/回滚后退役旧 worker，守卫不变。
  `finish(fixed)` 须匹配本会话最后一次实际成功执行的 session/revision/plan/attempt；`execution_finished` 不能单独证明修好，
  还须是准备会话的 `completed/succeeded` 或 `partial/execution_finished_no_figure`。缺包待重跑、登记失败、部分图捕获失败
  均不算证据。任何可能改执行结果的工具（含失败后的部分改动）使证据与依赖缓存失效。`no_figures` 允许证明脚本已执行完，
  不证明可编辑；转写仍另行交接。
  `read_run_report` 保留 nested `result.error` 与实际 launch/workdir。前端收尾复查照旧；诊断包仍只记审计摘要。
  看护 `tests/test_fix_application_verification.py`、`tests/test_fixasks.py`、`tests/test_ai_fix_endpoint.py`。

### 转换目标由 Tavotto 代写（TVD-BCZ0 方案 A，`engine/convertwrite.py`、`fixmcp.py` 转换模式，ADR 0143 修订 2026-11-02）

- **根因**：Windows `windows.sandbox="unelevated"` 之下命令能跑，但 Codex 自带的 file_change / apply_patch **一律 `Failed to write file`**（Lab run `20261102T055146Z-8fc66e`，OpenAI 官方模型，Codex 0.164：读完源码与数据、写目标时 file_change `status=failed`，模型按提示词停下，目标缺失）。DeepSeek 那次成功只因为它恰好用 shell 写文件。
- **做法**：转换会话里由 Tavotto 在沙盒外写目标文件。复用修复模式的服务进程：`tavotto fix-mcp --url … --convert-id <会话>`（与 `--fix-id` 互斥）换一个工具集——`tools/list` 是 `fixmcp.CONVERT_TOOL` 写死的一条（不回调），
  `tools/call` → `POST /api/ai/convert/<id>/target {content}` → `convertwrite.write`。服务名 `tavotto_convert`，工具 `write_conversion_target`，参数只有 `content`（整份脚本，UTF-8 文本）；额外参数（如 `path`）在 MCP 层就被丢掉，**目标路径只有 Tavotto 定**（`Grant.target` = `cand.target`）。
- **鉴权**：每个转换会话一枚随机令牌（`convertwrite.open_grant`，`ai_bridge.run` 在 `_cmd` 之前开），**只经子进程环境变量 `TAVOTTO_CONVERT_TOKEN`**（Codex 的 `env_vars` 只列变量名），不进 argv、不进日志；头 `X-Tavotto-Convert-Token`；
  `security._session_guard` 只认「`POST /api/ai/convert/<该会话>/target` + 对应令牌」；会话终态（`_finish_session`）/ 被拒绝的尝试（`_drop_attempt_files`）即 `close`，另有 3 小时兜底寿命。令牌错 / 别的会话 / 已结束 = 401（guard）或 403 `convert_tool_forbidden`，不区分原因。
- **上限与失败码**：`MAX_BYTES` = 2 MiB（超限拒绝，不截断）；闭集失败码 `bad_content | empty | too_large | target_unsafe（目标是符号链接/目录）| write_failed`；写入走 `atomicio.write_bytes`。只记闭集码与字节数（`cand.extras["target_tool"] = {calls, ok, last_code, bytes}`）。
- **注入**：`CodexAgent.build_command` 在**所有平台**追加 `ai_agents._codex_convert_mcp_args(ctx.convert_mcp)`（本次调用级 `-c mcp_servers.tavotto_convert.{command,args,env_vars,tool_timeout_sec,startup_timeout_sec,default_tools_approval_mode="approve"}`，与修复会话同一写法）；Windows 上与 `windows.sandbox="unelevated"` 并存。
  适配器声明 `convert_write_tool = True` 才开（只有 Codex）。**Claude Code 不加**：它自带的 Write 不经 Codex 的 Windows 沙盒，没有失败证据，改它会动一条已验证的路径；内置执行器本来就由 Tavotto 写文件。
- **提示词**：`ai_prompt_pack.convert_prompt(write_tool=True)` 用 `rule_write_tool` 替换 `rule_write_fail`——“写目标文件只能调用 MCP 工具 write_conversion_target（参数 content 是整份脚本，一次写入）；不要用文件编辑工具、apply_patch 或命令写目标文件。如果这个工具返回失败，直接说明它给出的失败原因并停止，不要换别的方式或位置写。”；Windows 的 cmd.exe 一条保留。`prompt_for` 读 `cand.extras["write_tool"]`（桥按适配器声明写）。
- **判定**：写入之后的校验 / 写回流程不变。`ai_convert.write_denied` 增第三种形状：`target_tool.calls > 0` 且没有一次成功 → 目标缺失时判 `agent_write_denied`（不可修正）。运行事实多一项 `target_tool_ok`（布尔，权威来源是 `convertwrite.ok`，不看事件；`merge_run_facts` 取或，没有该工具的会话是 None），
  登记进 `exectrace.ATTRIBUTES` 的 `cli_target_tool_ok` 与「AI 会话结束」日志的 `cli_target_tool_ok=`。
- **看护**：`tests/test_convert_write_tool.py`（工具本体、令牌、HTTP guard、fixmcp 转换模式、argv 各平台、提示词、`agent_write_denied` 新形状、假 Codex 端到端）、`tests/test_windows_regressions.py::test_codex_convert_on_windows_has_unelevated_sandbox_and_tavotto_write_tool`。

### Windows 转换「不受沙盒限制」开关（TVD-BCZ0 方案 B，叠在方案 A 上）

- **语义**：设置里一个开关「转换时允许 AI 不受沙盒限制」（存 `config.json` 的 `ai.convert_unsandboxed_windows`，**默认关**，只认明确的 `True`；入口 `config.convert_unsandboxed_windows()` / `set_…`）。**只在 Windows 上显示与生效**：`/api/ai/capabilities` 只在 Windows 给 `convert_unsandboxed_windows` 这一键（前端据此决定显示），`PUT /api/ai/convert-unsandboxed` 非 Windows 返回 400。界面只有这一行开关，不加说明 / 警告横条（用户硬性要求）。
- **argv 规则**：`ai_agents.codex_sandbox_policy(ctx)`——只有 (Windows ∧ `ctx.convert_task` ∧ `ctx.convert_unsandboxed`) 才是 `--sandbox danger-full-access` 且**不再带** `windows.sandbox` 覆盖；其余（改图 / 修复会话、非 Windows、开关关）与方案 A 逐字一致。「是否转换」与设置值由 `ai_bridge` 构造转换命令处（`cmd_kw`，含修正轮）**显式**写进 `RunContext`，适配器不读全局配置。方案 A 的代写 MCP 工具照旧注入。
- **诊断**：闭集事实 `sandbox_mode`（`workspace_write` / `unelevated` / `unsandboxed`，`ai_agents.SANDBOX_MODES`），由**实际 argv** 反推（`sandbox_mode_of`），进「AI 会话结束」日志（`sandbox_mode=`，经 `logsafe.known` 明文）与 exectrace `agent_run` 的 `cli_sandbox_mode`。诊断包里据此看出用户开没开。
- **看护**：`tests/test_convert_unsandboxed.py`（四种组合 argv、关时与方案 A 逐字一致、配置默认值与读写、诊断事实、API）、`tests/test_windows_regressions.py::test_codex_windows_convert_switch_picks_danger_full_access_or_unelevated`、`web/src/components/settings/ConvertSandboxRow.test.tsx`。
  **待 Windows Lab 用官方模型验证**：真 Codex 0.164 在 unelevated 沙盒里能否拉起 MCP 子进程（`tavotto-cli.exe`）并调用该工具（修复会话的 MCP 在 Windows 上同样依赖这一点）。

### 模型自带的服务端联网搜索（ADR 0221 §十-2，第 11 期，`ai_catalog.server_tools` + `wires` 的 `server_tools` + `fixsession._offer_server_search`）

只有**修复会话**（`fix_environment`）、**内置循环**、提供方在**官方端点 + 协议**上支持时才有；其余路径（改图、`ai_structured`、CLI 连接）请求体逐字不变。

- **能力登记的唯一出处**：`ai_catalog.json` 顶层 `server_tools`（origin + wire + 能力名 + 必填 `source` 出处）；`ai_catalog.server_tools(base_url, wire)` 是唯一的读取点（坏行 = `CatalogError`）。目前两行：`https://api.anthropic.com` × `anthropic`、`https://api.openai.com` × `openai-responses`，能力名只有 `web_search`。**中转站 / 自填接口 / 兼容网关 / Chat Completions / siwc / 账号登录（Bearer）一律不登记也不开**——无法确认它们转发该工具，也没有依据。加一家 = 加一行 + 官方文档出处 + 该 wire 能翻译这个能力名。
- **`verified`**：每行必填布尔 `verified` + `verified_note`；`ai_catalog.server_tools` **只返回 `verified: true` 的行**（真服务冒烟过才开放，note 写日期与结论），缺字段 = `CatalogError`。2026-11-30：OpenAI 行 `true`（gpt-6-luna、Responses、`store=false`，两轮通过含原样回放 `web_search_call`）。2026-12-01：Anthropic 行 `true`（claude-haiku-5-5 与 claude-sonnet-5-5，Messages API，各两轮通过含原样回放 `server_tool_use` / `web_search_tool_result`；`pause_turn` 未在真服务上触发过）。
- **wire 层**：`AnthropicWire` / `OpenAIResponsesWire` 的 `build(..., server_tools=())`。能力名由 wire 翻成自己协议的工具定义，标识是 `wires.py` 里的常量（`ANTHROPIC_WEB_SEARCH_TYPE`、`ANTHROPIC_WEB_SEARCH_MAX_USES`、`RESPONSES_WEB_SEARCH_TYPE`，出处写在常量旁）。`HttpModel` 只在**非空**时才传这个参数（照 `reader` 的写法），所以 chat / siwc 的调用形状不变、关时请求体与以前**逐字节**相同。服务端工具排在本地工具之后，缓存断点仍在最后一个本地工具上。
- **回复块不是本地调用**：Anthropic 的 `server_tool_use` / `web_search_tool_result`、Responses 的 `web_search_call` 不进 `Turn.tool_calls`（不会被执行、不要求回 `tool_result`），但**必须随 `Turn.native` 原样回放**（Anthropic 文档：少了 `encrypted_content` 会 400）。次数记在 `Usage.server_searches`（Anthropic 取 `usage.server_tool_use.web_search_requests`，缺则数块；Responses 数 `web_search_call` 条目）。`stop_reason: pause_turn` → `Turn.stop == "pause"`，loop 把这一轮原样入历史后**不追加 user 消息**直接续接，连续超过 `MAX_PAUSE_CONTINUATIONS` = 失败 `pause_turn_limit`。Responses 的截断续接遇到含 `web_search_call` 的轮不留 `reasoning`（缺配对项会被拒）。
- **查询原文只存在于内存的 `Turn.native`**：它不是 `ToolResult`，所以不会进 `ctx.transcript`（诊断包「修复经过」）；审计 / usage 事件只有次数；不请求 `include: web_search_call.action.sources`。**别把 `Turn.native` 序列化到任何地方。**
- **同意**：`FixSessions._work` 在 `loop.run` 之前（工作线程里，不在会话锁内）先问 `change.approve(ctx, "server_web_search", …)`，每会话一次。同意才设 `HttpModel.server_tools_resolver`（默认 None = 永远不附带）并给系统提示加一句「查询里不要放路径、用户名、项目名、数据内容」（`FixToolset.web_search_rule`，没同意时系统提示逐字不变）；拒绝 / 超时 / 取消 = 本会话不附带。解析器**每次构造请求时按当前路由**（`base_url` + 协议）解析，所以第一轮换协议后不会把工具带到不支持的路由上。卡片文案在前端按 `card.tool === 'server_web_search'` 走 i18n（`workspace.json` 的 `aiFix` 下 `searchTitle` / `searchConfirm`）。
- **提供方拒绝该工具**（账号没开通 / 型号不支持，通常是 400）：带工具的请求在**从未成功过**时被 400 / 422 拒了，`HttpModel` 去掉服务端工具重发一次，本会话不再附带；**不看响应体、不写 `dropped_fields`、不写连接记录**。带工具成功过之后的 400 不再归咎于它。
- **混合回合**（同一轮既有未执行的服务端搜索、又有本地工具调用）：下一条 user 消息只能含 `tool_result`，所以 loop 在这种回合后**不追加预算提醒等 user 文本**（`_server_call_pending`），提醒级别不记，顺延到下一轮补发。
- **降级重发前清历史**：去掉服务端工具重发前，`_strip_server_blocks` 剔除历史里的 `server_tool_use` / `*_tool_result` / `web_search_call` 与文本块的 `citations`，剔空的 assistant 轮整条删掉；否则残留块在没有工具定义的请求里会让重发也 400。
- **审计**（ADR 0149 §五）：会话收尾写一行 `tool=server_web_search, tier=outward, args={"uses": N}`，同意是 `approved_by=user`、拒绝是 `blocked`（N=0）。只有次数，不记查询。
- **看护**：`tests/test_fix_provider_web_search.py`（金样请求体、块解析与回放、目录登记、拒绝降级、pause 续接、会话级同意 / 拒绝 / 不支持 / Bearer、哨兵查询串不出现在审计 / 转录 / 诊断 / 公开状态）、`web/src/components/AiFixFlow.test.tsx`。**没有真服务验证**：两个工具标识与 OpenAI `store=false` 下回放 `web_search_call` 条目是否被接受，都只按文档核对。
