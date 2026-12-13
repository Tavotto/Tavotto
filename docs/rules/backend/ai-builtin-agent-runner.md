# 内置执行器与 SIWC

> 本细则由 `ai-agent-bridge.md` 拆出（该文件原出自 `src/tavotto/AGENTS.md`「编码 Agent 桥」）（2026-12-07，原文件 278 KB 超过单次读取上限，按主题拆成多份各自一次读完；正文逐字未改）。
> 出处、完整看护用例清单与「必守要点」压缩前原文见 `ai-agent-bridge.md` 头部。
> 看护用例：`tests/test_agent_runner.py`、`tests/test_agent_runner_siwc.py`、`tests/test_siwc_auth.py`、`tests/test_siwc_login.py`

<!-- agents-route
sheet: src/tavotto/AGENTS.md
order: 242
改到: `engine/agent_runner/`、`siwc_auth.py`、`siwc_login.py`、`siwc_store.py`
主题: 内置执行器 / SIWC → `ai-builtin-agent-runner.md`
必守要点: 改内置执行器与 SIWC（令牌 / 登录 / 凭据）前先读本细则；全文在细则里
-->

## 内置执行器（`engine/agent_runner/`，ADR 0147，第一阶段核心循环 + 第二阶段已接入改图）

改图助手自己跑「模型 ↔ 工具」循环的独立子进程，不借 Codex / Claude Code CLI。第二阶段（「连接 AI」改造）已把它注册进改图执行路径，
见下一节「连接」；`AGENT_REGISTRY` 仍只有两家 CLI。看护 `tests/test_agent_runner.py`、`tests/test_outbound_https_trust.py`、`tests/test_ai_connections.py`。

- **边界**：纯标准库、3.10 可跑；不 import 科学栈，**不 import `ai_bridge` / `ai_agents` / `ai_tasks`**；内部依赖只有 `tlstrust` 与纯标准库的 `ai_prompt_pack`（convert 提示词的同一份文字）。
  只经 stdout 事件行与父进程说话。入口 `python -m tavotto.engine.agent_runner --cwd <候选目录> --target <相对路径> --wire <名> --base-url <url> --model <名>`。
- **会话 id**：每个请求（所有协议）都带 `x-opencode-session: <本进程一次生成的随机 32 位十六进制>`——一个 runner 进程 = 一段对话；OpenCode Go 不带就 400 `MissingSessionID`，别家忽略。只是随机数，不含用户信息、不跨进程复用。看护 `test_every_request_carries_one_stable_session_id`。
- **协议**（`wires.py`）：`anthropic`（`{base}/v1/messages`，`x-api-key` 与 `Authorization: Bearer` 都给，`anthropic-version: 2023-06-01`，
  系统提示与最后一个工具定义带 `cache_control: ephemeral`）、`openai-chat`（`{base}/chat/completions`）、`openai-responses`
  （`{base}/responses`，`store: false`）、`demo`（剧本回放，不联网，端到端测试用）。anthropic 的思考由**调用方声明** `--thinking {adaptive,budget,none}`（默认 `none`，runner 不猜：第三方兼容网关各不相同）：`adaptive` 发 `thinking:{type:adaptive}` + 有 effort 才发 `output_config.effort`（新模型，不发已弃用的 `budget_tokens`）；`budget` 发旧式 `budget_tokens`（必须配 `--effort low|medium|high|max`，`max` 映射到 high 档；缺省 effort 起跑即 `internal/bad_args`、0 次请求，不静默不发 thinking）；`none` 都不发。thinking 块按原样回放，不做 assistant prefill，工具参数一律 `json.loads`。openai-chat 回复里的 `reasoning_content` 存进该轮 `native` 并在回放这一轮 assistant 消息时原样带回（DeepSeek 思考模式必需，报错原文见 wires.py；没有思考内容的轮次不加该键，不加空格占位——会话内始终同一模型）。openai-responses 只在给了 `--effort` 时传 `reasoning.effort`。`--wire openai-responses` 配 `--effort max` 起跑即 `internal/bad_args`、0 次请求（Responses 没有 max 档，不静默不发 reasoning）。
  系统提示 + 工具定义在请求最前且逐字稳定（吃提示缓存）；变化的东西（目标名、用户指令）只在第一条用户消息里。
  历史压缩是 thinking 原样回放的例外：`none` / `adaptive` 压缩改变签名前缀后，删除失效的 `thinking` / `redacted_thinking` 块，保留工具调用与结果；`none` 也可能收到服务端签名块。`budget` 不压缩、只追加，仍受总预算约束；不暗改调用方的模式或 effort。看护 `tests/test_agent_runner_media.py` 的真实 HTTP 签名前缀接收器。
