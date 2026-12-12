# AI 修复工具箱 D3：CLI 经 MCP 修复模式、参考图、看门狗与沙盒

> 本细则由 `ai-agent-bridge.md` 拆出（该文件原出自 `src/tavotto/AGENTS.md`「编码 Agent 桥」）（2026-12-07，原文件 278 KB 超过单次读取上限，按主题拆成多份各自一次读完；正文逐字未改）。
> 出处、完整看护用例清单与「必守要点」压缩前原文见 `ai-agent-bridge.md` 头部。
> 看护用例：`tests/test_fixmcp.py`

<!-- agents-route
sheet: src/tavotto/AGENTS.md
order: 247
改到: `fixmcp.py`、`fixsession.py`、`ai_agents.py`（CLI 的 MCP 接入）
主题: 修复工具箱 D3 MCP / 看门狗 / 沙盒 → `ai-fixtools-mcp-and-guards.md`
必守要点: 改 CLI 经 MCP 修复模式、参考图预算、看门狗、沙盒前先读本细则；全文在细则里
-->

### D3：CLI 经 MCP 修复模式（`engine/fixmcp.py`、`fixsession.py` 的 CLI 分支、`ai_agents` 的 `build_fix_command`）

只连了 Codex / Claude Code 时，同一个修复会话起那个 CLI；CLI 经 `tavotto fix-mcp`（`engine/cli.py` 的子命令，冻结产物里用同目录 console 版 `tavotto-cli`，`fixsession.mcp_launcher`）调同一张 `REGISTRY`。看护 `tests/test_fixcli.py`、`tests/test_fixmcp.py`、`tests/test_ai_fix_endpoint.py`。

- **选谁**：`POST /api/ai/fix` 先看 `fixsession.connection()`（API 连接，走内置循环，不变）；没有才取 `ai_bridge.fix_cli_agent()`（第一个 `usable` 且适配器覆写了 `build_fix_command` 的 Agent；通用层没有 `if agent == …`）。`ai_fix_available = connection() or cli_agent()`。
  命令由 `ai_bridge.fix_cli_command` 构造（与 `_cmd` 同一套：`resolve` 出的启动 argv、`spawn_overrides` 的第三方接口注入、`spawn_env` 的 PATH），再起进程用 `ai_bridge._popen`（自成进程组、stdin DEVNULL、UTF-8）。
- **启动参数契约**（令牌**不在**任何一个 argv 里，只在子进程环境 `TAVOTTO_FIX_TOKEN`）：
  - Codex：`codex exec -C <项目> --sandbox read-only --skip-git-repo-check -c mcp_servers.tavotto_fix.command=… -c …args=[…,"fix-mcp","--url",…,"--fix-id",…] -c …env_vars=["TAVOTTO_FIX_TOKEN"] -c …tool_timeout_sec=<`fixsession.CLI_TOOL_TIMEOUT_S`> -c …startup_timeout_sec=60 -c approval_policy="never" <提示词>`（`-c` 的值是 TOML；`env_vars` 只列变量名，由 Codex 从它自己的环境转给 MCP 子进程）。
  - Claude Code：`claude -p <提示词> --permission-mode dontAsk --allowedTools=mcp__tavotto_fix__* --settings <JSON> --mcp-config <JSON> --strict-mcp-config`；环境多一个 `MCP_TOOL_TIMEOUT`（毫秒，长于卡片超时）。MCP 配置里的 `env` 是 `{"TAVOTTO_FIX_TOKEN": "${TAVOTTO_FIX_TOKEN}"}`，由 Claude 从它自己的环境展开。
  - 提示词 = 内置循环**同一份** `SYSTEM_PROMPT` + 一段 CLI 补充（工具叫什么、结论只能经 `finish`）+ 首条消息，超 12000 字符截断（命令行长度）。
