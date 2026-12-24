# 匿名用量统计（2026-08-20，默认关闭）

> 原文出自 `src/tavotto/AGENTS.md`「匿名用量统计（2026-08-20，默认关闭）」（2026-09-17 指导文档治理时迁出，正文逐字未改）。
> 这里是这一主题规则的**唯一全文**；`src/tavotto/AGENTS.md` 只留速查行。改规则改这里，并同步那一行。
> 看护用例（`src/tavotto/AGENTS.md` 那一行原「看护」格，2026-10-23 迁入；速查表不再列用例，加用例改这里）：`tests/test_outbound_https_trust.py`、`tests/test_telemetry.py`、`test_telemetry_api.py`、`test_telemetry_proxy.py`、`test_telemetry_invariants.py`、`test_telemetry_disclosure.py`、`test_distribution_metrics.py`

<!-- agents-route
sheet: src/tavotto/AGENTS.md
order: 270
改到: `engine/telemetry.py`、`EVENTS`、`services/telemetry_proxy/`、`collect_distribution_metrics.py`
主题: 匿名用量统计 → `telemetry.md`
必守要点: 不引入任何分析 SDK；`capture()` 永不抛不阻塞；范围扩大升 `CONSENT_VERSION`；HTTPS 只经 `tlstrust`
-->

事件契约与指标定义在 `docs/analytics/`（`telemetry-events.md` / `yc-metrics.md` /
`yc-dashboard.json`），隐私承诺在 `docs/privacy.md`，代理部署在
`services/telemetry_proxy/README.md`。改动前先读。

- **`engine/telemetry.py` 纯标准库**（Flask 父进程 import，边界同 updater）。
  **不许引入 posthog / requests / httpx / 任何分析 SDK**——为一个「失败无所谓」
  的可选功能，让主进程多出一条起不来的可能性，这笔账划不来。worker 子进程
  对遥测**一无所知**，一行都别加进去。
- **同意是三档**（`unset` / `enabled` / `disabled`）。「没设置」不是同意：
  unset 时一个字节不发、**连 install_id 都不生成**。`ever_enabled` 让「关掉
  再打开」不再重发 telemetry_enabled——那不是一个新用户。改采集范围要同时
  升 `CONSENT_VERSION` 并退回 unset 重新问：当初同意的不是这一版。
- **`TAVOTTO_NO_TELEMETRY=1` 是硬开关**，压过任何已保存的同意，并且**不弹**
  首启询问。它与 `TAVOTTO_NO_UPDATE_CHECK` 是**两个独立开关**，谁都不代管
  对方（合成一个 = 想关用量统计就得连安全更新提醒一起关）。conftest 把它钉成
  1、四条 workflow 的顶层 env 也钉成 1、smoke/bench 脚本各自注入——**CI 绝不
  产生真实的产品事件**，一台每天跑几十次的机器足以让「有多少人在用」失真。
  硬开关管不到「判定之后」：`reset_for_tests()` 必须 join 发送线程、`_post` 发出前再判一次
  硬开关（排在建 TLS 上下文 / opener 之后、紧挨着 `open`：那两步比几个字节码长），conftest 的会话级探针拦下并判红任何对遥测 endpoint 的真实 `urlopen`（#440：
  曾经每个 pytest 会话漏一条 `telemetry_enabled`）。
- **distinct_id 是本机随机 UUIDv4**，不从任何机器信息推导（没有 MAC、
  machine GUID、主机名、用户名）。它是**假名不是身份**，所以指标文档里一律
  写 "opted-in anonymous install"，绝不写 user。诊断包按键名 + **按值**两道
  抹掉它（`_PSEUDONYM_KEYS` + `_redact_text`）；开关状态不抹，那对排障有用。
- **白名单是结构性防线，不是自觉**：`EVENTS` 表里没有任何一个属性接受
  dict / list，值只能是 bool / 有界 int / 短枚举 / 受控版本串。文件名、路径、
  脚本、提示词、图内文字**在结构上就发不出去**。客户端与代理各有一份表，
  靠 `test_client_and_proxy_contracts_match` 逐条对拍（与 patchspec ↔ Rust
  同一套纪律）——**刻意不做 schema 编译器**，两张显式的表加一条对拍用例
  比一套机制好读也更难错。
- **`capture()` 永不抛、永不阻塞**：有界内存队列（满了丢）+ 一条懒起的守护
  线程 + 5 秒 socket 超时（国内慢网络实测，见 yc-metrics.md）。**没有落盘队列**——能把用户几周前的行为攒起来择机上传的
  队列，与「本地优先」是冲突的，还必然在磁盘上留一份行为记录。断网 = 丢事件，
  这是自觉的取舍。