- **出站**：只许 https，或明文 http 但主机属本机回环 / 私网（`10/8`、`172.16/12`、`192.168/16`、`100.64/10`、`fc00::/7`；链路本地 / 公网 / 保留段拒；云元数据地址与主机名先于放行段排除（`netpolicy.METADATA_IPS` / `METADATA_HOSTS`，出处 URL 写在注释里，含 GCP / Akamai 的 IPv6 端点 `fd20:ce::254` / `fd00:a9fe:a9fe::1`）；主机名要全部解析结果都在放行段）——判据只在 `engine/netpolicy.py`（`check_base_url` 与 `ai_catalog.url_refusal` 共用），连接时钉住判定那次解析出的 IP 直连、`Host` 头保留原主机名；URL 不带用户信息 / 查询 / 片段。https 走 `_opener()`（`build_opener(tlstrust.https_handler(tlstrust.client_context()))`
  + 不跟随重定向，代理沿用环境变量）；明文 http 走 `netpolicy.pinned_connection` 直连已校验的 IP、**不经代理**（出站门禁只认这一处变量主机的 `HTTPConnection`）。响应体有上限；
  请求有超时；`tests/test_outbound_https_trust.py` 的 `OUTBOUND` 登记了 `engine/agent_runner/wires.py: _opener`。
- **runner 层自救（ADR 0147 修订 2026-11-15，`agent_runner/fallback.py`）**：两个**闭集**，判据只看状态码与响应体里的闭集短语，体原文只在内存里匹配、不进事件 / 日志 / 诊断包 / 异常。
  ① **第一轮换协议**：`--fallback WIRE=BASE_URL`（可重复，按序试；`BASE_URL` 与 `--base-url` 同 scheme / 主机 / 端口，否则起跑即 `internal/bad_args`、0 次请求）。只在**从未收到过成功回复**时（没执行过工具、没有原生回放项）触发：404 / 405，或 400 / 404 / 503 且体里含 `fallback.WRONG_PROTOCOL_PHRASES` 之一（不区分大小写；JSON 体先解码，免得中文短语被 `\uXXXX` 转义漏掉）。401 / 403 / 429 / 其余 5xx 与任意其他 400 一律不换，不吞重试次数。
  ② **非必需字段降级**：400 / 422 明确点名我们发的 `include`（responses）、`max_output_tokens`（responses）或长度字段（chat 的 `max_tokens` ↔ `max_completion_tokens` 换名）为不被接受（`unsupported` / `unknown` / `unrecognized` / `not permitted` / `not allowed`；值非法不算；`store` / `include` 只认带引号的点名）→ 剥掉 / 换名重发，同一字段一次，之后每轮沿用；剥 `include` 时回放里的 `reasoning` 条目同时剥掉。**`store: false` 绝不自动剥**（提示词含用户未发表脚本）：responses 上 `store` 被点名拒绝按「协议不对」处理，有 `--fallback` 才换到 chat，没备选照常失败。
  **回报**只在 `done` 事件上、闭集字段（`loop.DONE_REPORT_FIELDS`）：`wire_used`（最后一次成功回复的协议名，没成功过 = `""`）、`wire_switched_from`（换过协议 = 最初协议名，否则 `""`）、`dropped_fields`（`fallback.DROPPABLE_FIELDS` 的子集：`include` / `max_output_tokens` / `max_tokens` / `max_completion_tokens`）、`token_field`（chat 最后实际用的长度字段，否则 `""`）。没有自救能力的模型对象（Demo、`fixsession._FinishAware` 包装）回空值。看护 `tests/test_agent_runner_fallback.py`。
