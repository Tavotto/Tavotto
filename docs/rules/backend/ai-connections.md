# AI 连接（ai_connections）

> 本细则由 `ai-agent-bridge.md` 拆出（该文件原出自 `src/tavotto/AGENTS.md`「编码 Agent 桥」）（2026-12-07，原文件 278 KB 超过单次读取上限，按主题拆成多份各自一次读完；正文逐字未改）。
> 出处、完整看护用例清单与「必守要点」压缩前原文见 `ai-agent-bridge.md` 头部。
> 看护用例：`tests/test_ai_connections.py`

<!-- agents-route
sheet: src/tavotto/AGENTS.md
order: 243
改到: `ai_connections.py`、`ai_catalog.py`、`ai_catalog.json`
主题: AI 连接 / 模型目录 → `ai-connections.md`
必守要点: 改 AI 连接与模型目录前先读本细则；全文在细则里
-->

### 连接（`engine/ai_connections.py`，ADR 0147 第二阶段）

界面不讲「执行器 / CLI / agent」，只讲「连接 AI」。`ai_connections` 在 `ai.providers[]` 与两家 CLI 的官方登录态之上给一份**视图**，**不迁移存储**
（`ai.active_provider` 只作旧字段兼容，连接的解析不看它）。依赖方向 `ai_agents ← ai_providers ← ai_connections ← ai_bridge`。

- **`capabilities` 新字段**（旧字段一个不动，`agents[]` 仍只有 codex / claude）：`vendors[]`（厂商目录）、`connections[]`（已连接 / 需重新登录）、`locale_region`。
  - `vendors` **按厂商合并接入方式**，每家一条，怎么接入放进 `methods[]`（订阅 / 账号登录在前，API Key 在后）：`{id, kind: key|login|oauth|siwc, label_key, catalog_id?, agent?, connection_id?, key_url?, key_hint_key?, needs_base_url?, available}`（`siwc` 只在 SIWC 开关开时出现，见下文「SIWC 登录、凭据与连接」）。
    login 方式 id `<厂商>:login`（`agent` = 对应 CLI，`connection_id` = `sub:codex` / `sub:claude`，`available` = CLI 已装）；oauth 方式 `<provider>:oauth`（`ai_oauth` 的 client_id 配了才出现，`connection_id` = `minimax-oauth`）；
    key 方式 `<catalog_id>:key`（`catalog_id` 就是 `POST /connections` 的 `vendor`）。旧字段保留：`connect` = `methods[0].kind`，`key_url` / `key_hint_key` / `needs_base_url` 取自第一个 Key 方式，`available` = 任一方式可用。
    合并来自目录：同 `brand` 的 Claude 行与 Codex 行成一个 Key 方式；行上的 `vendor` 把几个方式并进一家（OpenAI = `openai:login` + `openai-api:key`（`https://api.openai.com/v1`，Responses）；
    Claude（厂商 id `anthropic`）= `anthropic:login` + `anthropic-api:key`（`https://api.anthropic.com`）；Kimi（`moonshot`）= `moonshot:key` + `kimi-code:key`；百炼（`dashscope`）= `dashscope:key` + `dashscope-coding:key`；
    MiniMax（国内，`minimax`）= `minimax:oauth` + `minimax:key`）。**不跨 region 合并**（`minimax-global`、`zai` 各自一家）。官方 API Key 行带 `"preset": false`（不进旧版预设列表）。
    厂商显示名：行上的 `vendor_label`（OpenAI / Claude / Kimi / Alibaba Bailian），`vendor_label_key` 是它的 i18n 键（没有则 null，前端直接用 `label`）；方式的 `label_key`：`method.subscription` / `method.account` / `method.apiKey` / 行上的 `method_key`（`method.kimiCode` / `method.codingPlan`）。
    旧厂商 id → 现在：`chatgpt` → `openai`，`claude` → `anthropic`，`kimi-code` → `moonshot`（方式 `kimi-code:key`），`dashscope-coding` → `dashscope`，`minimax-oauth` → `minimax`（方式 `minimax:oauth`，连接 id 仍是 `minimax-oauth`）。
    排序：中文系统国内厂商在前，其后是有订阅登录的海外厂商（OpenAI / Claude），再是其余海外，最后 custom；非中文反之。
  - `connections`：订阅类 `sub:codex` / `sub:claude`（CLI 装了且启用才列；`needs_auth` 只看就绪检查的 `needs_auth`）+ 每条 provider 记录一条（Key 类 id = provider id；`auth: "oauth"` 类同）。
    明文 http 的局域网网关（`netpolicy` 放行、非回环）带可选 `insecure_lan: true`。
    每条带 `vendor`（合并后的厂商 id）与 `method`（接入方式 id）；logo 取它自己那一行的图标。多条可同时 `ready`，同厂商多条时 `label` 带用户起的名字 / 密钥尾四位；OpenAI / Claude 的官方 Key 连接名带「 API」后缀以便和订阅那条分开。没有地址的旧记录（官方 Key）不进视图。`state`：缺 Key → `needs_auth`；
    不兼容旧记录 / 保存时被服务商拒绝（`last_error: unauthorized` 落盘）/ 路由走不通 / 内置路由缺型号 → `error` 且带原因码 `error`。
  - **路由 `route_for`**（`route` 只给诊断与测试，界面不显示）：订阅 → `cli:<agent>`；Key 类：该家族 CLI 可用且显式 `ai.builtin_default=false` → `cli:<家族>` + 注入；缺省 true（2026-10-26 用户授权，ADR 0147 §五），不覆盖已存 false；
    否则 → `builtin`（内置循环必须能用该记录：`ai_providers.builtin_conn`，不行则在派发前退回可用的 CLI；不在任务中途自动重放）。账号登录类也受默认偏好与强制开关控制，其 CLI 可用性只看安装且启用（不看 CLI 自己的官方登录，凭据由我们注入）；anthropic wire 只发 Bearer（`--auth bearer`），令牌在 spawn 前 `ensure_fresh`、只进环境变量。
    `TAVOTTO_AI_BUILTIN=1` 强制内置、`=0` 强制不用（没 CLI 即走不通）。
