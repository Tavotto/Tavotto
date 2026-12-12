# ADR 0231：「从数据到图」的用户反馈闭环——匿名结果事件、诊断包一节、可选附上数据文件

日期：2026-12-04 · 状态：**Proposed（草案；维护者 2026-12-04 对方向与三件待定事项已拍板，见「已拍板事项」；一期已合入（#2572），二期已实现（本地，待评审；见「二期实现」）；三期已实现（本地，待评审、待部署；见「三期实现」）；文案表第 1、2 行与二期第 4、4b、6、7 行已批准，其余各行尚未批准）**
相关：[0118 诊断报告发送](0118-diagnostics-send-report.md)、[0134 同意书版本 3](0134-consent-version-3-export-result-and-error-summary.md)、
[0178 数据出图 v2](0178-data-to-figure-v2.md)、[0215 模型写整理脚本](0215-data-figure-model-written-scripts.md)、
[0221 修复 Agent 修订 §十三-7](0221-fix-agent-environment-repair.md)（`ai_fix_session` 并入匿名统计，本 ADR 的直接先例）、
[0229 新引导](0229-story-onboarding.md)（首启顺序与舞台隔离）；
规则全文：`docs/rules/backend/telemetry.md`、`docs/rules/backend/diagnostics.md`、`docs/rules/frontend/frontend-diagnostics.md`。

本文中的 `文件:行号` 均取自 `origin/main`（e32da5cca，2026-12-04）。行号会随后续提交漂移，实现时以符号名为准。

## 背景与目标

「从数据到图」（数据出图 v2 与 ADR 0215 的整理会话）已进 1.0，但维护者看不到它在用户手里的结果：画成了没有、画不出时是哪一类原因、数据长什么样。
现有两条通道都帮不上：

- 匿名统计里没有任何数据出图事件。ADR 0178 与 0215 都明文写着「不发遥测」（`0178-data-to-figure-v2.md:557`、`:839`；`0215-data-figure-model-written-scripts.md:212`），
  `tests/test_ai_data_roles.py:699-719` 还钉着「`telemetry.EVENTS` 里没有相关事件」。
- 诊断包里没有这一块：`0178:391` 与 `0215:310` 写着「不进诊断包」，缓存与对话记录一律不采集。

本 ADR 建立三件事，并让用户能在数据页失败或结果旁一步反馈：

1. **匿名统计结果事件** `data_figure_result`：一次出图尝试走到终态时一条，只含闭集枚举与有界整数。
2. **诊断包新增一节** `detail-data-figure.json`：默认带列名、类型与统计摘要。
3. **可选附上数据文件**：用户另行勾选，原样附上，可留作维护者的私有评测用例，界面写明这个用途。

## 已拍板事项（维护者 2026-12-04，原话「1.接受再问一次。2.可以。3.可以并写明。4.进1.0」）

1. 匿名统计加数据出图的结果事件，属于扩大采集范围，**接受向用户重新征求一次同意**（升 `CONSENT_VERSION`）。
2. 诊断包新增数据出图一节，**默认带列名与统计摘要**。
3. 用户另外选择附上的数据文件**可以留作私有评测用例**，发送界面上要写明这个用途。
4. 进 1.0（离代码冻结约 1–2 天，所以分期、按外部依赖排序）。

5. （2026-12-04 追加，原话「都按建议做，没事，1.0不着急，你放心做」）**默认内容只限**：列名、每列类型、各类计数、行数与体积的分档、图类 / 图元、原因码与闭集状态。文字样本、文件名 / 工作表名 / 路径、预览行一律不带。
   发送框另设一个需用户自己勾选的选项「附上与 AI 的对话和整理脚本」，与「附上数据文件」分开；两者都默认不勾、不记忆，「全选」都不包含它们。这个选项归二期。
6. **隐私说明要改**（二期，`docs/privacy.md` 与发送界面那句）：只有用户主动勾选附上的数据文件会长期保留一份私有副本，其余内容照旧 30 天删除；写明用户可以来信要求删除；
   **这些文件不发给任何外部 AI 服务**，只用于不经 AI 的评测与人工复现（以后要放开须另行征求同意）。
7. 数据文件 ≤ 32 MiB 才提供「附上」；超过则该项显示为不可选并说明原因。「只附开头 N MiB」不做。
8. 三期「能进 1.0 则进、不强赶」，退路照旧；1.0 不着急，验证不必为赶冻结压缩。

协调方补充（2026-12-04，已与相关负责人确认）：`CONSENT_VERSION` 现为 5，在途 PR 无人再动它，1.0 内只有本 ADR 升一次到 6；首启顺序保持
「同意弹窗先、引导后」；三期若赶不上冻结，拆到 1.0 之后的第一个小版本，最终由维护者定。

下文凡写「待维护者定」的，维护者尚未表态；凡写「建议」的，是本草案的推荐，不是已定事项。

## 事实核查

### 1. 同意书版本与重新征求同意

- `CONSENT_VERSION` 的实际值是 **5**：`src/tavotto/engine/telemetry.py:74`。同一文件 `:55-73` 的版本史写到 5（`ai_fix_session`，ADR 0221 修订 §十三-7，合入于 #2483）。
  `docs/rules/backend/telemetry.md` 里同时出现 4 和 5：「CONSENT_VERSION 现在是 4」是 2026-11-04 的旧句子，`ai_fix_session` 条写的是 5。**规则文档的「现在是 4」已过期**，实现本 ADR 时顺手改成 5 并接上 6。
- 在途与近期：`gh pr list --state open --search "CONSENT_VERSION"` 无结果；`git log origin/main -S CONSENT_VERSION` 最近一次升版是 f671c7a0d（#2483，升到 5）。
  协调方确认 #2534、#2550 只往已同意的 `ai_fix_session` 闭集加工具与码，不升版。1.0 内本 ADR 是唯一一次升到 6。
- 同意判据：`telemetry.py:427`（`consent == enabled` 且保存的版本 `>=` 现版本），升版后旧同意当场失效、一个字节都不发。
  `needs_reconsent()`（`telemetry.py:430-441`）**只对「同意过、但同意的是上一版」的用户为真**：说过「不」的人不再被问，`unset` 的人走首启询问。
  所以「向所有用户重新征求一次」实际是：已同意的老用户被再问一次；新用户与未表态的用户在首启弹窗里一并看到新范围；拒绝过的人保持拒绝。这是现行机制，本 ADR 不改。
- 弹窗触发：`web/src/store/telemetryStore.ts:39-57`，`askOpen = (consent === 'unset' && !hard_disabled) || needs_reconsent`；
  `web/src/components/TelemetryConsentDialog.tsx:128` 在重新征求时渲染 `tt('reconsentDelta')`；`TelemetryConsentDialog` 挂在 `web/src/App.tsx:143`。
- `reconsentDelta` 文案：`web/src/i18n/locales/zh-CN/dialogs.json:2441`、`en-US/dialogs.json:2472`，**每次升版整句替换**成「比上次多了一项：……」，现在写的是 `ai_fix_session`。
  升到 6 后它只写数据出图那一项；停在更早版本的用户（例如 3 或 4）只会看到最近这一项的说明——这是现有行为，本 ADR 不改，但需维护者确认是否接受（未查清当初是否有意）。
- 逐事件说明：`web/src/lib/telemetryDisclosure.ts:25-41` 的 `TELEMETRY_DISCLOSED_EVENTS` 与 `EVENTS` 严格同源（`tests/test_telemetry_disclosure.py:57`），行文在 `dialogs.json` 的 `settings.about.telemetry.sends.<事件名>`
  （`ai_fix_session` 在 zh-CN `:1272`、en-US `:1295`）。
- 首启顺序（协调方确认）：同意弹窗是挂在 App 根上、由 `askOpen` 决定的阻断式对话框；新引导不含同意询问，且在其第 5 层于 `askOpen` 为真时让位；老用户升级后的重新征求同意先于「再看一次」的引导。
  「读懂数据」提示 `UnderstandingNotice`（`web/src/components/datastudio/UnderstandingNotice.tsx`）只在进入真数据页第一次自动读懂数据时出现，与同意弹窗不同时刻。

### 2. 事件表的形状与代理对应表

- 客户端：`telemetry.py:130` 起的 `EVENTS: dict[str, dict[str, dict]]`，属性规格由 `_enum(...)`（`:84`）、`_int(max)`、`BOOL`、`VERSION` 构成；`export_result` 在 `:158`，`ai_fix_session` 在 `:271-293`。
  校验入口 `validate`（`:326`），发送入口 `capture`（`:567`，不抛、不阻塞，没同意即不发）。**属性里不允许 dict / list**：`ai_fix_session` 把计数摊平成 `calls_<工具>` 等独立整数属性。