- **密钥**：只读环境变量 `TAVOTTO_AGENT_API_KEY`（读后从本进程环境删除），绝不进 argv / stdout / stderr / 事件 / 日志 / repr。
  提示词只经 `--prompt-file` 或 stdin。服务端错误体不进任何输出（可能回显提示词），只留 `detail` 短代码。
  **模型的成功回复同样不可信**（服务端在请求头里拿到了密钥，可能回显）：`__main__` 的事件写出函数 `emit` 与 stderr 诊断函数 `diag` 是
  进程里**唯一**的输出出口，所有字符串（`text`、`tool` 摘要、`done.detail`、诊断）统一过 `redact.Redactor`，已知密钥（长度 ≥ 8 才参与）
  及其去空白 / JSON 转义变形换成 `[redacted]`。同一保证的另一出口：`edit_file` / `write_file` 的内容含密钥 → 工具错误 `secret_in_content`，拒写、文件零改动。
  提示词读不到或为空白 → 不调模型，`done{ok:false, reason:"internal", detail:"bad_prompt"}`、退出码 1。
- **工具与路径判据**（`tools.py`，ADR 0138 §四）：`read_file`（≤ 200 KB 的 UTF-8 文本）、`list_dir`（一层，符号链接只标注不跟随）、
  `edit_file`（`old` 必须在目标脚本里**恰好出现一次**，0 次 / 多次都是带说明的工具错误；本会话必须先 `read_file` 过目标）、
  `write_file`（整份覆盖，兜底）、`check`（调用方注入的回调，没注入 = `not_available` 工具错误；**最多 3 次**，第 4 次 `check_budget`，改图与转换同一处 `tools.MAX_CHECKS`）。**没有 shell、网络、MCP 工具。**
  路径判据只有一处 `FigureEditSession._resolve`：`realpath` 后须在候选目录内（符号链接先解开再判，链出界即越界）；写只许目标脚本，
  目标本身是符号链接也拒写。越界 / 写非目标 / 超大 / 非文本一律返回**工具错误结果**，不抛、不执行、文件零改动。
  大型只读资源可用 `read_file.byte_offset/byte_limit` 分段查看（单次 ≤ 64 KiB，默认 16 KiB）；返回完整 UTF-8 字符边界的 `next_byte_offset` / `eof`。打开前后核对文件身份与路径；分段读取不授予目标写权限，完整目标读取及写入的 200 KiB 限制不变。看护 `tests/test_agent_read_windows.py`。
  换行：读出时统一成 `\n`，写回恢复文件原有的 `\r\n`（混合换行的文件会被统一成首见的那种）。
  参数拒绝仍由各工具 handler 判定；`bad_arguments` 且未写入时，循环从该工具公开 schema 补充缺失必填键、可用键名及类型，提示原样重发一条修正调用。
  文本替换取值与 schema 共用 `_EDIT_TEXT_ARGUMENTS`：`old` / `old_string`、`new` / `new_string` 是明确声明的两组名称；同组重复提供时值必须相同。
  schema 使用平铺属性（Anthropic 拒绝顶层 anyOf / oneOf / allOf），名称组必填与重复值一致性由共同 handler 验证，不复制另一套参数判据。
  不猜测未知名称，不回显模型给出的键名或参数内容；冲突值或类型错误在写入前拒绝。figure_edit 与转换共用这条契约，原有路径与内容验证不变。
  `data_figure_chat` 工具集（ADR 0236 §三，`agent_runner/data_figure_tools.py`，自己登记进 `TOOLSETS`；**不叫 `data_to_figure`**，那是 v1 的任务名）
  **没有写文件、执行、网络、新建工具**：`inspect_data` / `propose_figures` / `ask_user`，能力全由父进程经 `RunEnvelope.hooks`（`DataFigureHooks`，父进程一侧是
  `ai_data_service.agent_hooks`，会话在 `ai_data_chat.py`）注入，没有 hooks = `no_hooks`。`propose_figures` 没有 `answers` 参数，只多三个列角色参数 `x` / `y` / `group`（逐字列名，父进程按列角色规则核、不合格当没给、照它出不了画法就退回只按 `hint` 出；ADR 0236 修订 2026-12-13）；有画法 = 这一轮结束、交给数据页
  （新建只在数据页）。模型看不到单元格的值与缩略图。看护 `tests/test_agent_data_figure.py`、`tests/test_ai_data_chat.py`。
- **事件**（stdout 每行一条 JSON，ASCII 转义）：`thinking`（只有字符数）、`tool`（工具名、成败、一句话摘要，**不带文件内容 / 提示词 / 密钥**）、
  `text`（模型对用户说的话）、`usage`（每轮用量；另带 `ms` 这一轮的时长与 `reported` 用量是否服务端报的，失败轮带 `ok:false`——父进程的执行追踪据此记模型请求，ADR 0151）、`done`（最后一条，恰好一条）。stderr 只写诊断级错误码。
  `tool` 事件的工具名只出自 `agent_runner/tools.TOOL_NAMES`（闭集，新加工具同步它）。