- **协议探测与 openai-chat 连接（TVD-HN4B，ADR 0147 修订 2026-11-15；`engine/ai_probe.py`）**：自填中转站「能列型号、跑不了任务」——型号清单只证明地址通。保存 Key 连接后对 (地址, Key, 型号) 真发对话请求探测：
  - **记录字段**：`protocol`（闭集 `anthropic | openai-responses | openai-chat`，缺省 = 家族默认；**不是 `wire_api`**，旧 codex + `wire_api="chat"` 记录照旧 `codex_chat_removed`、不自动改）、`protocol_ok`（`{base_url, model, protocol, token_field?}` 指纹，`_clean` 只在地址与默认型号都没变时保留）、
    `last_error = endpoint_unusable` + `probe_reason`（探测全不通；Key 被拒仍写 `unauthorized`）。换 Key / 改名不丢 `protocol`；`_clean` 丢掉与家族对不上的协议（claude ↔ anthropic，codex ↔ openai-*）。chat 记录的 `agent` = `codex`（openai 家族），**只走内置**。
  - **判据只在 `ai_providers.builtin_only`**：`route_for` 对它的三个 CLI 出口（`TAVOTTO_AI_BUILTIN=0`、`builtin_default=false`、内置走不通退回 CLI）都不给 `cli:codex`——强制关内置 → `(None, "builtin_only")`；偏好 CLI 对它不适用（它没有别的路，仍走内置）；内置走不通 → 具体原因（`no_model` / `base_url_scheme` / `builtin_only`）；
    连接视图的 `route` 永不显示 `cli:codex`；`spawn_overrides("codex", chat 记录)` 返回空；`resolve("codex")` 不返回「当前选中」的 chat 记录；`ai_bridge.run("codex", endpoint_id=<chat>)` 在 spawn 之前 `ai_agent_not_usable`；`resolve_connection` 走不通时 params 带 `reason: "builtin_only"`。`builtin_conn` 给 `wire: "openai-chat"`，
    需要 `max_completion_tokens` 的（探测发现 / 官方 OpenAI o 系列）带 `token_field`，经 `--max-tokens-field` 传 runner，`fixsession.build_model` 同样建出 `OpenAIChatWire`。
  - **探测判据**：每种协议一条带一个工具定义、`max_tokens ≤ 16` 的最小请求，**复用 `agent_runner.wires` 的 `build` / `parse` / `post_json`**（不新增出站点、不新增 opener）；通过 = 解析出合法 `Turn`，**不是只看 2xx**（200 网页 / 200 错误对象判失败）。
    每协议结论是闭集 `ok | unauthorized | quota | no_model | wrong_protocol | network | web_page | bad_reply`；**响应体原文只在 `classify` 里被读，不进返回值 / 日志 / 诊断包**。地址按协议换算：OpenAI 系先试原样再试补 `/v1`，Anthropic 系先试原样再试去掉 `/v1`；换协议时记录的 `base_url` 跟着换。
    顺序与「第一个通过就停」：Claude 型号 → anthropic；api.openai.com 的 gpt / o 系列 → responses；其余 → chat（与 magpie `usable()` 一致）；用户明确给的协议先试，通过就尊重。预算：每条 ≤ 15 s、总 ≤ 30 s；同主机传输层失败就不再试别的。全是网络失败 = 没结论：记录不改、不记错误。
    目录里的已知厂商只核自己那一种协议（不换协议、不换地址），失败码同上。
  - **备选协议与自救回报（叠在 runner 的 `--fallback` 之上）**：自填地址（不在厂商目录里；目录厂商与账号登录不给）的 `builtin_conn` 带 `fallbacks`（`ai_providers.fallback_routes`：其余两种协议、按协议换算地址——OpenAI 系带 `/v1`、Anthropic 系去 `/v1`、同 scheme / 主机 / 端口，顺序同探测），
    改图经 `_builtin_overrides` 传 `--fallback WIRE=BASE_URL`（可重复），AI 修复经 `fixsession.build_model` 给 `HttpModel(fallbacks=…)`。运行**结束后**（不在执行中途）读 `done` 事件的 `wire_used` / `wire_switched_from` / `dropped_fields` / `token_field`：
    改图由 `BuiltinAgent.classify_event` 记进会话状态、`ai_bridge` 在进程退出后调 `ai_providers.apply_runtime_report`；AI 修复由 `FixSessions._persist_runtime_report`（`_FinishAware.report()` 把内层模型的回报交出）。
    `wire_used` ≠ 记录的协议 → 改 `protocol` / `agent` / `base_url` / `protocol_ok`；`token_field` 写进 `protocol_ok`（下次起跑带 `--max-tokens-field`）；`dropped_fields` 只记进 `protocol_ok`（runner 暂无「起跑即不发」参数）；有成功回复就清 `last_error` / `probe_reason`。目录厂商报来的换协议不信。
  - **出站**：探测请求发往用户连接的那个服务商地址（与正式任务同一个、同一套 `wires.post_json`），带用户 Key；隐私说明里写明「保存连接时会发一条很短的测试请求」。
  - **接口**：`POST /api/ai/connections` 的 `wire` 可选（缺省 / `"auto"` = 探测；`anthropic | openai-responses | openai-chat` 也探测，没通过就换探测到能通的），返回 `{ok, connection, probe}`；
    `POST /api/ai/connections/<id>/check` 重新探测，返回同形状（订阅 / 账号登录 / 不存在 → 404 `connection_not_found`）。`probe` = `{checked, protocol, requested, switched, reason, reasons}`；连接视图多 `protocol` / `protocol_checked` / `error_reason`。
    `first_key_connection`（AI 修复挑连接）跳过 `endpoint_unusable`（`quota` / `network` 是暂时性，不挡）。测试进程默认把 `ai_probe.detect` 桩成「没结论」（`tests/conftest.py`），测它的用例自己换回真 `detect` 并桩 `wires.post_json`。