- **证书按平台原生校验、证书失败是唯一一条日志**（2026-09-28）：`_post` 用每次现建的
  `build_opener(tlstrust.https_handler(tlstrust.client_context()))`（truststore；代理仍按投递那一刻的
  环境变量现读），不是模块级 `urlopen`——后者走 OpenSSL 读到的已装根证书，干净 Windows 起初没有
  `telemetry.tavotto.com` 链上的 ISRG Root X1（阿里云 Windows Server 2025 实测剔除侧 6/6
  `CERTIFICATE_VERIFY_FAILED`），遥测静默全丢，与 #439（macOS 冻结 sidecar 缺 CA）同一个形状。
  断网照旧一个字不写；**证书校验失败**（判据 `tlstrust.cert_verification_error`，与
  `private_python_tls` 同一口径）每进程记**一条** WARNING：根异常类型与信任来源按闭集明文
  （`logsafe.known`），消息 app.log 原样、诊断包里哈希。不弹界面、不改任何产品行为。conftest 的
  零网络探针因此截 `urllib.request.OpenerDirector.open`（`urlopen` 与现建 opener 都经过它），
  用例替换传输层也换这一个。看护：`tests/test_outbound_https_trust.py`（缺根 / 主机名不符 / 注入
  测试根投递成功 / 断网与协议层 SSLError 不记日志 / AST 钉「出站 HTTPS 只经 tlstrust」）。
- **成功边界埋点，不是点击埋点**：`export_completed` 在导出作业以 `done` / `partial`
  结束时（至少写成一个请求的图；**不是**「全部请求的文件都写完」，服务端）；`ai_assistant_invoked` 在
  `engine_ai.run()` 真的回了 session 之后（服务端）；pip/pipx 的
  `update_completed` 在升级命令成功之后。前端记的是「点了」，点了还会失败。
- **`export_result`（2026-10-15 引入）是终态事件，出处只有一个**：`exportjob._emit` 在作业走到
  终局时调 `ExportJob.on_terminal`（`_terminal_notified` 去重，**每个作业最多一次**），回调由
  `_prepare_export_job` 在作业被受理后挂上（`app._export_result_telemetry` →
  `engine/exporttelemetry.properties`）。同步 / 后台 / `run()` 早退 / 取消 / SSE 补拉与 `/state`
  轮询都不另发。**被拒（`prepare` 抛）与 `conflict` 不发**；用户重新提交 = 新作业 = 新尝试。
  不新增 `export_started`（无可安全联结的尝试标识，分母会诱导错误的 start/result 比较）。
  `export_completed` 语义不变（`done` 或 `partial` 才发），**不得**把它补读成 `export_result`。
  属性只含请求格式布尔（`pdf` / `png` / `eps` / `tiff` / `svg`，新增导出格式要同步这张表与代理契约）/ `delivered` / `stage` / `error_class` 闭集，不含错误码原文。
  它是 **CONSENT_VERSION 3** 的新范围之一（ADR 0134）：v2 的同意不再授权它，重新同意之前
  它和所有老事件一样一个字节都不发。
- **`mcp_tool_call`（2026-10-18 引入，ADR 0134 §MCP）出处只有一个**：MCP server 的
  `Server._call_tool_counted`（`tools/call` 派发处），属性只经插件 `tavotto_mcp/usage.py` 折成闭集，
  发送只经 `bridge.note_tool_call` → 本模块 `capture`。**不用 PostHog MCP SDK**、不带参数 / 返回内容 /
  错误原文 / 会话 id；同意读同一份 `config.json`，插件不弹同意框（`unset` 的纯插件用户一个字节不发）；
  进程退出时 `flush(1.5)` 有界排空。**内嵌画布发起的调用（`origin="canvas"`）不记**——画布不发遥测；
  画布会调的工具都在 `server.CANVAS_TOOLS` 声明这个参数。看护：`tests/test_mcp_usage.py`、`web/e2e/mcp-canvas.spec.ts`。
- **`ai_fix_session`（CONSENT_VERSION 5，ADR 0221 修订 §十三-7）出处只有一个**：`fixsession._settle`（审计与 trace 收尾之后）→
  `fixsession._emit_telemetry` → `capture`；每个修复会话最多一条。属性全是闭集枚举 / 有界整数，词表（工具名 / 结果码 / 收尾码 / 提供方）在
  `engine/fixtelemetry.py`，由 `tests/test_fixtelemetry.py` 与 `fixtools.REGISTRY`、工具错误码字面量（AST 扫）、`ai_catalog` 厂商 id 对拍；
  **计数摊平成 `calls_<工具>` / `fails_<工具>` / `code_<码>` 独立整数属性，不放宽「没有 dict / list」**。工具结果只在 `run_tool` 里折成
  （工具, 闭集码）计数进内存，结果文字一个字不进来；码表外 = `other`。加工具 / 加稳定错误码要同步 `fixtelemetry` 与代理契约。
