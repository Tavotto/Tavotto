# ADR 0124：一次运行意图——用户明确「打开并运行」之后，后端把首次执行之前的准备连续推进，然后执行恰一次

日期：2026-10-13 · 状态：**Accepted**（兼容性改造 P05b；证据 E13–E16、EX13；验收 AC-12 / 13 / 14 / 21 / 22）
相关：[0116 准备会话是 GUI 入口](0116-preparation-session-as-gui-entry.md)（本 ADR **有意修订**它 §一 的「任何入口都不在答完之后自动认领 `run`」）、
[0115 依赖授权绑定实际影响](0115-dependency-authorization-binds-impact.md)、[0061 联合依赖准备](0061-joint-dependency-preparation.md)、
[0122 声明依赖是安装根](0122-declared-dependencies-are-install-roots.md)；规则全文 `docs/rules/backend/preparation-and-receipts.md`「运行意图（P05b）」

## 问题

ADR 0116 把「准备」与「执行」拆成两次用户确认：依赖装好、目录回答完、环境选定之后，会话只**重新检查**并停在 `ready_to_run`，
要用户再点一次 Run（E13 实测：安装 `done` → 异步重核 → 同会话修订 +1、`attempts=0`、`launches=0`）。这个边界在「被动浏览 / 刷新 / SSE 重放
绝不执行」上是对的，但对一个用户**已经明确说了「打开并运行」**的意图是多余的摩擦：他批准了范围内的安装、回答了目录，还要再找一遍 Run。

反过来，不能靠「前端收到 done 就替用户点一下」解决：那让 GET / 刷新 / 组件挂载 / 事件重放都可能制造一次执行，且多标签、重复 done 会多跑（EX13：
先写外部计数再缺包的脚本，任何「准备好之后再来一遍」都会把计数变成 2）。

## 决策

### 一、持续意图是什么，绑定什么

**运行意图**（`prepsession.RunIntent`）是会话里一份**有界、单次、可核验**的记录。它绑定：项目、会话、脚本、运行配置引用（`run_config`，argv 原文不在其中）、
`config_revision`、一份 typed 的安装授权合同（`InstallGrant`）、墙钟截止与步数预算。内存里、随会话；应用重启即消失——**不猜、不重跑**（沿用 0116 §四）。
意图只推进**用户代码第一次执行之前**的步骤，执行被认领即用尽（`launched`）；不是「任意异常后的整段自动重跑」。

### 二、谁能创建

只有后端生成的动作 `run_when_ready`（「打开并运行」）被**用户明确认领**。认领必须回显 `impact_digest`——它是授权合同
（`InstallGrant.contract()`：只进 Tavotto 自己的受管环境且原子回滚、只装项目自己声明算出的联合计划、不改用户自己的环境、不丢 / 不改账上别的作用域的包、不含未核实的
用户指定包、数量上限、整个意图至多一次安装）的摘要，缺失 400 `preparation_impact_unconfirmed`，对不上 409 `preparation_impact_changed`，零副作用。
合同本身摆在动作的 `impact.run_intent` 里，边界只有 `InstallGrant` 一处定义。**GET、刷新、SSE 重放、组件挂载、收到 `done`、`recheck` 都不创建意图**；
`recheck` / 安装终局只会**推进已有的**意图。授权不是对每次安装的预签：每次具体安装仍走 `prepare_dependencies` 的老检查（现算影响摘要与动作回显一致、
失效核对），意图只是在合同范围内代用户做那次原本要点的认领。

### 三、预期变化 vs 外部变化（修订）

意图期间 `config_revision` 变化，只有两类来源被批准，其余一律是外部变化、**撤销意图**（`revoked`）：

* 本意图批准并认领的安装**终局 `done`** → 重新检查带来的环境 / 依赖结论变化（`dep_done_pending`）；
* 本意图正在等的**用户回答**被答了（工作目录 / 环境选择）→ 对应分量变化；依赖在那之前没被评估过时，评估出结论本身也是预期。