- **管理接口**（照常过会话守卫与 Host/Origin 校验）：`POST /api/ai/connections`（`{vendor | method, api_key, base_url?, model?, label?, wire?, id?}` → `{ok, connection}`；Key 形状 = 可打印 ASCII 无空白 ≤ 4096；
  `base_url` 须 https 或回环 http；保存前 `live_models` 试取一次，**失败也保存**，返回的连接 `state:"error"` + `error` 原因码，只有 `unauthorized` 才落盘；`custom` 必须给 `base_url`、`wire` 可选
  （缺省 / `auto` = 探测，或 `anthropic` | `openai-responses` | `openai-chat`；见「协议探测」）；带已存在的 `id` = 换 Key / 型号并清掉错误）、`DELETE /api/ai/connections/<id>`（订阅类 `connection_not_deletable`：没有记录可删；界面的「断开」= `PATCH /api/ai/agents/<agent>` `{enabled:false}`，只是 Tavotto 不再用它，**绝不替用户执行 CLI 的 `logout`**——终端里的登录是同一份；「更换账号」= 重新发起 `login_spec()` 的官方登录命令，先确认并写明命令行里的账号会一起换，`connectAi/useSubscriptionManage.tsx`）、
  `POST /api/ai/connections/<id>/login`（订阅类走 `start_login`；`<provider>-oauth` 走设备码流程，返回 `flow_id`，进度仍用 `/api/ai/oauth/flows/<id>`）。错 body 一律 400 `endpoint_invalid{reason}` 且什么都不保存、不碰网络；
  密钥不在任何响应 / 日志里。旧 `endpoints*` 接口保留。
- **改图请求**接受 `connection`（+ `model`）：`ai_bridge.resolve_connection(id) -> (agent_id, endpoint|None)`（= `ai_connections.resolve_connection` + 本机 CLI 探测结论，不 import 成环）直接解析到那条 provider 与路由（订阅 → `(codex|claude, None)`，请求里 `endpoint_id=""` = 明确用官方登录态）；
  放在去重**之后**。没带 `connection` 时旧的 `agent` / `endpoint` 字段照旧。