- **结束条件与结局**：`done{ok, reason, detail}`，`reason` ∈ `completed | max_turns | budget | tool_error_loop | auth | quota | refused | network | cancelled`，
  外加兜底 `internal`（本模块自己的缺陷，`detail` 只有异常类型名）。失败**不抛**。429、5xx、408 与传输失败指数退避重试（有上限），401 / 403 → `auth`，
  402 或额度类 429 → `quota`，429 重试用尽 → `quota`，其余 4xx（含 409）不重试 → `network`。服务端过滤 / 拒答 → `refused`（chat `finish_reason=content_filter`、
  anthropic `stop_reason=refusal`、responses `status:incomplete` 且原因不是 `max_output_tokens`，`detail` 如 `incomplete_content_filter`）；
  responses 顶层 `status` 为 `failed`（`detail=failed_<error.code>`）或 `cancelled / queued / in_progress`（`status_<名>`）→ `network`，不再当作空的 end 轮。
  重试等待 = min(退避, Retry-After, 30 s, 距总时限的剩余)，剩余 ≤ 0 不再发请求 → `budget`（`detail=time`）；单次请求超时也不超过剩余时间。**等响应时也看总时限**：服务端以小于 socket 超时的间隔慢慢吐字节时每次 read 都成功，所以等待循环（与取消同一处、每 50 ms）同时判 deadline，到点即 `budget/time`，在途请求丢弃、回复不接受。
  **`stop == end` 且无工具调用，或转换任务的显式最终校验实际通过，才算 `completed`**；最终校验见下，不从模型文字推断成功。其它停止值（未知 `stop_reason` / `finish_reason`，或 `tool_calls` / `tool_use` 结束却没有可用调用）→ `network`，`detail=bad_stop_<值>`（值只留小写字母数字下划线、≤ 24 字符）；`max_tokens` 的有界续写规则见本节末，耗尽后为 `budget/output_truncated`。同一工具、同一参数、同一错误码连续 3 次 → 会话内第一次不停：往失败那条工具结果末尾追加一句纠正提示（只含工具名与错误码，不新增消息，三种 wire 通用）并清零计数、`done.loop_nudges=1`，修复会话另在审计记一行 `loop_nudge`（`_session`，只有码）；第二次再满足才 `tool_error_loop`。轮数 / token / 时间预算照常约束。
  SIGTERM / SIGINT / Ctrl-Break → `cancelled`。
- **预算与账本**：轮数、token（input+output）、秒数三道上限。每轮 input / output / 耗时入账，结束时核「合计 == 各轮之和」，不等记
  `done.ledger_mismatch=true`（不抛）。每轮记账后立刻复查 token：**终止答复**（`end` 且无工具调用）累计 `>` 上限才拒，恰好用满上限仍 `completed`；带工具调用 / 要开下一轮的答复累计 `>=` 上限即 `budget/tokens`，工具不执行、不开新轮。估计上下文超阈值时把早先的 `read_file` 结果换成「已读过 X（第 a–b 行，sha 前缀）」。