- 代理：`services/telemetry_proxy/tavotto_telemetry_proxy/contract.py:429` 起的 `EVENTS`，`export_result` 在 `:452`，`ai_fix_session` 在 `:564`，辅助 `enum`（`:25`）/`integer`（`:29`）；
  `ai_fix_session` 的闭集词表在 `:66` 起，逐条与 `engine/fixtelemetry.py` 对拍。
- 两表由 `tests/test_telemetry_proxy.py:499` 的 `test_client_and_proxy_contracts_match` 逐条比对；`tests/test_telemetry_proxy.py:602` 另有样例表，**新事件要补一条**。
  `tests/test_fixtelemetry.py:204` 的 `test_worst_case_payload_fits_the_proxy_body_limit` 是「最坏载荷不超代理请求体上限」的先例，新事件照写一条。
- 部署顺序（规则原文，`docs/rules/backend/telemetry.md`「部署顺序」条）：**先发代理（它拒绝不认识的事件），验 PostHog 收得到，再发客户端**；反过来新事件会被静默 400 而且全绿。这是生产部署，需维护者当面同意。

### 3. 「一次出图尝试」的生命周期

**直接出图路径（规则出备选）：**

- `POST /api/ai/data-figure/propose`（`app.py:23946`）→ `ai_data_propose.propose`（`engine/ai_data_propose.py:1559`）→ 回三选一：`ask` / `candidates`（创建一个候选 `Session`，`ai_data_propose.py:271`）/ `nothing`（`reasons ∈ NOTHING_REASONS`，`ai_data_recipe.py:1975-1984`，8 个码）。
  **前端在每次下拉变化时重发 propose**，每次出 `candidates` 都新建一个 `Session`，所以会话数不等于尝试数；`Session` 的消亡点（`_drop` `:325`、`sweep` `:350` 的 30 分钟 TTL `:89`、`discard` `:439`、`make_room` `:338`）同样是「每次重发一次」，**没有可联结的尝试标识**（与 `docs/rules/backend/telemetry.md` 不新增 `export_started` 的理由同形）。
- 「采用」= `POST /api/ai/data-figure/commit`（`app.py:24274`）→ `_data_figure_commit_run`（`:24359`）→ `engine_ai_tasks.run_task`（`:24439`）。落盘判据 `executor.candidate.committed`（`:24444` 起），结论 `engine_ai_data_task.data_verdict`（`engine/ai_data_task.py:1167`：`verified` / `unverifiable` / `mismatch` / `unknown`）。
  同一请求号的重发被 `_claim_commit_rid`（`app.py:24304` 起）与 `find_request` 去重，回 `deduped`。候选会话留到 TTL，用户可在同一批里再提交别的备选，**每次非去重的提交 = 一次尝试**。
- 提交之前的失败（会话过期 404、数据变了 409 `propose_data_changed`）发生在 `run_task` 之前，不会走到上面的出口。

**整理会话路径（ADR 0215）：**

- 状态闭集 `running` / `ready` / `failed` / `cancelled` / `adopted` / `asking`（`engine/ai_data_prepare_session.py:57-66`），失败 / 结局原因码闭集 `REASONS`（`:96-110`，含 `max_turns` / `budget` / `tool_error_loop` / `auth` / `quota` / `refused` / `network` / `internal` / `cancelled` / `timeout` / `check_not_passed`）。
- 每一轮的唯一收尾点是 `_finish_round`（`:632`）：第一轮没交出可用结果时落 `failed` 或 `cancelled`（`:683`），AI 反问落 `asking`；「接着说」会重新起一轮，所以**一个会话可以有多个轮结局**。
  采用 = 出图提交（`app.py:24359` 起的 `held` 采用门，`_release_prepared_hold` `:24344`），与上一条同一个出口。会话只在内存里，进程重启即没有。

**终态发出点（本 ADR 的建议）：**

| 候选 | 位置 | 优点 | 缺点 |
|---|---|---|---|
| A. 采用提交的结局 | `_data_figure_commit_run` 在 `run_task` 返回之后（`app.py:24439` 之后），跳过 `deduped` | 每次非去重提交恰一条；有 `data_check`、候选配方（图类与图元）、失败码；与 `export_result` 的 `on_terminal` 同构 | 看不到「根本没走到采用」的尝试 |
| B. 整理会话的轮结局 | `_finish_round`（`ai_data_prepare_session.py:632`）里 `failed` / `cancelled` 落定那一刻 | 唯一收尾点、有原因码与轮数 | 一个会话可多条（每个失败轮一条，轮数有上界）；`asking` 不是终态，不发 |
| C. 「这张表落定为画不出（nothing）」 | `propose` 返回 `nothing` 处，借「最近一次尝试记录」去重 | 能统计画不出（这条线最想知道的信号） | 去重靠进程内存里的表标识：同表换文件内容后不再计数、进程重启后同一张表会再计一次；「需要问」与「提问后用户离开」仍然看不见，不发 |

**决定（维护者 2026-12-04 修订）：A、B、C 三个出口都发匿名事件，「需要问」不发。** 「画不出」必须进匿名统计。
C 的去重办法：进程内「最近一次尝试记录」按「项目 + 表」覆盖写（见下）；同一进程里同一张表（内存里的表标识，**绝不外发**）只在**第一次**得到 `nothing` 结果时发一条，之后同表重复 propose 不再发。
利弊如实记录：①同表换了文件内容（相同路径、不同字节）后不再计数——表标识不含内容；②进程重启后同一张表会再计一次；③「需要问」（`ask`）不是终态，不发；用户在提问处离开服务端看不见，也不发；
④记录有界（LRU），被挤出后同一张表会再计一次。这些偏差只影响「画不出」的计数口径，不影响隐私。

**表标识（键）的定义只有一处**：`ai_data_propose.feedback_key_of(folder_rel, table, sheet, prepared)`；出备选（`_note_feedback`）与提交（`feedback_key(sess)`）都从它取，取的是**读表那一刻**的文件夹与表路径——合画（`_read_merged`）会把文件夹换成落点目录、表路径换成改基后的路径，两边必须是改基之后的同一个值（Codex #2572 P2-1）；读整理好的表时键是整理会话号与候选号的哈希，与文件夹无关。键只作内存里的键，不出内存。整理会话的轮数取 `ai_data_prepare_session.SESSIONS.rounds`（即 `job.round`），经 `PreparedSource.rounds` 带进记录（P2-2）。

**去重办法：** 事件只在 A、B、C 三个服务端出口发；A 跳过 `deduped` 响应；B 只在状态首次落到 `failed` / `cancelled` 时发（以 `job.state` 变化为准，不依赖轮询）。
参照：`export_result` 的 `ExportJob.on_terminal` + `_terminal_notified`（`engine/exportjob.py:1036-1040`）与 `ai_fix_session` 的 `FixSession._settle`（`engine/fixsession.py:1050-1073`，`s.state == STATE_FINISHED` 提前返回）。
两个出口都在 `try/except` 里调 `telemetry.capture`，不抛、不阻塞（同 `fixsession._emit_telemetry`，`fixsession.py:644`）。

**不从引导舞台发出（协调方要求）：** 引导舞台的隔离层接管 `fetch` / `XMLHttpRequest` 等，放行的只有副本上的渲染、图内编辑、修改方案、导出相关请求与只读的 AI 能力查询（`0229-story-onboarding.md:38-58`）；
`/api/ai/data-figure/*` 与 `/api/ai/data-prepare/*` 不在白名单里，所以 A、B、C 三个出口**天然不会被舞台触发**。事件在服务端发出，前端示例与快照没有发出途径。
再加一道服务端保险：两个出口都先判 `engine/onboardingstage.is_stage_path(项目路径)`（`engine/onboardingstage.py:128`，`app.py:8512` 已有同类用法），为真则不发、不记。看护用例要把舞台副本项目跑一遍提交，断言 `capture` 零调用。

### 4. 原因码与闭集（可折成枚举的来源）