- **内置执行器进改图执行路径**：`ai_agents.BuiltinAgent`（id `builtin`，`internal=True`）在 `INTERNAL_AGENTS`——`get_agent` 找得到，**不在** `AGENT_REGISTRY` / `agents()` / `agent_ids()` / capabilities 的 `agents[]`
  （旧前端会把它当执行器显示）。命令 = `ai_agents.tavotto_launcher()`（与 `fixsession.mcp_launcher` 同一出处：冻结产物同目录 `tavotto-cli`，否则 `-m tavotto`）+ `agent-run`（`engine/cli.py` 的子命令，等价 `python -m tavotto.engine.agent_runner`）
  `--cwd <候选目录> --target <脚本> --wire --base-url --model`。**密钥只经环境变量** `TAVOTTO_AGENT_API_KEY`，提示词经 stdin（`_popen(stdin_text=…)`），argv / 日志 / 事件 / 历史库里都没有。
  `ai_providers.builtin_conn(rec)` 是「内置循环能不能用这条记录」的**唯一判据**（有 Key、有型号、`check_base_url` 合规、非账号登录、非不兼容旧记录、家族认得），改图的 `spawn_overrides("builtin")`、
  `fixsession.connection()`、路由三处共用。`require_usable("builtin")` = 有这样的 Key 连接且没被 `TAVOTTO_AI_BUILTIN=0` 关掉；`run("builtin")` 必须显式带 `endpoint_id`（没有「当前选中」）。
  会话生命周期（候选工作区 / TAF 校验与修正 / 事件流 / 取消 / 历史库 `provider="builtin"`）与 CLI 完全同一套；`classify_event` 把 runner 的 `tool/text/thinking/done` 事件翻成 `action/message/thinking`。
  **转换任务**（`convert`）同样走内置：`--task convert_to_editable --check-ipc`，`check` 经 stdout `check_request` / stdin 回复回调 `ai_convert.agent_check`（stdin 第一行是 `{"prompt":…}`，目录里有按需取的组时另带 `more_tools`，通道见 `agent-tool-catalog.md`「按需取工具」）；
  **改图任务**有 TAF 候选时同样带 `--check-ipc`（`ai_agents.RunContext.check_ipc`，桥里的 `builtin_ipc`），回调 `ai_figure_edit.agent_check` = 提交前 L1（`FigureEditAdapter._precommit`）→ 候选在用户同一路由下真渲染（`ai_convert.run_validation`，写入根绊线只开候选目录；`write_outside_roots` 记“没量到”不判坏）→ 数据指纹（`figureverify.data_unchanged`，基线 = `task_hooks["check_before"]` 读已 build 会话落盘的 manifest，纯读）；hooks `runner` / `check_before` 由 `app._ai_task_hooks` 给，缺哪个就少量哪项并在报告里说明。无候选（TAF 关）不装 check。两家 CLI 没有这个入口。看护 `tests/test_ai_connections.py::test_builtin_edit_check_*`。
  **已知缺依赖的候选**：check 把 `missing_dependency` 与当时的候选字节 SHA-256 绑定；提交前只有字节仍相同才按同一个失败停住，不能以 partial 写回。依赖决定复用 `convertdeps` 与同一张授权卡；用户回显影响摘要后，在新的 AI 任务中保留跨进程脚本占用、重跑同一候选并核 worker 实际执行字节的摘要，通过才经原有提交 / 验证 / 回滚链写回。候选、原脚本或项目在期间改变就拒绝；重复点击同一张卡只接回同一个续跑。其他 partial 路径不变。看护 `tests/test_ai_figure_edit.py::test_dependency_*` 与 `tests/test_ai_connections.py::test_builtin_missing_dependency_holds_candidate_until_install_and_recheck`。
  `/api/ai/convert` 与 `/api/ai/run` 一样接受 `connection`。**思考强度**：`ai_catalog.efforts_for(agent, base_url, model)` 声明「来源 + 型号」确认支持（行级 `efforts` / 顶层 `effort_origins[].models` 型号前缀），内置路由才给 `efforts`（默认型号的档位；每个型号的在 `model_details[].efforts`），传 runner 前按实际型号再核一遍。AI 修复的 `first_key_connection` 跳过 `last_error: unauthorized` 的记录。遥测 `ai_assistant_invoked.agent` 对 `builtin` 落成 `other`。
- **AI 修复**：`fixsession.connection()` 改为 `ai_connections.first_key_connection()`——第一个内置循环能直接用的 Key 连接（老用户旧版「选中」的接口排最前，其余按保存顺序），不再只看各家族的 active provider。