- **只读口径与已接受的风险（维护者裁决）**：两边的自带命令行都只许只读，所有改动只能经 MCP 工具。**Claude**：`--settings` 的 `permissions.deny` 里 `Read(~/<DENY_HOME_RELATIVE 每项>)` / `Read(~/<项>/**)`、`Read(**/<DENY_NAME_PATTERNS 每项>)` / `Read(//**/<项>)`、Tavotto 自己的 `config.json`
  （全部由 `readscope.deny_spec()` **每次现读表生成**，不手抄；Claude 把 Read 规则也用在 Grep / Glob 上）；另 deny `Edit` / `Write` / `MultiEdit` / `NotebookEdit` / `WebFetch` / `WebSearch` 与 `Bash(*>*)` / `Bash(*tee *)` / `Bash(*sed -i*)` / `Bash(*-exec*)`；
  `allow` 只有 MCP 工具、`Read` / `Grep` / `Glob`、与白名单里的只读命令（`ls` `pwd` `which` `file` `stat` `wc` `uname` `pip list|freeze|show` `conda list|env list`，及精确的 `python --version` 等）。
  **白名单故意不含 `cat` / `head` / `tail` / `grep`**：它们能绕过 `Read` 的 deny 读凭据位置，读内容走 `Read` / `Grep` / `Glob` 或 MCP 的 `read_file`。`id_*` 的 `.pub` 豁免在 Claude 的规则里表达不出来（`id_rsa.pub` 也被拦，偏严）。
  **Codex**：`--sandbox read-only`——写被沙盒拦，但它的自带命令行**读不受限**，`DENY` 管不到它；这是维护者「接受 Codex 这边的风险，两边都开放」的裁决，不是遗漏。Codex 的自带命令行不经 `run_tool`，所以不进 `fix_audit.jsonl`。
- **回调**：`GET /api/ai/fix/<id>/tools`（`[{name, description, inputSchema}]`，来自 `REGISTRY`，**不含 tier / waits_for_user**）与 `POST /api/ai/fix/<id>/tool {name, arguments}` → `{content, is_error}`。
  令牌头 `X-Tavotto-Fix-Token`；`security._session_guard` 在 cookie / 本机凭据之后多认这一种 scoped token，**只认这两个路径 + 对应方法 + 对应会话**（`SESSIONS.token_valid`）；Host / Origin 校验照旧在前。错令牌 / 别的会话 / 已结束 / 已取消 = 401（guard）或 403 `fix_tool_forbidden`（处理器）。
  `call_tool` 在 `s.tool_lock` 里串行执行 `run_tool(tool, s.ctx, args, s.audit)`；等用户点卡片的上限仍是 `ASK_TIMEOUT`，取消立即返回（`ctx.ask` 的取消）。
- **会话**：`SESSIONS.start(cli=构造器)`；`_work_cli` 起进程、读掉 stdout 丢弃（不入日志、不当结论）、轮询：取消 → 结束；`finish` 之后给 `FINISH_GRACE`（20 秒）收尾，到点结束；超 `FIX_LIMITS.max_seconds` → `budget`。
  结束只用 `ai_bridge._terminate` / `_await_exit`（POSIX `killpg` 自己的进程组、Windows `taskkill /T /PID`），**绝不按名字杀**。没调 `finish` 就退出 = `failed`，`reason ∈ {cli_no_finish, cli_exit, cli_start, budget}`（前端落到「AI 这次没能修好」那句，无需新文案）。