| 闭集 | 位置 | 个数 / 说明 |
|---|---|---|
| `REJECTIONS`（配方拒绝码）与 `ERROR_CODES = tuple(REJECTIONS)` | `engine/ai_data_recipe.py:180`、`:269` | 52 个码（含 `recipe_` 前缀的 `RECIPE_REJECTIONS`，`:558`） |
| `NOTHING_REASONS` | `ai_data_recipe.py:1975` | 8 个 |
| `CANDIDATE_CODES` | `ai_data_recipe.py:1953` | 19 个（标题与理由文案码） |
| `DROP_REASONS`（单个备选被剔除的原因） | `ai_data_propose.py:80` | 6 个 |
| `ai_data_propose.ERROR_CODES`（HTTP 稳定码） | `ai_data_propose.py:65` | 12 个 |
| 图类 `FAMILIES` 的键 | `ai_data_recipe.py:330` | 12 个：comparison / trend / relationship / distribution / paired / matrix / composition / ranking / interval / trajectories / dose_response / profile |
| 图元 `MARKS`（`MARK_RULES` 的键） | `ai_data_recipe.py:121`、`:169` | 20 个：points / jitter / line / step / band / errorbar / bar / stacked_bar / box / violin / hist / ecdf / density / fit_line / identity_line（y = x 参考线，2026-12-11 加；只作叠加层，不会是主图元）/ hline_summary / heatmap / field_map（平面分布图，2026-12-11 加）/ dot_matrix / paired_lines |
| 整理会话原因码 `REASONS` | `ai_data_prepare_session.py:96-110` | 11 个 |
| 数据核对结论 | `ai_data_task.py:1167` | `verified` / `unverifiable` / `mismatch` / `unknown` |

配方上的图类是 `FigureRecipe.family`（`ai_data_recipe.py:709-714`），图元在 `layers[i].mark`（`Layer`，`:563-566`），事件取 **`layers[0].mark`** 作主图元（实现时需确认「第 0 层即主层」，`role` 字段 `main` 的取法未逐处核对）。

提交失败的稳定码来源有两处：`verification.unmet[0].reason_code`（`app.py` 提交出口的 `else` 分支）与 `res.get("error")`（整理表的提交失败，如 `prepare_target_exists` / `disk_full` / `data_changed`）。
**这两处合起来的码集合没有现成的单一闭集，未查清全貌**；做法与 `fixtelemetry` 相同：三期用 AST 扫 `ai_data_*` 与 `ai_tasks` 里的稳定码字面量建闭集，闭集外一律记 `other`，并由对拍用例保证新增码时红灯。

**折成闭集的方式与对拍测试（照 `engine/fixtelemetry.py` + `tests/test_fixtelemetry.py` 的做法）：**

- 新模块 `engine/datafigtelemetry.py` 定义 `FAMILIES = tuple(ai_data_recipe.FAMILIES)`、`MARKS = ai_data_recipe.MARKS`、`REASONS = ("none", "other", *…)` 等，**从源头常量派生而不是抄一份**；`telemetry.EVENTS` 与代理 `contract.py` 各自引用这些词表（代理侧不能 import 引擎，像 `contract.py:66` 那样逐条写出，由对拍用例保证相等）。
- 对拍用例：①词表 == 源常量（`FAMILIES` / `MARKS` / `NOTHING_REASONS` / `DROP_REASONS` / 整理会话 `REASONS`）；②每个字面量稳定码都在闭集里（AST 扫）；③`properties()` 的输出全部过 `telemetry.validate` 且不含自由文本（金丝雀：把列名、路径、模型文字注入各输入，断言序列化结果里都没有）；
  ④`test_client_and_proxy_contracts_match` 自动覆盖两表相等；⑤最坏载荷不超请求体上限。
- 文件类型必须是闭集类别，**不是原始后缀**：`ai_data_figure.py:440-455` 的后缀族 → `csv`（`.csv`）/ `tsv`（`.tsv` `.tab`）/ `text`（`.txt` `.dat` `.asc` `.prn` `.xy`）/ `xvg`（`.xvg`）/ `jsonl`（`.jsonl` `.ndjson`）/ `xlsx`（`.xlsx` `.xlsm`）/ `sniffed`（后缀不在名单、按内容判定的文本表或工作簿，`sniff_kind` `ai_data_figure.py:2030`）/ `other`。
  整理会话读「任何文件」（`SOURCE_SUFFIXES = ("",)`，`ai_data_prepare_session.py:130`，轨迹类如 `.lammpstrj` / `OUTCAR`）一律落 `other`；若维护者要单列「轨迹类」，需要一份内容判据，目前没有，建议不单列。
- 行数、列数、体积用分桶（`DataSummary.row_count` / `columns` / `size`，`ai_data_figure.py:349` 起）：行数 `r_le_10` / `r_le_100` / `r_le_1k` / `r_le_10k` / `r_le_100k` / `r_le_1m` / `r_gt_1m`，列数 `c_le_3` / `c_le_10` / `c_le_30` / `c_gt_30`，体积 `b_le_100k` / `b_le_5m`（对应 `SMALL_BYTES`，`:43`）/ `b_le_100m` / `b_gt_100m`（`MAX_BYTES` 为 500 MiB，`:46`）。桶边界在实现时可调，但必须是词表里的闭集值。

## 决定

### 事件契约：`data_figure_result`（CONSENT_VERSION 6）

出处只有三个（见上表）：A 采用提交的结局；B 整理会话的失败 / 取消轮结局；C 这张表落定为画不出（每表第一次）。事件名与属性如下（全部为闭集枚举、布尔或有界整数）：

| 属性 | 类型 | 取值与来源 |
|---|---|---|
| `outcome` | enum | `drawn`（落盘且核对不是 mismatch）/ `mismatch`（落盘但数据核对不符）/ `not_drawn`（提交未落盘）/ `prepare_failed` / `prepare_cancelled` / `nothing`（C：这张表落定为画不出，`reason` 取 `NOTHING_REASONS`） |
| `data_check` | enum | `verified` / `unverifiable` / `mismatch` / `unknown` / `none`（B 出口与未落盘） |
| `reason` | enum | `none` / `other` / 提交失败码闭集 / 整理会话 `REASONS` 11 个；闭集在三期用 AST 扫建立（见上） |
| `source` | enum | `direct`（项目里的表）/ `prepared`（读整理好的表，`sess.prepared`） |
| `file_kind` | enum | 上节 8 类 |
| `size_bucket` / `rows_bucket` / `cols_bucket` | enum | 上节分桶；B 出口取不到表摘要时记 `none` 桶 |
| `family` | enum | `FAMILIES` 12 个 + `none`（B）+ `other` |
| `mark` | enum | `MARKS` 18 个 + `none` + `other` |
| `candidates` | int ≤ 50 | 该次提交所属候选会话里的备选数（`len(sess.items)`） |
| `chosen_rank` | int ≤ 50 | 所选备选在推荐顺序里的序号，0 = 推荐的那张（`items` 的插入顺序即推荐顺序，`ai_data_propose.py` 的 `Session` 注释） |
| `merged` | bool | 合画（`sess.merge is not None`） |
| `large` | bool | 大表（`sess.large`） |
| `rounds` | int ≤ 20 | 整理会话已用轮数（B）；A 路径上的 `prepared` 也取该会话轮数，`direct` 为 0 |

**不含**：文件名、路径、列名、单元格内容、用户的话、AI 的话、脚本、报错原文、会话 id、提示词、模型名。属性名里不出现用户可控字符。

**不新增 `data_figure_started` 事件**：没有可联结的尝试标识，分母会诱导错误的 start/result 比较（同 `export_started` 的结论）。
事件落进 `EVENTS`、代理 `contract.py`、`tests/test_telemetry_proxy.py:602` 样例表、`docs/analytics/telemetry-events.md`（表格行照 `:113` 的 `ai_fix_session` 写法）、`docs/privacy.md`（照 `:336` 与 `:351` 的版本记录写法）、
`web/src/lib/telemetryDisclosure.ts` 与 `dialogs.json` 的 `sends.data_figure_result`、`reconsentDelta`。`tests/test_ai_data_roles.py:699-719` 里「`EVENTS` 没有 roles / understand 相关事件」的断言按名字过滤，新事件名不含这两个词，不会误红，但同一用例关于「诊断包不带缓存与列名」的部分要随一期改写（见下）。

### 诊断包新增一节 `detail-data-figure.json`

**机制**（`engine/diagdetail.py`）：发送包的「一类内容」由 `PRIORITY`（`:62-80`，1–12 为默认项、13–15 为勾选项）、`DEFAULT_COLLECTORS`（`:3389-3402`）、`collect_<类>(src, opts, scrub)` 与 `SHARE`（每类字节份额）四处登记；
采集失败只让该类变成一份 `collection_error`（`collect`，`:3405` 起）。包内文件名到界面「将发送的内容」类别由 `diagsend.ENTRY_KINDS`（`engine/diagsend.py:106-136`）映射，没登记的算 `other`。
新增一个默认类别需同步：`PRIORITY`、`DEFAULT_COLLECTORS`、`SHARE`、`ENTRY_KINDS`（`detail-data-figure.json` → `detail_data_figure`）、前端 `settings.diagnostics.send.kind.detail_data_figure` 与 `short.data_figure`（`short.*` 的键集 = `diagdetail.PRIORITY`，由 `DiagnosticsSendDialog.test.tsx` 读 Python 源码对拍）。
`PRIORITY` 数字大的先被截断，且 13–15 现为勾选项；新默认类别的序号如何插入（顺延勾选项编号，还是取独立的序号）需实现时核对对拍用例，**未查清**，不影响设计。