- **`convert_to_editable` 工具集**（`tools.py` 的 `ConvertToEditableToolset` / `ConvertSession`，ADR 0147 §四；入口 `--task convert_to_editable --target <原脚本> --output <原名>_matplotlib.py`，
  默认任务仍是 `figure_edit`）。权限边界即 ADR 0143 §二：**原脚本永远不可写，Agent 只写候选目录顶层的那一个新文件**。
  - 工具含 `read_image`、`read_file` / `list_dir`（候选内只读，与 figure_edit **同一个** `_resolve`，没有第二份路径判据）、`create_file(content)`、`append_file(content, expected_sha256)`、`edit_file(old, new)`、`check` / `finish(summary)`；
    没有 `write_file`、没有 shell / 网络 / MCP。`create_file` 的可选 `path` 与 `edit_file` 的可选 `path` 只能是 `--output`：指向原脚本 → `source_readonly`，
    其它路径 → `not_output`，越界 → `path_outside`；一律工具错误、磁盘字节不变。第一次 `create_file` 用 `O_CREAT|O_EXCL` 新建（此刻已存在含悬空链接 → `output_exists`，不覆盖），
    之后允许整份覆盖这个新文件（模型自我修正）；`edit_file` 必须在本次运行里已 `create_file`（否则 `not_created`），`old` 恰好出现一次。含密钥的内容 → `secret_in_content`（新建 / 覆盖 / edit 三处）。
    create / append / edit 的回执均含当前文本 SHA-256；编辑后继续追加使用最新回执，不用旧 create 摘要。追加前仍核内容，过期摘要拒绝。
  - `--output` 起跑即校验：必须恰为 `<原名>_matplotlib.py`（原名 = `--target` 的 stem）、只有文件名（无目录、无反斜杠）、尚不存在（`lexists`）；不合格 → `done{ok:false, reason:"internal", detail:"bad_output"}`，**0 次模型请求**、磁盘不动。外层修正续跑只接受父进程传入的上次候选字节 SHA-256，拒绝链接、非普通文件、字节变化及超读限文件；`checks_used` 继承已用次数，子进程重启不重置校验预算。
  - `check`：同 figure_edit 的注入回调，语义是 ADR 0143 的 `run_validation`（用户同一路由下跑新脚本，必须捕获到 Matplotlib 图），回调可返回 `(ok, 报告)` 或 `CheckResult`（报告 + 有界图像）；转换入口经 IPC 调用应用同一校验，实时渲染 PNG 后才退役 worker。未注入回调则 `not_available`。
    新文件还没写出就 `check` → `not_created`（不调回调、不计数）。**回调最多被调 3 次**（ADR 0143「校验运行 ≤ 3」），第 4 次 `check_budget`。
    可选 `final: boolean`（默认 false）与 `summary: string`：模型明确声明整份候选已可交付，且同次回调返回布尔 true，工具才标记本轮完成；报告文字不能代替布尔结果。
    最终校验通过后不再请求模型收尾，同批后续工具也不执行；summary 沿正常脱敏出口发给用户。普通检查仍非终态，最终检查失败可继续修正，参数错误不消耗检查次数。
    始终受配置的轮数 / token / 取消 / deadline 边界约束；父进程仍独立执行 Task Core 校验、完整性与待采用检查，不从失败任务抢救候选，也不自动采用。
    `finish(summary)` 是同一个 `check(final=true)` 的明确收尾入口，共用回调、次数和终态条件；它自己不执行文件写入或采用。
  - 预算默认值由工具集给（`default_limits`；命令行不给 `--max-turns` 等就用它）：convert 为 32 轮 / 900 s / 800k token / 单轮输出 32768（含模型思考）；figure_edit 不变。
    原 20 轮 / 400k 在同输入真模型对照中截断了可成功交付的流程：Pillow 需要 22 轮 / 420k，MATLAB 需要 677k。只增加转换的轮数/token 余量，保留 15 分钟截止、取消、文件/路径及 3 次校验边界。
    转换的 `budget_hint` 使循环在任一资源使用达到 50% / 75% 时各插入一次剩余轮数、累计 token、秒数和收尾指导，随下一次正常模型请求发送；无额外请求，不重置账本或预算。普通检查通过仍非终态。
  - 系统提示是英文（要求用用户指令的语言回复）；共同验收顺序及要求（数据计算 / 完整可编辑出图 / 视觉另验）**引用 `ai_prompt_pack.convert_requirements()` 的同一份文字**（CLI 路径的 `convert_prompt` 也用它，不各抄一份），
    执行器特有的部分（只写一个新文件、不运行脚本、check ≤ 3 次）写在 `tools.py`。`ai_prompt_pack` 是纯标准库，所以 `agent_runner` 对它的 import 不破坏依赖方向（`test_import_architecture` 兜底）。
  - 看护 `tests/test_agent_runner_convert.py`（Demo 协议端到端 + 单元）。

### SIWC 专用协议 `siwc-responses`（`agent_runner/siwc_wire.py`，ADR 0201 / 0209，默认开）

- **不是第四条普通协议**：不在 `wires.WIRES` / `ai_providers.PROTOCOLS` 里（保存时探测、`--fallback`、AI 修复 `build_model`、用户记录都写不出它），只有 `runner_cli` 的 `--wire` 多认这个名字；
  起跑硬约束（`siwc_wire.runner_args_ok`）：开关没被 `TAVOTTO_EXPERIMENTAL_SIWC=0` 关掉、`--auth bearer`、`--base-url` 恰为 `https://api.openai.com/v1`、无 `--fallback` / `--thinking`、`--effort` 只许 `SIWC_EFFORTS`，否则 `bad_args` 零请求。