判据是纯函数 `classify_transition(old, new, stale, dep_done)`：比较两份计划的指纹分量与脚本字节修订。脚本字节变了（`source_changed`）、解释器被换（`external_change`）、
授权 / 数据绑定 / 改指表变了、已评估过的依赖结论变了，都不沿用旧快照。`run` 认领仍照常核 `preparation.stale_reason`。前端不能伪造影响：影响摘要永远是后端现算的。

### 四、状态机、预算、取消

`active → launched | cancelled | revoked | transferred`，后四者是吸收态（后到的 ready / done / recheck 复活不了）。每步只在会话锁内：
`_advance_locked` 依次判 墙钟预算（`RUN_INTENT_TTL_S`）→ 修订一致 → 有在途尝试则等 → 失效 / 外部变化 → 已有执行或运行时缺包则撤销（`already_executed`）→
走不通的检查项撤销（`blocked`）→ 依赖要授权：核合同（`grant_exceeded:*`）、已装过一次则 `no_progress` / `impact_expanded`，范围内才认领 `prepare_dependencies` →
还有要用户答的（目录 / 环境）或判不出（`unknown` 不当通过）则等 → 全部满足才认领 `run`。步数上限 `RUN_INTENT_MAX_STEPS=2`（一次安装 + 一次执行），**没有进展不循环**：
安装 `done` 后同一份影响还在 = `no_progress`；安装失败 / 取消 = 撤销，不自己重装。重复点击 / 重复 `done` / 多标签：动作是幂等认领，`run` 的认领与意图用尽在同一把会话锁里，恰一次。
**取消**（`cancel` 动作，意图 active 时一直可用）先撤销意图再退役自己拥有的工作。手点 `run` 也用尽意图（同一会话里不能既手动跑一次又被自动再跑）。

### 五、argv 改变 target_key：未执行意图的受控转移

同一脚本不同 argv 是不同会话（0116 / T03）。`run_when_ready` 可带 `transfer_from=<旧会话 id>`：在**新旧两个会话的锁**（按 session_id 排序取）内原子地——旧意图 → `transferred`（预算沿用、血统记下）、
旧会话**未认领**的 `run` / `prepare_dependencies` / `run_when_ready` 动作当场退役，新会话建意图。已认领的 session / claim / attempt / receipt / provider 事实一概保留（「退役」是撤销执行资格，
不是删除历史或遗弃 provider；进行中的安装继续，新会话认领同一份影响时 `joined`）。旧意图不是 `active`、已认领任何执行、或正在执行（`already_claimed` / `no_active_intent`）→ 409
`preparation_run_intent_not_transferable`，零副作用，**不为「换了参数」悄悄再跑**。不带 `transfer_from` 而同项目同脚本另一份运行配置已有 active 意图 → 409
`preparation_run_intent_conflict`（并存会让合计多跑一次，不合并不同 argv 身份）。旧 Run 认领与 argv 提交并发：两者在旧会话锁上串行，要么旧先 `launched`（转移被拒）要么转移先
（旧动作 id 已退役），合计恰一次；旧安装 `done` 之后不会重启旧目标（旧意图已是吸收态）。

### 六、运行时输入与已执行后的缺包

意图**不**创建第二次执行：脚本停在 `input()` 上时，报告 `awaiting_runtime_input` 复用同一个 inputbroker `Pending`（0099），与意图无关。执行已经发生之后才发现缺包
（EX13）仍是 0116 的合同——`needs_dependencies` + 补齐后的**新一次尝试**要用户另行点；意图已 `launched`，不会因补齐而复活（真实外部计数夹具钉住：计数不变成 2）。

> **被 [0127](0127-execution-policy-and-unified-retry-guard.md) 修订（2026-10-14）**：「恰一次」指意图名下的**首次执行**。safe 尝试以 `safe_file_operation_blocked` 收场且策略允许时，同一会话可再有至多一次 native 回退尝试；它不计入 `RUN_INTENT_MAX_STEPS`，记在 `intent.attempts`；缺包（EX13）从不触发回退。