**是否只在 ZIP 内**：是。`POST /v1/reports/init` 的载荷不变；服务端对包的约束只有 `ZIP_RULES`（`diagsend.py:680-687`）：条目名扁平且匹配 `^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$`、整包条目 ≤ 32、单条解压 ≤ 128 MiB、总量 ≤ 256 MiB、压缩比 ≤ 200、manifest ≤ 64 KiB。
现有约 9 个核心文件 + 12 个默认类别 + 3 个勾选类别，新增两个文件（本节 + 数据文件容器）远低于 32。**接收逻辑无需改**，但**更正**（一期实现时发现）：`diagnostics_api/zipcheck.py` 对不在 `KNOWN_BUNDLE_FILES` 里的条目只打 `unknown_entry` 标记、不拒收；而发版门禁 `scripts/ci/diag_contract.py` 会拿待发布 SHA 的 `ENTRY_KINDS` 对线上 `GET /v1/reports/contract` 比对，缺了就**拦发版**（`diagnostics.md`「新增顶层条目 = 同时改三处」）。所以新增 `detail-data-figure.json`（一期）与 `optional-data.zip` / `optional-prepare-log.zip`（二期）都要先在 infra 的 `contract.KNOWN_BUNDLE_FILES` 加上并部署（`ops/deploy.sh tavotto-cn`，需维护者当面同意），再发版；仓库内本草案原先写的「无需部署」不成立。bundle schema 原为 19（`engine/diagnostics.py:114`、`web/src/diagnostics/types.ts:30`，严格同源对）；
规则「新增文件算升号」（`docs/rules/backend/diagnostics.md`：「report.json 形状没变，但新增文件算 schema 5」，8 与 9 同例）适用，**升到 20**，Python（`diagnostics.BUNDLE_SCHEMA_VERSION`）、TypeScript（`web/src/diagnostics/types.ts`）两侧同改。
壳最小诊断包（Rust，`src-tauri/src/shell_report.rs` 的 `BUNDLE_SCHEMA`）**也必须跟着升到 20**：ADR 0130 §五写明壳包 manifest 的 `schema_version`「与引擎 `BUNDLE_SCHEMA_VERSION` 同值」，契约样例 `tests/golden/diag_shell_report.json`（含 Rust 写出的整包 `zip_base64`，用 `cargo test shell_report` 失败信息里给出的值替换，不手改）与 `tests/test_diag_shell_contract.py` 都按这个等式验。壳包的 report.json 形状没变（不含新条目），所以只改版本号与样例。接收端 `BUNDLE_SCHEMA_MAX = 99`，对 20 无要求变化；接收端的唯一要求仍是 `KNOWN_BUNDLE_FILES` 登记新文件名。

**先看再发的清单怎么生成**：`POST /api/diagnostics/send/prepare` 在本机备好整包并保管（`diagsend.py:159` 的 `PREPARED_TTL_S = 30 * 60`、`:922` 的 `FINISHED_KEEP_S`，包预算 64 MiB `:99`、全局保管预算 `:162`），回「会发送哪几类内容」（`ENTRY_KINDS` 闭集 id）；
用户可看包内逐文件清单或保存同一字节，`POST .../<id>/send` 且 `confirm: true` 才出网（`docs/rules/backend/diagnostics.md`「发送问题反馈」）。新增的一节自动出现在这份清单里，不需要另造生成逻辑。

**数据来源——进程内存里的「出图尝试记录」**：新模块 `engine/datafigfeedback.py`（建议名），只在内存，按项目有界（建议每项目最近 8 张表、最多 16 个项目、LRU），**不写盘、不进日志、不进任何别的出口**。
在 A、B 出口与 propose 返回处**覆盖写「这张表最近一次尝试」**：闭集状态码（`nothing` / `asked` / `candidates` / `drawn` / `mismatch` / `not_drawn` / `prepare_*` / `read_failed`）、原因码、图类与图元、所选序号，以及从 `DataSummary.to_dict()` 取出的受控字段。
覆盖写使「画不出」这种会重发的状态天然去重；事件只在 A、B、C 发。该模块与匿名事件共用同一个 `settle` 入口，**一期就把它接在 A、B、C 出口上，三期只在入口里加一句 `capture`**。
`tests/test_ai_data_roles.py:738` 钉着「`ai_data_roles` 模块不 import 遥测 / 诊断 / 追踪」，所以新模块必须独立，不得并入 `ai_data_roles`，也不得把「读懂数据」产出的角色与含义放进来（那是 AI 的解读，不属于「列名 + 类型 + 统计」）。

**默认内容的边界（重要）：** 维护者同意的默认内容是「列名与统计摘要」。核查结论：

- `DataSummary.to_dict()`（`ai_data_figure.py:422-437`）本身**不含行数据**，字段为 `file` / `sha256` / `size` / `columns` / `rows`（行数）/ `per_column` / `sheet` / `layout` / `groups` / `id_like` / `repeats` / `header_row`。
- 其中 `per_column[*].text` 是**每列最多 `TEXT_SAMPLES = 20` 条文字样本**（`ai_data_figure.py:50`、`:281-310`，采样处 `:1643`、`:2391`），是单元格原文，**超出「列名 + 类型 + 统计」**。
- `file` 是文件名，`sheet` 是工作表名，`FolderProfile` 的 `TableEntry.path`（`:2919-2930`）是相对路径，都含用户起的文字。
- 大表另有 `LargeInfo.preview`（`:339-346`，扫描时留下的前 40 行原文，`LARGE_PREVIEW_ROWS`）与文本表的预览行，是原始数据行，更不属于默认内容。
- 整理会话对话记录端点 `GET /api/ai/data-prepare/<sid>/transcript`（`app.py:24171`）回 `{rev, items}`，每条是 `user`（用户自己打的话，≤ 2000 字）/ `step`（闭集步骤码 `reading` / `writing` / `running` / `checking` + 次数与成败）/ `ai`（AI 回的话，≤ 4000 字，可能引用数据值）/ `end`（一轮结局）；
  按设计只在内存、不进遥测与诊断包（`ai_data_prepare_session.py:123`、`:18`）。
- 准备脚本端点 `GET /api/ai/data-prepare/<sid>/script`（`app.py:24152`）回脚本原文；脚本以绝对路径作 argv 读原文件（`ai_data_prepare.py` 模块说明），**设计上不嵌路径**，但模型写的代码里是否会嵌入示例行、列名、工作表名、路径，**未查清**（没有逐条扫描护栏的证据），只能当作可能嵌入。

据此，**默认内容只取**（对话记录、脚本、文字样本等一律不在其中）：`columns` 的列名（经下述脱敏）、每列 `kind` 与 `numeric` / `empty` / `nan` / `text_count` / `dates` 计数、`layout`、`groups` 与 `id_like`（列名与取值个数）、`repeats`、行数、体积字节数、分隔符名与编码名、表头行号、文件类型类别、闭集状态码与原因码、图类 / 图元 / 所选序号。
**默认不含**：`text` 样本、预览行、`file` / `sheet` / 路径（连哈希记号也不带）、`sha256`、整理会话的对话记录与脚本、「读懂数据」的解读。行数与体积在默认内容里只给分档。

凡超出「列名 + 类型 + 统计」的，**不得放进默认内容**（维护者 2026-12-04 已定，见已拍板 5）：

| 项 | 处理 |
|---|---|
| 文字样本（每列 ≤ 20 条） | 不带；只带「文字格个数」（已在 `text_count`） |
| 文件名 / 工作表名 / 相对路径 | 不带，不用哈希记号代替（一期的节里没有任何文件名类字段） |
| 大表预览行 | 不带 |
| 整理会话对话记录 | 默认不带，连角色与步骤码也不带（默认内容只留「是否用了 AI 整理」「整理会话的闭集状态码与轮数」）；原文并入二期的选项「附上与 AI 的对话和整理脚本」 |
| 准备脚本 | 同上，并入「附上与 AI 的对话和整理脚本」 |
| `sha256` | 不带（随数据文件附上时才记在容器内的清单里） |