- **卫生**：MCP 配置只在本次启动参数里，**不写 `~/.codex`、`~/.claude`**（用例用假主目录断言）；Tavotto 不读、不存 CLI 的登录凭据；回环请求显式绕开系统代理；`fix-mcp` 的 stdout 归协议独占，没有令牌或 URL 不是 `http://127.0.0.1:` 就退出码 2。
- **真机核实（2026-10-24，Codex 0.163.0 / Claude Code 2.1.310，隔离数据目录 + 假执行器）**：两边整链都走通（CLI → `tavotto fix-mcp` → 回调 → `run_tool` → 弹卡 → `finish`），`env_vars` 转令牌、`${VAR}` 展开、`--strict-mcp-config`、`dontAsk` 均生效，`~/.codex` / `~/.claude` 未被写。真机发现并已修：Codex exec 模式下 MCP 工具默认要它自己的审批、没人点就一直挂着 → 本服务加 `default_tools_approval_mode="approve"`（要用户点头的改动仍由 Tavotto 弹卡）；Claude Code 2.1 已没有 `MultiEdit`（deny 里写它会报 matches no known tool）。仍知：Codex 没有 `--strict-mcp-config` 的对应项，用户自己在 `~/.codex/config.toml` 配的其它 MCP 服务也会出现在修复会话里（它们的工具仍走 Codex 默认审批，exec 模式下不会自动执行）。
- **没有可用环境的路（D3 真机后）**：`SYSTEM_PROMPT` 的 3b 条（内置循环与 CLI 共用）；`change_python` 的 `version` 可省，`FixContext.python_changer` 由应用注入 `executors.default_python_changer`
  （`pyversionfix.plan_python_change` 推范围 + `apply_python_change` 在受管环境另建一代并按联合计划补脚本依赖，建好后 `managedenv.python_of` 给新解释器、登记成环境 id）；`list_environments` 为空时文字里点名 `change_python`。看护 `tests/test_fixflow_noenv.py`。
- **进度与卡住**（`fixsession.py`，看护 `tests/test_fixstall.py`）：公开状态 `activity = {tool, phase: start|end|denied, detail, at_ms}`（`detail` 只取 packages / package / module / name、脱敏、≤60 字，路径与其它参数不进）、
  `stalled = {reason, detail}`（`reason ∈ cli_waiting_approval | cli_tool_not_delivered | stalled`）。来源：内置循环包装工具 handler 的开始 / 结束；CLI 每次 `/tool` 回调；CLI 结构化输出
  （Codex `exec --json`、Claude `-p --output-format stream-json --verbose`）经适配器的 `fix_event_parser()` 逐行解析成 `mcp_begin / mcp_end / approval / denied / output`——**只用于进度与卡住线索，从不当结论**。
  看门狗线程（每会话一个，`_watch`）：`DELIVER_WAIT`=20 s 内 CLI 报告的调用没收到回调 → `cli_tool_not_delivered`；出现 CLI 审批请求 → `cli_waiting_approval`（回调一到即解除）；`STALL_IDLE`=120 s 无工具在跑、无 CLI 输出 / 模型事件 → `stalled`；
  等卡片（`state=waiting`）不算；在途工具有独立上限（`TOOL_TIMEOUT` 与本会话 `limits.max_seconds` 的较小值），到点显示 `stalled` 并传取消，工具真正退出前不释放占位。卡住持续 `STALL_HARD`=300 s 自动取消：`stall_code` 记下，`_settle` 判 `failed` + 该原因码；内置循环的模型请求挂住、循环线程回不来时 `FORCE_SETTLE`=10 s 后看门狗强行收尾（`_settle` 幂等，迟到的循环线程不再改结局）。
  卡住与自动取消、Claude 的权限拒绝（`cli_permission_denied`）都写 `fix_audit.jsonl`（`tool=_session`）。