## 后果

* 0116 §一 的「任何入口都不在答完之后自动认领 `run`」改为：**没有有效意图的入口仍不**；有效意图只放行用户代码首次执行之前的前置推进。
* 新错误码：`preparation_run_intent_conflict` / `preparation_run_intent_not_transferable`；新动作 `run_when_ready`；报告新增 `intent`。
* 界面的「打开并运行」入口与 argv 换了时的 `transfer_from` 接线已由 V2 PR4（[0127](0127-execution-policy-and-unified-retry-guard.md)）完成：素材库 ▶、接入中心、引导卡「打开并运行」`open(..., { run: true })` 在检查后代用户认领报告里的
  `run_when_ready`（回显授权摘要，只有这条路径；没有有效意图的入口仍不认领）；旧会话里意图仍 `active` 时带 `transfer_from`；完成后恰好一张图时自动进入编辑。
* 未做（剩余项）：桌面 / Windows 真机；意图的跨重启持久化（有意不做）。

## 修订（2026-12-10）：后端自动换用环境，以及批量认领

起因：体验报告 v3.1 第 4、1 条（维护者 2026-12-09 裁决：第 4 条「同意」，第 1 条「甲：欢迎态 + 批量生成」）。两件事共用本 ADR，所以放在同一节。

### 七、后端自动换用环境（第 4 条）

**问题。** 原环境不可用时，后端自己改用内置环境（ADR 0079 / 0107 / 0114 §六，Tavotto 内部动作）。这发生在「检查」与「认领」之间时，`preparation.stale_reason` 报 `environment_changed`，`run_when_ready` 认领 409；用户依次看到「设置变了，要重新检查」→「可以运行了（已自动换好）」→「要先安装缺少的组件」三张卡，才走到执行。§三 只批准两类预期变化，后端自己的换环境落在「外部变化」里，意图被撤销。

**条件（`preparation.environment_auto_replaced(plan)`，纯读，永不抛）。** 计划里的解释器与此刻解析出的不是同一个，**并且**全部成立才算「完全由后端自动采用造成」：

1. 计划那一刻的环境不是用户选的：`environment.adoption.decided_by ∈ {auto, default}`（`user` / `locked` 不算；缺这个事实 = 认不出，按外部变化）；
2. 此刻不被环境变量 `TAVOTTO_WORKER_PYTHON` / 设置里的全局解释器压着（`SOURCE_ENV` / `SOURCE_CONFIGURED`）；
3. 项目的记住记录不是用户确认过的（`consent != confirmed`）；
4. 此刻确实解析得出一个解释器（解析不出来是别的问题，不是「换了一个」）。

任何一条不成立 = 外部变化，**行为与修订前逐字相同**（意图撤销、409 `environment_changed`）。「用户手动选过环境、该环境被删」因此仍是外部变化。Conda 环境原地变了、叠加环境（ROOT）换了、环境换代这类「解释器路径没变」的变化也不在内（条件的第一句只比解释器本身）。

**记账。** `preparation.stale_reason` 的返回值与执行线程里「就地吸收」认的 `STALE_ENVIRONMENT` 不动；会话在**记失效理由时**细分（`prepsession._stale_mark`）：满足上面条件的记成新理由 `environment_auto_replaced`（加入 `preparation.STALE_REASONS` 与 `_STALE_MESSAGES`，也是 409 `preparation_plan_stale` 的 `params.reason`、报告 `outcome.reason`）。它进 `prepsession._INTERNAL_STALE`，`classify_transition` 对它放行 `_ENV_PARTS | _DEP_PARTS`（解释器 / 环境代 / 依赖结论随之变是预期；授权、数据绑定、运行配置、脚本字节仍不许变）。§三 的预期来源由两类变三类：本意图批准的安装终局、本意图等的用户回答、**后端自动换用环境**。

**三处行为。**