- **`data_figure_result`（CONSENT_VERSION 6，ADR 0231 三期）出处只有三个，都在服务端**：A 采用提交的结局（`ai_data_service.commit`，ADR 0236 起数据页 / MCP / 内置助手共用
  这一处；在 `run_task` 返回之后，**跳过 `deduped`**）、B 整理会话第一轮落到 `failed` / `cancelled`（`ai_data_prepare_session._finish_round` →
  `_note_feedback`，同一会话同一状态只发一次）、C 同一进程里同一张表**第一次**得到 `nothing`（`ai_data_propose._note_feedback`）；
  `ask` / `candidates` 不发；**不新增 `data_figure_started`**（没有可联结的尝试标识）。三处都只调 `engine/datafigsettle.py`（先问
  `telemetry.enabled()`、再判引导舞台副本 `onboardingstage.is_stage_path`，没同意连属性都不算；`try/except` 不抛不阻塞），
  属性在 `engine/datafigtelemetry.py` 里**对着闭集过一遍**再出去：图类 / 图元从 `ai_data_recipe.FAMILIES` / `MARKS` 派生、文件类型与分档复用
  `datafigfeedback` 的闭集，`reason` 闭集（整理会话 / 画不出 / 提交失败稳定码）逐条写出并由 `tests/test_datafigtelemetry.py` 对着源常量与源码字面量（AST）对拍；
  闭集外一律 `other`。**与诊断包那份内存记录（`datafigfeedback`，开关 `ai.data_figure.feedback` 缺省关）互相独立**：事件只受遥测同意与
  `TAVOTTO_NO_TELEMETRY` 管，C 的「每表第一次」用 `datafigsettle` 自己的有界内存表，不读那份记录的 `nothing_counted`——开关关着事件照发、诊断包照样没有那一节。
  加稳定码要同步 `datafigtelemetry.REASONS` 与代理契约；**代理未部署就不得发带它的客户端**（新事件会被静默 400）。
- **`pro_feature_result` 的另外三项（CONSENT_VERSION 9，2026-12-22）只经 `engine/prousage.py`**：批注重改（`changeplan.finish` → `Task.on_finish`；被替代的交给接手的一代，放弃的与「继续完成」不记）、
  机理图（含付费 `glyph` / `graph` 的方案算成：桌面矢量编辑线程 / MCP 的 `vectoredit.commit`；**只记成功**）、外部审阅（带 Pro 加量凭证**新建**链接的会话落定；更新、取消、免费额度不记）。
  失败原因一律 `other`，不加字段；看护 `tests/test_prousage.py`。
- **`pro_feature_result`（CONSENT_VERSION 7，2026-12-11）一键排版与投稿核对的出处只有一个：`/api/pro/…/plan` 路由的视图边界**——`app._pro_recorded` 装饰器（Flask 与发送在 app.py，`engine/protelemetry.py` 只有词表与纯函数、不 import `telemetry`）
  （`app.api_pro_quick_layout_plan` / `api_pro_submission_check_plan`），**不在各个 return 上逐个埋点**：装饰器只读响应的 `ok` 与 `code`，
  所以路由以后多出的出口自动覆盖。**不算一次运行、不记**：`not_licensed`（路由门与引擎抛的都一样）、被 4xx 拒绝的请求、`HTTPException`；未捕获异常记
  `failed` / `other` 后原样再抛。路由里只有两处一行补记（`_pro_note`：实际排几张图 / 走哪条路；`_pro_note_error`：只供闭表读 `not_converged` 的指标清单）。
  先问 `telemetry.enabled()` 再判引导舞台副本（与 `datafigsettle` 同一做法），没同意连属性都不算；记录出任何错一律吞掉，响应不变。词表在
  `engine/protelemetry.py`，`tests/test_protelemetry.py` 用 AST 对着 `QuickLayoutError` / `SubmissionCheckError` 稳定码、求解器回的码、路由字面量与指标字面量对拍；
  `/api/pro/` 下的每条 POST 路由要么挂了装饰器、要么在测试里的豁免表里写明理由。**异常文字当不可信**：只在码是 `not_converged` 时才读，按闭表折成布尔。
  加稳定码 / 指标要同步 `protelemetry` 与代理契约；**代理未部署就不得发带它的客户端**（新事件会被静默 400）。