**脱敏对列名与摘要的作用：** 发送包的文本脱敏唯一实现在 `engine/diagnostictext.py`（`_redact_text` 保留为兼容入口），规则为：邮箱一律 `<email>`、主目录 `~`、系统用户名 `<user>`、项目路径 `<project:哈希>`、密钥 / 令牌 / Cookie 等按键名与按值抹除（`docs/rules/backend/diagnostics.md` 的「项目在哪、叫什么不出门」「邮箱」两条与 `diagdetail.is_secret_key`、`_SECRET_VALUE`）。
detail 各类采集经 `Scrubber`（`diagdetail.collect` 里统一创建）过一遍。对本节的含义：

- 列名里的邮箱、路径形文字、密钥形文字会被抹或换记号，**列名里的人名、课题名、样品编号不会被抹**（与 `docs/privacy.md:478-482` 对其它类别的声明同构：「Project folder names, file names and text inside figures are **not** removed」）。维护者已同意带列名，隐私文案要写明这一点（见文案表）。
- **按键名抹值的陷阱**：若把列名当 JSON 的键（如 `per_column: {"password": {...}}`），键名命中 `is_secret_key` 时整段统计可能被抹掉。设计上列名一律放在**值**里（`columns: [{name, kind, numeric, …}]`），不作键；看护用例用 `password` / `token` / 邮箱 / 路径形的金丝雀列名断言统计仍在、金丝雀按规则被抹。
- 对列名的逐条效果**未逐条验证**，一期用金丝雀用例钉住。
- 「不进遥测」与「不改导出包」不变：本节只在**发送包**里（与 `detail/` 同一条路径，`diagnostics.md`「导出包严格脱敏不变，仅发送包多 `detail/`」）。

**字节预算**：本节很小，建议 `SHARE["data_figure"] = 256 KiB`（超出先丢后到的）；包总预算 64 MiB 与 30 分钟保管不受影响。

### 可选附上数据文件

**勾选项机制已有先例**：`DetailOptions`（`diagdetail.py:136-153`）三个勾选项 `source` / `crash_reports` / `corrupt_sessions`，**默认全 false、不记忆**，引擎只认字面 `True`（`parse_options`），勾选变化 = 重新备包；`optional-source.zip` 等是内层 zip（`CONTAINERS`，`:73-84`，外层 STORED）。
Windows 崩溃转储 `.dmp` 是「无法脱敏、整份原样附上、整份取舍」的先例（`docs/privacy.md:489-492`）。数据文件照此办理：新增第四个勾选项 `data_files` → 容器 `optional-data.zip`（类别 `detail_data_files`）。

**界面控件**：任务要求「界面规矩禁止复选框，沿用现有发送弹窗的控件」，**核查结果与前提不符**：现有发送弹窗用的就是复选框——`web/src/components/settings/DiagnosticsSendDialog.tsx:553-580` 的三个 `<Checkbox>`（`web/src/components/ui/Checkbox.tsx`，注释写明「复选框：全产品只有这一种」），
联系作者窗口同样（`web/src/components/contact/ContactDialog.tsx:29` 的 `DIAG_EXTRA_KEYS`、`:187`、`:227`）；`docs/rules/frontend/ui-visual-discipline.md:18` 禁的是「第二套复选框与开关」，不是复选框本身。
所以建议**沿用 `Checkbox`，加第四项**，并同步两处键列表（`DiagnosticsSendDialog` 的 `EXTRA_KEYS` 与 `ContactDialog` 的 `DIAG_EXTRA_KEYS`，及 `OPTION_KEYS` / `short.*` / `extra.*` / `extraHint.*` 的对拍）。维护者 2026-12-04 已确认沿用，不再待定。

- 「全选 / 全不选」（`data-diag-send-extras-all`）**不得**把数据文件一并选上：数据文件是整份原样外发，必须逐次、单独勾选。建议全选只作用于原有三项。
- 勾选后在该项下面出现风险短句与用途句（沿用 `extraHint.*` 的机制：勾上才显示，勾选那一刻正是需要知情的时候）。

**附哪些文件（二期取舍规则，已实现）**：**只附用户正在反馈的那一张表**——发送窗口必须从数据页的「反馈绘图问题」入口打开、带着明确的「项目 + 表」上下文，才提供这两项；从设置、右下角反馈卡、「联系作者」等没有表上下文的入口打开时两项都不出现（联系作者窗口不加这两项），绝不把内存里记录的多张表一起带走。
上下文只是查内存里「来源登记」的键，路径取自引擎读表时的登记、不取自请求；打包前重新核对：普通文件、路径上（含上级目录）无符号链接、仍在项目文件夹内、体积与 `sha256` 和登记一致；任一不符 → 该选项**不出现**（不新写说明文字）。

- 普通单表：附那一个文件。
- 合画（多张表）：把参与的各表都附上（`table-1`、`table-2`…，同一工作簿只算一份），合计 ≤ 32 MiB；超过即不可选；任一份核对不符 = 整项不出现（不附半套）。
- 读「AI 整理好的表」：附用户选的**原始来源文件**（`PreparedSource.source_rel` + `facts.source_sha256` / `source_bytes`，合计 ≤ 32 MiB，否则不可选）；整理出的表不单独附（脚本在「与 AI 的对话和整理脚本」那个选项里）。来源是整理会话登记的一个项目内普通文件，`sha256` 是它的原始字节哈希，身份可靠。
- 「与 AI 的对话和整理脚本」只在内存里还有这张表对应的整理会话时出现。

包内用中性名 `table-1.<后缀>`（后缀不在已知闭集 `TABLE_SUFFIXES` 内就用 `.bin`），`index.json` 只记体积、`sha256`、文件类型类别，**不记原文件名 / 路径 / 工作表名**。登记只在内存、绝不进默认一节（`detail-data-figure.json` 仍无文件名、路径、`sha256`，金丝雀用例钉住）。
体积判据先比体积再哈希：合计 > 32 MiB 直接「不可选」，不读不哈希。备包后总量超预算：数据文件**整份移除**（`diagdetail.WHOLE_KINDS`，不留半份），界面沿用现有的「体积超过上限，已按优先级截短：…」与「附加内容太大，这次没能附上」两句，不新写句子（二期后续修订：整份移除不再列进「已按优先级截短」，只由后一句表达，见下）。

**大文件与 64 MiB 预算**：包上限 64 MiB（`diagsend.py:99`，以服务端 `upload.max_bytes` 为准，超限不保管不裁剪回 `too_large`）；已有「勾选项最先被截」的顺序（`docs/privacy.md:499-503`）。数据文件不能被默默截成半份（半份工作簿不可读），必须整份取舍。
用户有 3.6 GB 的轨迹文件（`ai_data_figure.MAX_BYTES` 为 500 MiB，整理会话读文件不受该限，`ai_data_prepare.py` 说明「可能几个 GB」）。

- **已定（维护者 2026-12-04）**：数据文件 ≤ 32 MiB 才提供该选项；超过则该项显示为不可选并写明体积与原因，不提供截取，「只附开头 N MiB」不做。备包时若加上数据文件后总量仍超预算，整份移除数据文件并明示（不静默丢）。
  内层 zip 外层 STORED，不触发压缩比 ≤ 200 的拒收。

**第五项「附上与 AI 的对话和整理脚本」（二期，维护者 2026-12-04 已定要有，文案待批）**：新增勾选项 `prepare_log` → 容器 `optional-prepare-log.zip`（类别 `detail_prepare_log`），内容是该次整理会话的对话记录（用户的话、AI 的话、步骤与结局）与准备脚本原文，经 `Scrubber` 脱敏但**不保证**抹净（含单元格值与用户文字的可能）。
只在内存里有这次整理会话时才可选；与「附上数据文件」分开勾选，默认不勾、不记忆、「全选」不含。

**保留期限承诺与「留作私有评测用例」的冲突**：

- `docs/privacy.md:554-560`：服务端「keeps a report for 30 days and then deletes it」「Reports are deleted automatically after 30 days」，并可凭报告编号请求提前删除；`diagsend.RETENTION_DAYS = 30`（`diagsend.py:101`）。
- 「留作私有评测用例」意味着维护者在 30 天内把文件**下载到私有存储并无限期保留**。这与上述两句**冲突**（用户读到的是「30 天后删除」），必须改文字，并且**这不是服务端变更**：服务端仍 30 天删除，副本在维护者自己的私有存储里。
- 需要改的文字（英文原文在 `docs/privacy.md`，同步官网隐私页）：①「Retention and access」与「Deletion」两条要区分「服务端报告 30 天」与「用户另选附上的数据文件的私有副本」；②「Three extras」改为四项并说明数据文件是整份原样、不脱敏；③「What is transmitted」加数据文件一项。
- **已定（维护者 2026-12-04）**：只有用户主动勾选附上的数据文件会长期保留一份私有副本，其余内容（默认一节、对话与脚本等）照旧 30 天删除；用户可以来信要求删除（凭报告编号；本机私有索引按 `TVD-` 编号建立，保证能找到并删除副本）。
  **这些文件不发给任何外部 AI 服务**，只用于不经 AI 的评测与人工复现；以后要放开须另行征求同意。「附上与 AI 的对话和整理脚本」同样按 30 天删除，不进私有评测集（待维护者另定则另议）。