- **请求体白名单**（`_ALLOWED_FIELDS`）：`model / instructions / input / tools / store:false / stream:true`；官方禁用清单 `FORBIDDEN_FIELDS`（含循环总会传入的 `max_output_tokens`）、`reasoning` / `include`、回放里的 `reasoning` 条目、`role:"system"` 条目一律不出现；函数工具包进 namespace `tavotto`。
- **SSE**：`Request.reader = compact_sse` → `wires.post_json(reader=…)` 对 2xx 边读边丢 `*.delta` 帧、终态后停读（总读入 64 MiB、留下 8 MiB 上限）；`HttpModel` 对带 `decode` 的协议用它折叠成最终响应再交 `OpenAIResponsesWire.parse`。只有 `response.completed` 是成功；无终态 = 可重试 `network/stream_incomplete`。三条原协议的 `post` 调用形状逐字不变（不传 `reader`）。
- **错误码闭集**（`failure_for_code`，预流与流中 `response.failed` / `error` 同一张表）：用量超限 → `quota/plan_usage_limit` 不重试；`…usage_unavailable` / `…user_unavailable` → 可重试 `network`；`…user_not_eligible` → `refused/plan_not_eligible`（**不是 auth**）；403 无码 → `refused/plan_forbidden`；
  `…unsupported_capability` / `…route_not_supported` / `chatpass_v2_*` → `internal`；`…invalid_user` → `auth`。带 `classify` 的协议**不走换协议与字段降级**（官方：不得静默切换计费方式）。
- 看护 `tests/test_agent_runner_siwc.py`（全 Mock）。2026-11-24 真服务核对过单轮 / 工具调用 / 多轮与 completed 带 output；仍未验证的项见模块说明，不得写成已验证。

### SIWC 令牌提供方（`engine/siwc_auth.py`，ADR 0201 §三，本阶段不实现登录）

- **接口** `TokenProvider`：`access_token(min_valid_s=MIN_VALID_S)` / `mark_rejected(reason)` / `status()`；`mark_rejected`（一次 401 / `plan_invalid_user`）只让下次先刷新、**不清凭据**——只有终态刷新错误才清（官方：确认撤销或终态刷新错误后才要求重新登录）；`status().public()` 是唯一能离开模块的形状（无令牌）。本阶段 `provider()` 恒 `DisabledProvider`（开关开着也一样）。
- **刷新状态机** `RefreshingProvider`：`MIN_VALID_S` = 最长任务 900 s + 300 s（**不复用** `ai_oauth` 的 10 分钟）；进程内串行刷新；`TokenSet` 四样整体替换、刷新没回 scope = 授权不变；
  终态刷新错误（`TERMINAL_REFRESH_ERRORS`）才清凭据，`invalid_client` 不清，暂时失败保留凭据（`TokenUnavailable`）；缺 `chatgpt.tokens.use.direct` → `PlanUsageDisabled`（已登录、不许用订阅额度、不换计费方式）；`earliest_refresh_at` 之前不刷新（含义官方未定义，未经真服务确认）。
- **不碰 Codex CLI 的令牌**、不 import 网络模块 / `ai_agents` / `ai_oauth` / `ai_providers`（看护 `tests/test_siwc_auth.py` 按 AST 钉）。

### SIWC 登录、凭据与连接（`engine/siwc_login.py` / `siwc_store.py`，ADR 0209，默认开、`TAVOTTO_EXPERIMENTAL_SIWC=0` 关）