1. **意图期间**（`advance`）：发现环境被自动换了，不撤销；在会话锁外重新检查一次（`check(force=True)`，规划有解释器体检的副作用面），预期变化让意图跟着前进，再推进一步。一个意图里至多 `RUN_INTENT_MAX_ENV_REPLANS = 1` 次，再来一次说明环境在抖：撤销，理由 `environment_replaced_again`。重新检查不计 `RUN_INTENT_MAX_STEPS`（不是安装也不是执行），安装合同（`InstallGrant`：只进受管环境、只装项目声明的联合计划、至多一次安装）一字不改——换了环境之后缺包照旧走「授权范围内的一次安装」，超出合同照旧撤销。用户答目录期间发生的换用（没人标过失效，只是重新检查时解释器变了）同一规则（`_follow_intent`）。
2. **认领 `run_when_ready` 时**（`SessionService.act`）：用户明确点了「打开并运行」，不该为后端的内部动作再多点两次。认领遇到 `environment_auto_replaced` 时，后端替他重新检查一次，再用**用户当初回显的同一份授权摘要**认领新一版的 `run_when_ready`；摘要对不上（合同变了）、或动作不是 `run_when_ready`，原样 409 + `reason=environment_auto_replaced`，**不替用户确认任何他没看过的东西**。至多重试一次。
3. **手点 `run` / 安装认领**：不替用户静默重试（安装的影响摘要随环境变，必须让他再确认），409 带 `reason=environment_auto_replaced`；界面（后续 PR）据此静默发 `recheck`（不创建意图、不执行），不再出现「设置变了」那张卡。

**可撤销。** 本修订不新增任何写入：自动换用写的仍是 ADR 0114 已有的项目「记住的解释器」记录（Tavotto 自己的数据目录），从不动用户自己的环境；换掉的那条记录原因仍在报告 `environment.replaced`。用户随时可以在环境选择里选回去——那是「用户明确的决定」（`decided_by=user`），此后任何环境变化都是外部变化。运行意图本身随时可 `cancel`。

**事实的形状与去向。** 会话报告新增顶层键 `environment_auto_replaced`（与 `environment` 并列；没发生过 = `null`）：

```json
{ "count": 1, "revision": 3, "continued": true }
```

`count`：这个会话里发生过几次；`revision`：最近一次发生时的配置修订；`continued`：运行意图是不是随之继续（没有意图 = `false`）。**不带路径、不带原因文字**（原因在 `environment.replaced.reason`，那是已有事实）。去向：**只到本地前端**，供界面不再把它说成「设置变了」。不进匿名统计（`activityTelemetry` 是白名单映射，本修订不加映射）、不进诊断包（诊断包读的是 `fix_journeys` 的结局码，不读会话报告）。唯一的外溢是失效理由码 `environment_auto_replaced` 作为 `STALE_REASONS` 闭集成员，与其余失效理由同样出现在任务诊断的 `error.reason` 里（闭集码，不含路径与名称）。

**不做的。** 不改 `_stale_reason` 的判据与返回值（执行线程的就地吸收照旧）；不在意图之外静默执行；不为「自动换用」放宽安装合同；不把用户选的 / 全局锁定的环境变化当自动换用。

### 八、批量认领（第 1 条）

**场景。** 欢迎态里一次点击「全部添加到画布」，对清单里的每个未生成的脚本各自「打开并运行」。§二 的「用户逐个明确认领」没有批量先例。

**语义。** 批量认领 = **一次明确点击，对清单中每个脚本各认领一次 `run_when_ready`**，不是一个新的、更大的意图：