- 私有副本的具体存放位置、复核周期仍待维护者定（见待定清单）。

### 反馈入口放哪

位置与交互（具体文案见下表，界面规矩见 `web/AGENTS.md` 与 `docs/rules/frontend/`：不撑大原有卡片、不加横条、一句话、书面语、不出现「模型 / 提示词 / 执行器 / 会话」）：

1. **失败态**：`web/src/components/datastudio/DataDraft.tsx` 里画不出（`phase === 'nothing'`，`:260-280`）、出图失败（`phase === 'failed'` / `problem?.kind === 'commit'`，`:219`）、读不了（`phase === 'unreadable'`，`:244`）几种状态已有「一句话」；入口放进**同一行**，用与「仍然绘图」（`data-studio-draw-anyway`，`:268-274`）同一种行内文字按钮（无底色块、无图标、`h-6` 圆角、灰字悬停变深），不新增行、不新增卡片。
2. **出图结果旁**：结果视图（`CandidateStage.tsx`）里图下方现有的灰字说明行末同一种行内文字按钮；具体挂在哪一行实现时按现有布局选定（**未查清**该文件内的确切行位）。
3. **动作**：点击只打开现有的「发送问题反馈」确认框（`DiagnosticsSendDialog`，状态在 `web/src/store/diagSendStore.ts`），**不预先勾任何一项、不新开一套窗口**；确认框顶部的说明写明「本次数据出图的尝试」会随报告发送（即清单里出现数据出图一节）。数据页以外的入口（右下角反馈卡、设置里的入口）照旧；只要进程内存里有尝试记录，这一节就出现在包里。
4. 不弹窗、不加横条、不加徽标；没有尝试记录时入口不出现。引导舞台里没有该入口（舞台不挂数据页）。

## 三期拆分（按外部依赖排序）

### 一期：诊断包一节 + 反馈入口（放在开关 `ai.data_figure.feedback` 后面；不改接收逻辑，但发版前要更新 infra 已知文件名表）

- 改：新增 `engine/datafigfeedback.py`（内存尝试记录）并接入 `app.py` 的 propose 返回处、`_data_figure_commit_run`（A）、`ai_data_prepare_session._finish_round`（B）；`engine/diagdetail.py`（`PRIORITY` / `DEFAULT_COLLECTORS` / `SHARE` / `collect_data_figure`）；`engine/diagsend.py`（`ENTRY_KINDS`）；
  `engine/diagnostics.py` 与 `web/src/diagnostics/types.ts`（schema 19 → 20）；`web/src/components/datastudio/DataDraft.tsx` 与 `CandidateStage.tsx`（入口）；`dialogs.json` 的 `kind.detail_data_figure` / `short.data_figure` / 入口文案；
  文档：`docs/rules/backend/diagnostics.md`、`docs/rules/frontend/frontend-diagnostics.md`、`docs/privacy.md`（默认内容一条）、本 ADR 对 0178 / 0215「不进诊断包」两句的修订说明。
- 不变量：本节只在发送包、不进导出包；默认内容仅限上节列出的字段；不写盘、不进日志与遥测；列名只作值不作键；舞台副本项目不记录；采集失败不让备包失败。
- 看护用例：`tests/test_data_figure_feedback.py`（新：尝试记录覆盖写与有界、舞台副本不记录、状态闭集）、`tests/test_diagnostics_bundle.py` 增一组（金丝雀：列名含邮箱 / 路径 / 密钥形 / `password` 键名、文字样本、预览行、文件名、sheet 名、对话记录、脚本一律不在包里；统计仍在）、
  `DiagnosticsSendDialog.test.tsx` 的 `short.*` / `kind.*` 对拍、数据页入口只在有尝试时出现的 vitest、`test_bundle_schema_is_one_number_on_both_sides`。改 `tests/test_ai_data_roles.py:699` 的断言口径（诊断包不再「找不到列名」，改为「不含读懂数据的角色与含义」）。
- 是否需要部署：**需要 infra 诊断服务的已知文件名表加一行并部署**（否则发版门禁拦、线上包被打 `unknown_entry`；不影响收包）；匿名统计代理与同意版本不涉及。一期整体放在开关 `ai.data_figure.feedback`（默认关）后面。
- 赶不上冻结的退路：入口按钮与 `detail-data-figure.json` 一起带开关 `ai.data_figure.feedback`（默认关）合入，1.0 发版后再翻开；或只合引擎侧一节、入口留到首个小版本（用户仍可从设置里的发送入口带出这一节）。**一期自身约 1–2 天**：改动面窄、无服务端，最大风险是 `diagdetail.py` 与对拍用例（`short.*` / `PRIORITY` 序号）的联动，以及全量测试在冻结窗口内跑完。

### 二期：可选附上数据文件、附上与 AI 的对话和整理脚本 + 用途说明（依赖一期；需随 infra 已知文件名表一并更新，见下）

- 改：`engine/diagdetail.py`（`OPTION_KEYS` / `DetailOptions` / `OPTION_KINDS` / `CONTAINERS` / `collect_data_files` / `collect_prepare_log`）、`engine/diagsend.py`（`ENTRY_KINDS`、预算与「整份取舍」）；`DiagnosticsSendDialog.tsx` 的第四、第五项（仅数据页入口打开时出现；`ContactDialog.tsx` 不加）；
  `dialogs.json` 的 `extra.data_files` / `extra.prepare_log` / `extraHint.*` / 过大说明；`docs/privacy.md` 保留期限与三处文字（见上）；官网隐私页同步。
- 不变量：两项默认不勾、不记忆、不进「全选」；数据文件整份原样、不脱敏、不截半份；仅附当次尝试记录里的文件并重新核对身份；超 32 MiB 则不可选并说明；包内不带原文件名；界面写明用途与保留方式；数据文件不发给任何外部 AI 服务。
- 看护用例：`tests/test_diagnostics_bundle.py`（勾选才附、默认不附、全选不含、符号链接 / 换文件 / 改过的文件不附、32 MiB 以上不可选、总量超预算整份移除并说明、容器名与条目数过 `ZIP_RULES`）、`DiagnosticsSendDialog.test.tsx` 与 `contact.test.tsx` 的五项对拍。
- 是否需要部署：客户端与服务端接收逻辑**不需要改**；但新增顶层条目要登记 infra 诊断服务的已知文件名表（见「是否只在 ZIP 内」的更正）。**文案与隐私页必须先于发版得到维护者批准**（见文案表）。
- 赶不上冻结的退路：整期顺延到首个小版本，一期不受影响。**若隐私文字来不及批，宁可整期不发**：不得在没写明用途与保留方式时上线勾选项。
- **打开开关的前置条件（二期）**：自动分诊流程（`diag-triage`，在仓库之外）在把包交给任何 AI 会话之前，**必须先把 `optional-data.zip` 移到私有存储并从包里剔除**——否则「不发送给任何 AI 服务」不成立。该流程不在本仓库，本期不改；**在它落实之前不得翻开 `ai.data_figure.feedback`**（默认关，所以不影响现有用户）。

### 二期实现（2026-12-04，本地实现，待评审）