- **登录**：授权码 + PKCE，前端用系统浏览器开 `authorize_url`；回调由**一次性**本机 `http.server`（只绑 127.0.0.1、只认 `GET /auth/callback` + 本次 `state`、收到一次 / 10 分钟 / 取消即关）接收——**不是 Flask 路由**，不提供任何 Tavotto 能力；
  端口先 1455、被占用换系统分配的。首次注册 `dynamic_agent_client` → 回调须带回 `oaiapp_…`（`dynamic_agent_client` 永不落盘为已签发 id）；再次登录用存下的 client_id + `id_token_hint`，回调 client_id / `sub` 对不上 → 拒绝、不替换。
  ID 令牌 RS256 验签（pycryptodomex，延后 import；import 不了 = 登录失败，不降级成不验）+ `iss` / `aud` / `exp`（5 分钟偏差）/ `nonce`。端点：`POST /api/ai/siwc/login`、`GET /api/ai/siwc/flows/<id>`、`POST /api/ai/siwc/flows/<id>/cancel`、`POST /api/ai/siwc/models/refresh`；
  `POST /api/ai/connections/siwc:chatgpt/login` 同 `/api/ai/siwc/login`，`DELETE /api/ai/connections/siwc:chatgpt` = 退出（撤销刷新令牌，回 `revoked`）。出站 HTTPS 只经 `siwc_login._opener`。
- **凭据**：`data_dir()/siwc/`（0700）：`host.json`（`ext_agent_host_id`，永不变）、`state.json`（当前账号）、`accounts/<client_id>.json`（0600 原子写；同一 client_id 换 `sub` 拒绝）。**不进 `ai.providers[]`**。
  刷新整段在 `refresh.lock` 跨进程锁里（`fcntl` / `msvcrt`；等不到 = `TokenUnavailable`，凭据不动）。退出 / 终态失效只清令牌，保留 client_id、身份、`id_token`（下次 `id_token_hint`）。
- **连接**：`siwc:chatgpt`（`ai_providers.SIWC_CONNECTION_ID`）只在开关开且有当前账号时出现；只走 `builtin`，`TAVOTTO_AI_BUILTIN=0` → `ai_agent_not_usable`；`efforts` 恒空；型号读登录时缓存的 `/v1/models`（连接视图不联网）。
  `ai_providers.resolve(builtin, "siwc:chatgpt")` 给**虚拟记录**（无令牌字段）；`builtin_conn` / `spawn_overrides` 对它走专用分支 `siwc_overrides`（`--wire siwc-responses --base-url https://api.openai.com/v1 --auth bearer --model …`，无 effort / fallback；令牌与开关只进环境变量），
  看护用例把父进程 argv 喂给 `siwc_wire.runner_args_ok`。`ai_bridge.run` 在锁外 `_siwc_preflight`（`ai_endpoint_needs_login` / `ai_siwc_plan_disabled` / `ai_siwc_token_unavailable`，去重之后才抛）；runner 报 `auth` → `mark_rejected("http_401")`（不清凭据）。
  开关开时 OpenAI 一家只有 `openai:siwc`（kind `siwc`）+ API Key，`openai:login`（Codex）与 `sub:codex` 连接行一律不列（老用户也直接切换，用户 2026-11-25；`resolve_connection("sub:codex")` 仍认）。探测 / `add_connection` / `check_connection` 碰不到它。
- **与 API 体验相同**（用户 2026-11-25「SIWC 与 API 的体验完全相同」，ADR 0209 §七）：`first_key_connection` 在所有 Key / 账号登录记录**之后**给 SIWC（`refresh=False` 不取令牌、`api_key` 为空；`refresh=True` 现取），
  所以 AI 修复、结构化调用、数据出图、改图方案都能用它。令牌在 `fixsession.build_model`（拿不到 → `RunnerFailure("auth","needs_login")`）/ `ai_structured.call_structured`（→ `no_connection/needs_login`）现取；
  `_wire_for` 认 `siwc-responses`；包 `post` 的中间层必须把 `reader` 往下传（SSE 读取器，漏了 = `transport/internal`）。小型号策略只给 `auth: key`，不碰它；`ai_pricing.vendor_of` 对它恒 None（订阅额度不按 API 价目估钱）。
  **思考强度**同 Key 连接：每个型号的档位 = `/v1/models` 的 `supported_reasoning_levels` ∩ `siwc_wire.SIWC_EFFORTS`（登录时缓存进账号记录，`minimal` 真服务拒），默认档 = `default_reasoning_level`；改图经 `siwc_overrides` 发 `--effort`、结构化调用经 `_effort_kwargs`，型号没声明的档一律不发；wire 发 `reasoning.effort` + `include: [reasoning.encrypted_content]`，回放只留带 `encrypted_content` 的 reasoning 条目。`earliest_refresh_at` 只记不拦（真服务提前刷新照样 200）。
  看护 `tests/test_siwc_login.py`、`tests/test_siwc_connection.py`、`tests/test_siwc_parity.py`（本机假服务器，绝不连真实服务器）。