- **Codex 的取舍**：`--ignore-user-config` 仅在 `endpoint_args` 非空（Tavotto 显式给了 provider）时加并带 `-m <接口型号>`；官方登录态不加。**没核实的**：Codex `--json` 里 MCP 调用 / 审批事件的确切字段名（解析器按 `item.*` 的 `type` 含 `mcp` / `approval` 写，且对未知事件一律当「有输出」）。
- **`change_python` 的旧代租约与回滚（Codex #1383 P2）**：换到新一代后 `deprepair._run_generation` 会 `managedenv.retire_unused` 删掉没人占着的旧代，所以 `change_python` 动手前给项目当前用的受管环境那一代
  （`managedenv.python_of` 与设置里记着的受管解释器）加 **保留型**租约 `envlease.acquire_retain`（`fix:<会话>`；与 native 占用在同一模块、两种用途：保留型只让 `deprepair._generation_in_use` 不清这一代，**不**被 `envlease.mutating()` 当成 native 会话拒绝——用 native 租约会把换代事务自己挡死；真正的 native 会话仍照旧拒绝换代），换成功则持到会话收尾（`_settle` → `ctx.release_leases()`，finish / 取消 / 失败 / 自动取消都走），没换成立即放（`release_retain`）。
  快照多存 `managed = {generation}`；`rollback` 先核旧代解释器真的在（不在 = `rollback_target_gone`，**一个字不改**），再恢复设置、`managedenv.activate` 指回旧代并让池 / 缓存放弃新一代，恢复后核设置里记着的解释器在不在（不在同样 `rollback_target_gone`，不报成功）。
  `FixContext.cancel`（= 会话的 `s.cancel`）同样传给 pip 安装/卸载执行器（含逐项执行前复查），并传给缺省换 Python 执行器 `_default_python_changer(req, cancel)`，规划完、动手前先看一眼（与 #1381 同一件事）。看护 `tests/test_fixrollback_managed.py`。

### 整理数据的 MCP 模式（ADR 0215 2026-12-07 第二节修订）

`tavotto fix-mcp` 的第三种模式 `--prepare-id <整理会话 id>`（`fixmcp.Callback(prepare=True)`）：同修复模式的形状（`tools/list` 与 `tools/call` 都回调），路径 `/api/ai/data-prepare/<sid>/mcp/tools|tool`，令牌 `TAVOTTO_PREPARE_TOKEN` / `X-Tavotto-Prepare-Token`（`security.PREPARE_TOKEN_HEADER` 与 `fixmcp.PREPARE_TOKEN_HEADER` 两处各写一份，`tests/test_ai_data_prepare_cli.py` 钉同源）。
适配器入口 `AgentDefinition.build_prepare_command(PrepareRunContext)`（默认 None = 不支持）：与修复命令的区别是**整理不走 `fix_cli_command`**（不注入第三方接口）、提示词走 stdin、Claude 用 `--tools ""` 而不是只读白名单（数据只许经 MCP 工具到达模型）。全文与取舍见 ADR 0215 该节、`ai-changeplan-and-data-prepare.md`。看护 `tests/test_ai_data_prepare_cli.py`。

### 2026-10-25 补充参考与会话期限

转换缺少输入时，用户在原因卡补充项目相对路径，显式重试提交 `reference_files`；原因中的多行代码完整保留在卡片正文，超限不截断命令；全流程见 ADR 0143。
`convertcontext.selected_paths` 是读策略的共同入口，不能绕过敏感路径、链接、脱敏和摘要校验。
修复会话的总期限从创建开始计时（包括等卡片确认），与单工具期限分开。总期限到达记 `budget` 并传播取消；
工具收尾期间保留占用，不把已有取消/期限结局重新标成 stalled。看护 `test_fixstall.py`、`test_fixmcp.py`。

### 转换的保真失败与协议回放

`convertfidelity.raster_drawing` 只报告候选 AST 中能静态指认的 Pillow 像素绘制调用；
字体度量与照片读取放行，存在重绑定的不明确接收者不据此判错。内置 `check` 与最终采用前检查共用判据；
`raster_drawing` 阻止把“Pillow 画完再 imshow”称为可编辑转写。没有命中不是全面保真证明。
看护 `test_convert_fidelity.py` 和 `test_ai_convert.py` 的真实会话收尾用例。