- 引擎：`engine/datafigattach.py`（内存来源登记 + 打包前核对）、`diagdetail`（`OPTION_KEYS` 五项、`CONTAINERS`、`PRIORITY` 16 / 17、`SHARE`、`collect_prepare_log` / `collect_data_files`、`WHOLE_KINDS` 整份取舍）、`diagsend.ENTRY_KINDS` 两行、`ai_data_propose._note_feedback` 登记、`app` 备包端点读请求体的 `data_context` 并在响应里回 `attach`。
- bundle schema 20 → 21（新增顶层条目算升号；Python / TS / Rust `BUNDLE_SCHEMA` / golden 一起改，golden 的 `zip_base64` 取自 `cargo test shell_report` 的输出）。
- 前端：`diagSendStore.openForData`（普通 `setOpen` / `openWithNote` / 关窗清掉上下文）、`DataFeedbackLink` 的 `dataContextOf`（与 `propose` 请求同形）、`DiagnosticsSendDialog` 的两项（不在「全选」里）。
- 二期后续一（维护者 2026-12-04「按推荐」）：整份取舍的类别被移除时，「已按优先级截短：…」不再列它——`diagdetail.fit` 给 `WHOLE_KINDS` 的 `truncated` 条目带 `whole: true`（旧字段与 manifest 如实记录不变，`diagsend.inspect_bundle` 原样带到备包摘要，不动 bundle schema），界面只用没有 `whole` 的条目拼那一行、都没有则整行不出现；整份移除只由「附加内容太大，这次没能附上」表达。不新增、不修改文案。看护 `tests/test_data_figure_feedback_whole_cut.py`、`DiagnosticsSendDialogWholeCut.test.tsx`。
- 二期后续二（维护者 2026-12-04「三件事都按建议」；入口位置待维护者看真页面后定，做成容易挪走的小改动）：整理**失败 / 被取消**后也能附「与 AI 的对话和整理脚本」。入口：`PrepareThread` 里最新一轮（会话状态为 failed / cancelled）的标题行最右，复用 `DataFeedbackLink`（`context={{ prepared: 会话号 }}`）与现有文案，经 `TaskChecklist` 的 `titleAside`（折叠按钮之外，不换行、不撑高）；开关关着 / 整理在跑 / 成功 / 后来某轮没成而会话仍是整理好时不出现。引擎：`datafigattach._resolve` 在登记里查不到时走 `_failed_prepare_only`——只认 `{prepared: 会话号}`（可带 `folder`），按内存会话表（`SESSIONS.state_of`，本项目 scope）核对状态必须是 failed / cancelled，只给 `prepare_log`（没有脚本就只带对话），**数据文件不出现**（失败的会话没有登记过来源身份）；形状不对 / 查不到 / 别的项目 / 已过期 / 状态不对一律「没有」，不区分原因。规则与 #2578 相同：默认不勾、不进全选、受开关控制、只在数据页入口、过脱敏。看护 `tests/test_data_figure_feedback_failed_prepare.py`、`prepareThreadFeedback.test.tsx`。
- 文案取维护者 2026-12-04 的批准稿，见下表。**发版前**还要：infra 已知文件名表加 `optional-data.zip` / `optional-prepare-log.zip` 并部署；官网隐私页同步 `docs/privacy.md` 的改动。

### 三期：匿名统计事件 + 升版 + 代理 + 文档（需部署，依赖维护者当面同意）（**已实现于本地，见下节「三期实现」**）

- 改：`engine/datafigtelemetry.py`（词表与 `properties`）、`engine/telemetry.py`（`EVENTS` 加 `data_figure_result`；`CONSENT_VERSION` 5 → 6 与版本史注释）、`services/telemetry_proxy/.../contract.py`（对应表与词表）、A / B 两个出口里加 `capture`；
  `tests/test_telemetry_proxy.py` 样例表、`tests/test_telemetry_v3_consent.py` 同类的升版用例（旧同意不再授权任何发送；重新同意不换 `install_id`；说过「不」的人不被再问）；
  `web/src/lib/telemetryDisclosure.ts`、`dialogs.json` 的 `sends.data_figure_result` 与 `reconsentDelta`；`docs/analytics/telemetry-events.md`、`docs/privacy.md`（版本记录加一条 Consent version 6）、`docs/rules/backend/telemetry.md`（出处条目，并把「现在是 4」改为 5 → 6）；官网隐私页同步。
- 不变量：事件只有 A、B、C 三个服务端出处；属性全是闭集 / 有界整数 / 布尔，没有 dict / list；两表对拍；`CONSENT_VERSION` 只升这一次（若别的线也要升，挂在其后合成一次）；升版后旧同意当场失效；`TAVOTTO_NO_TELEMETRY=1` 压过一切；舞台副本项目不发。
- 看护用例：`tests/test_datafigtelemetry.py`（词表对拍源常量、字面量码对拍、`properties` 过 `validate` 且无自由文本金丝雀、最坏载荷、A 出口 `deduped` 不发、B 出口同一状态只发一次、C 出口同一张表只发第一次 `nothing`、`ask` 不发、舞台副本零调用、没同意 / 版本过期零字节）、`tests/test_telemetry_proxy.py:499`、`tests/test_telemetry_disclosure.py:57`、`TelemetryConsentDialog.test.tsx`（`reconsentDelta`）。
- 是否需要部署：**是**。顺序：先部署遥测代理（认识新事件）→ 验 PostHog 收得到 → 再发客户端（`telemetry.md` 部署顺序条）。生产部署需维护者当面同意，并记录回滚版本。
- 赶不上冻结的退路：**能进 1.0 则进、不强赶**；赶不上就拆到 1.0 之后的第一个小版本（维护者 2026-12-04：1.0 不着急）。一、二期不依赖三期；一期的尝试记录在三期只多一句 `capture`。三期不进 1.0 时 `CONSENT_VERSION` 保持 5，1.0 用户不会被再问一次；若三期进了 1.0 而代理没先部署，客户端的新事件会被静默 400，所以**代理未部署就不得发带三期的客户端**。

### 三期实现（2026-12-04，本地实现，待评审；未推、未部署）

- 引擎：`engine/datafigtelemetry.py`（词表与 `properties`，纯叶子、不 import `telemetry`）、`engine/datafigsettle.py`（三个出口的发送、舞台保险、去重表）、
  `telemetry.EVENTS["data_figure_result"]` + `CONSENT_VERSION` 5 → 6；出口接线：A = `app._data_figure_commit_run` 里 `not res.get("deduped")` 之内、B = `ai_data_prepare_session._finish_round` → `_note_feedback`（首轮落 `failed` / `cancelled`）、C = `ai_data_propose._note_feedback`。
- **与一期记录的开关关系**：一期的内存记录受 `ai.data_figure.feedback`（缺省关）管，匿名事件不依赖它。落法：①`_note_feedback` 先算表标识、先调 `datafigsettle.nothing`，**之后**才判开关、才写记录；
  ②「每表第一次 `nothing`」用 `datafigsettle` 自己的有界内存表（`(项目, 表标识哈希)`，`MAX_SEEN = 256`，LRU），不读记录里的 `nothing_counted`；③A 的表摘要取提交时已读到的 `prepared.values`，不取记录里存的形状；
  ④B 用 `(项目, 会话号, 状态)` 的内存表保证同一状态只发一次。所以开关关着：事件照发、诊断包没有「数据出图」一节、数据页没有反馈入口。
- **实现中与 ADR 正文的差异**：①`reason` 闭集除「提交失败码 / 整理会话 `REASONS`」外还含 `NOTHING_REASONS`（C 的原因码）与 `ai_tasks.UNMET_REASON_CODES`；
  ②整理会话的 `REASONS` 在 `datafigtelemetry` 里逐条写出（`ai_data_prepare_session` 经 `fixsession` 引到 `telemetry`，import 会成环），由测试对拍源常量；
  ③主图元取「第一个 `role == "main"` 的层，没有就取第 0 层」；④`PreparedRef` 新增 `rounds`（出备选时整理会话已用的轮数）供 A 取 `rounds`；⑤没同意时先问 `telemetry.enabled()`，连属性都不算。
- 看护：`tests/test_datafigtelemetry.py`（词表对拍、AST 字面量码、金丝雀、最坏载荷、三个出口、`deduped` 不发、舞台零调用、没同意 / 版本过期 / 硬开关零调用、开关关着事件照发）、`tests/test_telemetry_v3_consent.py` 5 → 6 一节、`tests/test_telemetry_proxy.py` 样例表。
- **发版前**：先部署遥测代理（认识新事件）→ 验 PostHog 收得到 → 再发客户端；官网隐私页同步 `docs/privacy.md`。文案表第 9–11 行仍待维护者批准。

## 私有评测集纪律

1. **用户文件只进私有仓库 / 私有存储**（具体位置待维护者定），按报告编号 `TVD-…` 建立索引，使「凭编号删除」可兑现。本机 `~/TavottoDiag/<TVD>/` 是诊断包的本地解包目录，不是评测集；评测集另建。
2. **自动分诊流程与任何人都不得把用户文件或其片段复制进公开仓库的测试夹具**：包括数据行、列名全集、文件名、`sha256`、工作表名、整理出的表、截图。公开 PR / issue / 提交信息 / CI 日志 / 公开 artifact 同样不得带。
   现行 `~/.claude/skills/diag-triage/SKILL.md` 已禁止在 PR / issue / 提交信息里写「文件名全路径、数据内容、脚本原文」，但**没有明说夹具与测试数据**；本 ADR 合入后需在该 skill 的隐私条里补一行「用户附上的数据文件与其片段不得进入公开仓库的任何测试夹具」，由维护者决定是否改（skill 在仓库之外，不由本 ADR 修改）。