- **`script_run_result`（CONSENT_VERSION 8，2026-12-14，ADR 0239 的基线）出处只有一个：`prepsession.SessionService._done_callback` 里「这次运行最后一次尝试落定」**
  （`_run_ended`，会话锁内、`attempt.finalized` 之后；发送在锁外 `_emit_run`）。词表与纯函数在 `engine/runtelemetry.py`（不 import `telemetry` / flask），worker 子进程一行都不加。
  一次运行（`ledger.begin_run` 到下一次）至多一条：`RunNote.emitted` 一次性标记；报告派生函数（每次 GET 轮询都跑）不碰它。**只发终态**（`succeeded` / `failed` / `cancelled`）：
  接上了下一次尝试（换入口 / native 回退 / 换版本重跑）、「需要输入」、失败卡上等用户点「允许并运行」都不发——后者记 `pending`，确认后接上的尝试落定时发，一直没人答则在同会话下一次运行的
  `_claim_run`（`_flush_pending_run`）补发。被拦类别来自失败尝试的 `failure_fidelity`（`receipt.project_fidelity` 已白名单投影），**每次落定都先收进 `RunNote.blocked`**——回退之后的终态里已经没有它了。
  先问 `telemetry.enabled()` 与 `onboardingstage.is_stage_path`，没同意连属性都不算；记录出任何错一律吞掉。不经过准备会话的运行（`tavotto run` CLI、MCP / Agent 的运行路径、旧的 `/api/engine/preparation`）不在这条事件里。
  加稳定码 / 回退理由要同步 `runtelemetry`（`tests/test_runtelemetry.py` 对着 `pool` / `execpolicy` / `figcapture` 的常量对拍）与代理契约；**代理未部署就不得发带它的客户端**（新事件会被静默 400）。
- **编辑埋点只有一个调用点**：`documentStore.pushHistory`（commit 与 endTxn
  的共同漏斗）。一次拖动 = 一条事务 = 一条历史 = **一个事件**，不是 120 次
  pointermove；预览平面不 commit，因此天然不产生事件。`edit_kind` 由**历史
  标签的 key**（开发者写死的稳定标识）经闭表映射，查不到落 `other`——
  标签**文案**绝不能用，它被翻译过、还插值了用户的文件名与属性名。
- **重新同意可以并进「新功能」卡的最后一页（ADR 0254）**：`needs_reconsent` 且有没看过的介绍 → `telemetryStore.askInCard`，独立弹窗不出；卡被放弃（用户先动了手、记不了账，`telemetryStore.skipCard`）就当次退回独立弹窗，等那一下点击 / 按键走完再开；`unset` 的人永远走独立弹窗。
  两处的文案与按钮只有一份（`components/telemetry/ConsentParts`）。没翻到那一页就关掉 = 没表态：不写、不发，下次启动由独立弹窗来问；一次运行里定下由谁问就不改判。
- **CONSENT_VERSION 现在是 9**（2026-12-22：`pro_feature_result` 多三项功能；重新同意时 `saved_consent_version >= 8` 用 `reconsentDeltaOne`，否则用 `reconsentDelta`）。上一版 8（2026-12-14：新事件 `script_run_result`，8 里只有这一项；重新同意的说明按用户上次同意的版本分支：`saved_consent_version >= 7` 用 `reconsentDeltaOne`（只多这一项），否则用 `reconsentDelta`（从 4 升上来的四项：AI 修复记录 5、数据出图结果 6、Pro 功能结果 7、运行脚本的结果 8））。
  版本史：7 = `pro_feature_result`（2026-12-11）；6 = `data_figure_result`（ADR 0231 三期，2026-12-04）；5 = `ai_fix_session`（2026-12，ADR 0221 修订 §十三-7）；4 = `mcp_tool_call` 的工具名闭集加 `tavotto_list_journals`
  （2026-11-04，ADR 0155 §11，两侧 `EVENTS` + 代理 `contract.py` + 插件 `usage.TOOLS` 一起登记）。以 `telemetry.py` 的版本史注释为准。
  以下是 3 的来历：
  **CONSENT_VERSION 3**（2026-10-16，ADR 0134：导出终态事件 `export_result` + MCP 工具调用 `mcp_tool_call`
  + 诊断报告的可选错误摘要，**三个范围一次升版**；2 是 2026-09-02 Session 22 加的九条：刷新 / 接入状态 /
  教程三条 / 多选栏 / 保存 / 恢复 / 包操作）。升版三条保证各有用例：旧同意不再授权任何发送（含
  `export_result`）；重新同意不换 `install_id`；说过「不」的人不被再问、`unset` 仍 `unset` 且无 id、
  `TAVOTTO_NO_TELEMETRY=1` 压过一切且不弹框（`tests/test_telemetry.py` / `tests/test_telemetry_v3_consent.py`）。
  v3 的第二个范围**不走本模块的事件通道**：`engine/diagsummary.py` 在用户明确点发送时给 `POST /v1/reports/init`
  带 `error_summary`（同意快照 + 稳定错误码事实，规则见 `diagnostics.md`「错误摘要」）。再加事件仍照这条纪律：两侧 `EVENTS`
  表都登记、`tests/test_telemetry_proxy.py` 的样例表补一条、文档三处（events /
  privacy / README）一起改、范围扩大就再升版。`package_action` **没有包名**、
  `project_refresh_completed` 只发桶不发条数、教程只发 step id 与流程版本——
  「能不能带这个字段」的判据是「它能不能承载用户内容」，不是「方不方便分析」。