长转换允许单响应 32768 token（含模型思考），建议按约 6000 字符分块；完整接收的代码块不因超过建议值而丢弃，
实际创建 / 覆盖 / 累计追加仍核同一个 200 KiB UTF-8 文件上限。所有调用仍受配置的 token、时间、轮数预算约束。
共享 loop 截断后只保留协议可回放的思考状态，拒绝该轮文字与工具，反馈让模型继续；连续三次截断终止，正常响应重置连续计数。
成功工具结果接替临时续写状态；manual thinking 保留签名前缀，其余 Anthropic 历史变化后清失效签名。转换的写入拒绝保留有界原错误现场，不能只反馈 mkdir 建议。
错误参数经同源 schema 反馈；非对象参数仅在回放时换成空对象并配对原错误结果，不能执行。缺失/重复调用 ID 整批拒绝并反馈，连续三次终止。
恢复不能绕过取消、校验次数、权限与用户确认；思考只在模型历史中，不进日志。完整契约与看护见 ADR 0147「共享恢复循环」。
默认单次请求 300 秒，总期限仍会截断它，用户取消仍随时生效。
Anthropic adaptive thinking 的签名绑定历史前缀；客户端压缩工具结果后删除历史内全部 thinking / redacted_thinking 块，
保留工具调用及结果，不改用户推理强度。manual/budget 模式要求末轮思考块，保持追加历史并沿用总预算。
依据：[官方排错规则](https://platform.claude.com/docs/en/build-with-claude/thinking-troubleshooting)。
看护 `test_agent_runner_media.py` 的接收端前缀验证，不能只断言请求 JSON 形状。
内置失败只把闭集短码沿 Task Core 传给卡片；不传供应商错误体、模型思考或用户内容。

### 参考图尺寸与上下文预算

`imageheader.image_dimensions` 是 PNG / JPEG / GIF / WebP 画布尺寸的标准库只读入口，
转换对照与内置模型图片预算共用。WebP 的 VP8 / VP8L / VP8X 分别读取图像或扩展画布头；
不解码像素、不把头部识别当作完整文件校验，未知 / 截断头继续保守估算。
`read_image` 向模型交付实际像素宽高；不能把小 WebP 当作未知大图触发压缩、反复丢掉源码与参考。
Windows 的路径 stat 与句柄 fstat 可能给 ctime 不同含义，只在同一 API 内比较变化时间，
跨 API 仍比较设备、inode、大小和 mtime；读取前后的身份校验与拒绝替换不变。
看护 `test_image_header.py`、`test_agent_runner_media.py`；后者直接断言接收端后续请求仍带源码和图像。

- **应用内托管安装 Codex（`engine/managedcli.py`，锁 `resources/managed_cli_lock.json`，2026-10-29）**：`start_install("codex")` 在锁里有
  的平台（darwin arm64/x64、win32 x64、linux x64）走托管：registry.npmjs.org 的 `@openai/codex@<版本>-<平台>` 主 → registry.npmmirror.com
  上同一个 tgz（字节相同、同一个 sha256 / integrity；解开后整棵树 `tree_sha256`）。2026-11-04 起不再用 GitHub 的
  `codex-package-<triple>`：0.166.0 起它比 npm 包多一个 `bin/codex-exec-server`，两来源解不出同一棵树（#1716）；**大陆环境镜像在前**（`cli_for` 稳定重排；地区只读壳写进 `TAVOTTO_NETWORK_REGION` 的结论、经 `netregion.region_is_cn`，ADR 0121 唯一判据；#1744：大陆直连 npmjs 约 2 MB/s，慢不到换源门槛，每次白等约一分钟）；慢了换源（判据同私有 Python，ADR 0112）、hash 不符不重试不换源；装到 `data_dir()/cli/codex/<版本>-<树摘要>/`，
  `current.json` 原子切换；`search_locations` 首位 / `candidates` 在 PATH 之前，source=`managed`。**装好不登录**
  （登录由前端在 done 后调既有 login 接口）。其余平台与其它 Agent 回落 npm。升版本用 `scripts/managed_cli_lock.py`
  （`--update` / `--check [--online]` / `--latest`）；**每次发版都升到 npm latest**（`docs/RELEASING.md`「发一个新版本」第 2 步，
  用户 2026-11-04 拍板：锁落后于桌面版写进共用型号清单的版本时，`cli_update` 给不出「应用内装」，用户选到新型号只能自己更新）。install 状态 `{status, progress 0–1, phase, via, code}`；错误码见 `managedcli.ERROR_CODES`，
  文案在 `errors.json` 的 `engine.managedCliError.*`。传输层与 privatepython 同判据但独立实现（理由见模块头）。
- **应用内托管安装 Claude Code（同一套机制，2026-10-29）**：锁里 `clis.claude.sources` 逐项声明来源（`SOURCE_PREFIXES` 登记每个 CLI 允许的
  来源键与 URL 前缀）：registry.npmmirror.com 的 `@anthropic-ai/claude-code-<平台>`（tgz，`only` 只取 `package/<二进制>`，
  package.json / 许可证不进树）主 → `downloads.claude.ai/claude-code-releases/<版本>/<平台>/<二进制>` 裸文件（`raw`：下载物就是入口文件，
  sha256 取自官方 `manifest.json`）；两个来源的二进制**逐字节相同**（`--update --cli claude` 时核）。**条款红线**：只原样下载 + 校验 + 解包，
  不改、不重打包二进制；每个用户用自己的凭据；Tavotto 不做 Claude.ai 登录页、不收集 / 存储 / 转发 token——登录完全是 claude 自己的
  `claude auth login`（`LoginSpec` background，无 TTY 可用；授权地址只从输出里取主机精确命中 `claude.ai` / `claude.com` /
  `platform.claude.com` 的 https 地址）。托管那份的子进程环境带 `DISABLE_AUTOUPDATER=1`（`managedcli.child_env`，由 `ai_agents.spawn_env`
  统一加；版本只由锁控制）。就绪判定仍是 `claude auth status`（只取 `loggedIn`）。前端文案 `engine.managedCliError.*` 带 `{{product}}`，
  Codex / Claude Code 共用；订阅登录卡（`MethodList`）在 agent 没装时不置灰，点开走 `AgentStepAction`「安装并登录」。
  升版本：`python scripts/managed_cli_lock.py --update <版本> --cli claude`。

### 无输出看门狗（`ai.stalled`）

`ai_bridge._SilenceWatch`：每个 CLI 进程一个，只观察。stdout 静默达 `STALL_AFTER_S`（120）发一次 `ai.stalled{session, stalled: true, idle_s}`，再有输出发 `{stalled: false}` 复位；**不杀进程**（慢慢思考的模型会被误杀），总超时 `TIMEOUT_S` 不变。状态只在看门狗对象里、不进会话字典。前端 `aiStore.setStalled` 把它翻译成状态行「AI 已经 N 秒没有动静」+「取消 / 重试」（重试 = 取消、等收尾、再原样重发）。看护 `tests/test_ai_silence_watch.py`、`assistantStalled.test.tsx`。

### 外部 CLI 的沙盒与写入行为在目标平台真跑（错题本 L-130 升级，2026-11-09）

接外部 CLI 的写入、沙盒，或「失败后指望模型换参数重试」这类行为，目标平台用真 CLI 跑一次；假 CLI 绿只证明我方编排。
进不了 CI 就在 PR 写明未验，并排进 Windows Lab。按平台分档的能力，先列每个平台默认落在哪一档，再让那一档的完整流程在
该平台走一遍；恢复路径在工具控制流里接通明确授权，别只靠模型按提示自行重试。为什么：转换链路用例全用不带沙盒的假 Codex，Windows unelevated 沙盒里自带写入工具一律失败（#1604）；
写大文件时事件流静默、写入被拒后换位置写，都是真模型才复现（#1628）；2026-11-07 一份用户反馈：Windows 没有第①档
沙盒，命令一律返回 `sandbox_unavailable`，设计指望模型带 `outside_sandbox` 重试，真模型没重试，用户批准修复后什么都没
发生（#1793）。看护：只靠人记。