3. **从用户文件得到的回归用例，只能以人工合成的等价最小表进公开仓库**：手写，列名换成中性名，数值全部重新生成，只保留触发问题所需的结构（布局、表头行、分隔符、缺失模式、文字格、列类型、行数量级）。评审时对照私有原件逐项核对「没有原值被复制」，核对记录留在私有侧。
4. 私有评测只在本机或私有环境运行，**不经任何外部 AI 服务**（已定）；以后要放开须另行征求同意。
5. 评测集的增删与访问范围由维护者决定，Claude 会话只在维护者明确授权下读取。

## 新文案——「待维护者批准」表（均为建议稿，书面语、一句话）

**已批准（2026-12-05，维护者看过真页面，原话「四条文案都按建议，演示我看没啥问题」）**：第 1、2 行，以及下面两处**现有文案的修改**——
①发送窗口副标题 `dialogs:settings.diagnostics.send.sentence`：zh-CN「附报错和日志（可能含脚本打印的内容），不含脚本和数据」→「…，不含脚本和数据内容」；en-US `not your scripts or data` → `not your scripts or the contents of your data`（`sentenceExtras` 不动）；
②`errors:x_single_valued` zh-CN「横轴整列只有一个取值，…」→「横轴只有一个取值，…」（en-US 无「整列」问题，不改）。其余各行仍待批。

| # | 位置 | 建议稿（zh-CN） | 备注 |
|---|---|---|---|
| 1（已批准 2026-12-05） | 数据页入口按钮名（失败态与结果旁，行内文字按钮） | 反馈绘图问题（en-US：Report a plotting problem；画不出时说「这次出图」自相矛盾，新写法两种状态都成立） | 不出现「模型 / 提示词 / 执行器 / 会话」 |
| 2（已批准 2026-12-05） | 发送确认框清单：默认一节的类别名（`kind.detail_data_figure`） | 数据出图的结果摘要（列名、各列的类型与统计、结果状态；不含单元格内容） | 同时写明不含单元格内容 |
| 3 | 清单短名（`short.data_figure`） | 数据出图 | 与 `PRIORITY` 键同源 |
| 4（已批准 2026-12-04） | 勾选项名（`extra.data_files`）；清单短名 `short.data_files` 同 | 数据文件 | 与现有三项并列；清单行 `kind.detail_data_files`：「数据文件（你勾选了；将长期保存，仅用于复现问题与内部测试）」 |
| 4b（已批准 2026-12-04） | 勾选项名（`extra.prepare_log`）；清单短名 `short.prepare_log` 同 | 与 AI 的对话和整理脚本 | 与 4 并列、默认不勾；清单行 `kind.detail_prepare_log`：「与 AI 的对话和整理脚本（你勾选了）」 |
| 4c（**未采用 / 待定**） | 勾选后的风险句（`extraHint.prepare_log`） | 其中可能包含数据内容与你写过的话，脱敏不能保证抹净。 | 维护者未批准这句，二期**没有**加；该项勾上不出说明句 |
| 5（**未采用 / 待定**） | 勾选后的风险句（`extraHint.data_files`） | 文件内容会原样发送，不做任何抹除；请勿勾选含个人信息的数据。 | 维护者未批准这句，二期**没有**加；勾上后显示的是第 6 行 |
| 6（已批准 2026-12-04，**取代建议稿**） | 数据文件用途句（`extraHint.data_files`，勾上才显示在该项下面） | 所附数据文件将由维护者长期保存，仅用于复现问题与内部测试，不会公开，也不会发送给任何 AI 服务；可来信要求删除。 | 保留期限已定为长期私有副本、可来信删除 |
| 7（已批准 2026-12-04，**取代建议稿**） | 文件过大不可选（`dataFilesTooLarge`，显示在禁用的选项旁） | 文件超过 32 MB，无法附上。 | 不带体积数字 |
| 8（**未采用 / 待定**） | 备包后数据文件被移除（总量超预算） | 报告体积超过上限，数据文件未附上。 | 维护者未批准这句，二期**没有**加；实际只用现有的「附加内容太大，这次没能附上。」（不是为数据文件新写的）；「已按优先级截短：数据文件。」那一句对整份移除不贴切，二期后续（维护者 2026-12-04「按推荐」）起不再出现——整份取舍类别的 `truncated` 条目带 `whole: true`，界面不把它列进截短行 |
| 9（已批准 2026-12-04：维护者看过真页面截图后要求「这两句再精简一下。改完之后可以推送」，此为精简稿） | 重新征求同意的增量说明（`reconsentDelta`） | 比上次多了一项：数据出图的结果（文件类型与规模分档、图的类别、是否画成及原因代码）；不含文件名、列名和数据内容。 | 整句替换现有 `ai_fix_session` 那条（见事实核查 1） |
| 10（已批准 2026-12-04，同上） | 匿名统计逐项说明（`sends.data_figure_result`） | 数据出图的结果：文件类型与规模分档、图的类别、是否画成及原因代码；不含文件名、列名和数据内容。 | 与 `telemetryDisclosure` 同源对 |
| 11 | `docs/privacy.md` 英文：数据出图结果记录（Consent version 6） | Data-to-figure results: file type and size bands, the kind of figure, whether it was drawn, and a reason code; never file names, column names or data values. | 与 9 同义；官网同步 |
| 12 | `docs/privacy.md` 英文：诊断包默认一节 | The bundle also contains one section about your last data-to-figure attempt: column names, each column's type and counts, and result codes — no cell values, file names or sheet names. Column names are not removed; avoid sending if they identify people. | 说明列名不抹 |
| 13 | `docs/privacy.md` 英文：数据文件与保留 | A fourth extra, *data file*, attaches the table you used as it is. Reports are deleted from the server after 30 days; a data file you attach may be kept by the maintainers in private storage to reproduce the problem and test data-to-figure, never published or sent to an outside AI service, and deleted on request quoting the report ID. | 与现有「30 days」两条并读，需维护者定保留期限与是否外发 AI |

## 已定事项（维护者 2026-12-04，见「已拍板事项」）

终态发出点为 A + B + C；沿用现有 `Checkbox`；默认内容只限列名、类型、计数、分档、图类图元与闭集码；对话与整理脚本为需另选的第五项；数据文件 ≤ 32 MiB、不做「只附开头」；
数据文件长期私有副本、其余 30 天删除、可来信删除、不发外部 AI 服务；三期能进则进。

## 待维护者定的事项

1. 私有副本的具体存放位置、复核周期；是否改 diag-triage skill（建议补一行「用户附上的数据文件与其片段不得进入公开仓库的任何测试夹具」）。
2. ~~数据文件与「对话和整理脚本」两项是否同时出现在「联系作者」窗口~~ 二期已定：**不出现**——联系作者窗口没有「项目 + 表」上下文，「只附用户正在反馈的那一张表」无从落实。
3. `reconsentDelta` 只写最新一项这一既有行为是否接受（对停在更早版本的用户）。
4. 三期若进 1.0：需当面同意的代理部署与回滚版本记录；若不进，首个小版本的升版合并规则（之后别的线要升版则合成一次）。
5. 新增文案表各行的批准与修改；英文版与官网隐私页的同步时点。
6. 精确行数与体积字节数：一期按维护者「分档」只给分档；若以后要精确值需另定。
7. infra `KNOWN_BUNDLE_FILES` 增行与部署的时点（一期发版前）。

## 不做的事

- 不在**匿名统计**里收列名、路径、文件名、单元格内容、用户与 AI 的文字；事件里没有 dict / list。
- 不在默认内容里放文字样本、预览行、对话记录原文、脚本、读懂数据的解读。
- 不自动上传任何东西：诊断包与数据文件都经「先看再发」、逐次确认；不记住勾选；不自动重试。
- 不改 `POST /v1/reports/init` 的载荷与服务端；不部署服务端。
- 不新增 `data_figure_started` 事件；不为「画不出」猜一个尝试标识（C 只按进程内表标识去重，表标识不外发）；「需要问」不发。
- 不截取半份数据文件，也不做「只附开头 N MiB」；不对数据文件做脱敏（做不到，不假装）。
- 默认一节里不放对话记录、脚本、文字样本、文件名、工作表名、路径、预览行。
- 不把用户文件用于公开仓库的任何夹具；不把用户文件发给外部 AI 提供方做评测（除非另行征得同意）。
- 不改引导的首启顺序与舞台隔离；不从舞台发事件。
- 不单列「轨迹类」文件类型（没有内容判据）；不改 `needs_reconsent` 对已拒绝用户的既有语义。