* 每个脚本各有自己的会话（`target_key` 不同）、自己的 `RunIntent`、自己的 `InstallGrant`（≤16 包、至多一次安装）、自己的步数与墙钟预算；一个意图的失败、撤销、等回答都**不牵连**别的意图。
* 每次认领**仍回显** `impact_digest`（授权合同的摘要，对所有脚本是同一份常量；合同本身也在每个动作的 `impact.run_intent` 里，界面在欢迎态点击处就地展示同一份摘要）。回显不放宽、不省略；对不上照旧 409。
* 「一次点击授权多次安装」的扩大面被三道界限卡住：每个意图至多一次安装；安装只进 Tavotto 自己的受管环境（不动用户的环境）；同一影响摘要的安装由 `deprepair` 合并为同一个作业（`joined`，不重复装）。批量的总量由**批次大小上限**与**同项目活动意图数上限**（见下）约束。
* 需要用户回答的项（目录、环境选择、超出合同的安装、确认原样运行）**不被批量自动处理**：该意图停在 `active` + `waiting_on`（报告 `intent.waiting_on` 已有），其余意图照常推进；界面据此在状态行汇总「需要处理」，不弹卡片。意图等回答的墙钟预算（`RUN_INTENT_TTL_S`）照旧，到点撤销。
* 失败**不卡住**：某个意图 `revoked` / 脚本失败 / 缺包，只影响它自己的会话；后端没有「批」这个对象，没有需要清理的批级状态。

**后端是否需要新接口。** 不需要新的认领路径：现有的「建会话 + 认领 `run_when_ready`」逐个调用即可（本修订已有用例钉住：同项目多个会话各自认领一次、各自恰执行一次；一个等回答的不挡别人，`tests/test_preparation_run_intent.py`）。**需要新增的只有服务端界限**（已实现，`prepsession.RUN_INTENT_MAX_ACTIVE_PER_PROJECT`）：

1. **同项目同时活动的意图数上限** `RUN_INTENT_MAX_ACTIVE_PER_PROJECT = 32`：再认领 → 409 `preparation_run_intent_limit`（零副作用，`params` = `{executed: false, limit, active}`；已认领的不受影响；意图终局、取消、过期即释放名额；`transfer_from` 转移不增加活动数，不受此限）。批量大小因此在服务端有界，不靠前端自觉；超出的脚本由界面按「以及另外 N 个」显示、分批或让用户用「选择要添加的图…」。
2. **并发上限**仍在前端队列（并发 2，对齐 ADR 0159 的自适应 worker 池上限）；服务端的执行并发由 `pool` 的上限与排队决定，不新增。
3. 状态汇总（「正在生成 N 张图…」「已添加 M 张，K 张未能生成」）来自前端对各会话报告的聚合，**不新增后端汇总接口**；每条意图的 `status` / `reason` / `waiting_on` 已足够。

**与其他合同的关系。** ADR 0013 §6（打开项目零执行）不变：欢迎态本身不触发任何运行，只有点击才认领；§二「GET、刷新、SSE 重放、组件挂载都不创建意图」不变；`run_when_ready` 的创建仍只来自用户的明确点击，批量只是一次点击里的 N 次，每次各自带回显。1.0 登记见 `docs/1.0-release-readiness.md` §1.8。

### 后果（本修订）

* 新失效理由 `environment_auto_replaced`；新意图撤销理由 `environment_replaced_again`；新报告键 `environment_auto_replaced`；`preparation.environment_auto_replaced(plan)`。看护：`tests/test_preparation_env_auto_replaced.py`、`tests/test_preparation_run_intent.py`（批量与外部变化对照）。
* 已做（欢迎态与批量队列，体验报告 v3.1 第 1 条）：`web/src/store/batchPrepareStore.ts`（并发 2、逐个认领、409 `preparation_run_intent_limit` 放回队列、需要回答的归「需要处理」不弹卡、落地只放进发起时的画布）、`lib/welcomeItems.ts`、`canvas/EmptyPickCards.tsx`；`PrepEntry.batch` 让批量条目不抢聚焦、不走「卡片展开且聚焦才自动进入编辑」。沿用 `armIfReady` 的闸：要先答的事 / 要装的组件 / 沿用的参数 / 缺必填参数的脚本不代认领（欢迎态点击处不另展示授权摘要，后端每次认领仍回显 `impact_digest`）。
* 未做：前端合并单卡、静默 `recheck`；第 3 条脚本出错卡不在本修订。