- **前端只发服务端推断不出来的那几条**，经 `/api/telemetry/event`，
  校验走**同一份** `engine/telemetry.validate`。`web/src/lib/telemetry.ts` 只缓存
  「现在发不发」+ 转发 + 分类，同意态与 install_id 一律不进前端
  （`public_settings()` 是唯一出口，**不含 install_id**）。
- **内嵌 Codex 画布不发遥测**：widget 打包了同一份前端代码，但没人调
  `setTelemetryEnabled`，`captureTelemetry` 是 no-op。它没有 sidecar 会话、
  也没有自己的同意上下文，继承一个只会让人意外——这是决定，不是疏漏。
- **代理 `services/telemetry_proxy/` 不进 wheel/sdist**（pyproject 的 exclude），
  也不给 Tavotto 加任何运行时依赖。应用里**没有也不该有** PostHog 密钥或地址
  （`test_no_posthog_key_or_direct_host_anywhere_in_the_client` 看护）：开源桌面
  应用里嵌的东西一律是公开的。提供商特有的 JSON 只在 `posthog.py` 一个文件里
  （与 `pdfbackend/` 同一条边界思路）。
- **发行量与用户是两回事**：`scripts/collect_distribution_metrics.py` 从 CI 发
  `github_release_asset_snapshot` / `pypi_daily_downloads` / `github_repo_snapshot`，
  distinct_id 是常量 `distribution_metrics`，**绝不混进用户队列**。GitHub 的
  `download_count` 是**累计计数器**，发的是快照、区间量靠做差；资产身份是
  `asset_id` 不是文件名（资产会被删掉重传）。**更新包与签名不算安装量**
  （`Tavotto.app.tar.gz` / `*-setup.nsis.zip` / `latest.json` 全是更新器自己拉的，
  算进去会让「装过的人」随老用户升级不断膨胀）。分类规则从真实发布工作流推出，
  不靠「.exe 就是安装包」的直觉。**桌面遥测丢事件必须无声，采集器丢数据必须
  有人看见**——所以采集器失败就让 workflow 红。
- **部署顺序（v3）**：先部署 infra #28（diagnostics-api 1.1.0，认识 `error_summary`；旧服务端 `extra="forbid"`），
  再发 v3 客户端。客户端保险：带摘要的 init 被拒为 `bad_request` 时去掉摘要重发一次，报告照送达。
- **部署顺序**：先发代理（它拒绝不认识的事件与 schema_version）→ 验 PostHog
  收得到 → 配采集器 → 再发客户端。反过来的话新事件会被静默 400，而且全绿。
- 验证：`tests/test_telemetry.py`、`tests/test_telemetry_api.py`、
  `tests/test_export_endpoint.py` 末节、`tests/test_telemetry_proxy.py`、
  `tests/test_distribution_metrics.py`、`web` 的 `lib/telemetry.test.ts` /
  `store/telemetryStore.test.ts` / `components/TelemetryConsentDialog.test.tsx` /
  `components/SettingsTelemetry.test.tsx`。

## 速查表原要点（2026-09-25 迁入，#608）

`src/tavotto/AGENTS.md` 那一行的「必守要点」从这天起只留索引（Codex 自动拼接的 32 KiB 上限，#608）。
下面是当时写在那一格、而本文上面没有逐字出现的要点，原文照搬、一字未改；
它们与上文同等有效，改规则时一并改这里。

- 不引入任何分析 SDK
- `capture()` 永不抛不阻塞、无落盘队列
- 加事件两侧表 + 样例 + 文档三处一起改、范围扩大升 `CONSENT_VERSION`
- 发行量指标绝不混进用户队列
