# 统一检查与问题定位（2026-08-31，ADR 0030）

> 原文出自 `web/AGENTS.md`「统一检查与问题定位（2026-08-31，ADR 0030）」（2026-09-17 指导文档治理时迁出，正文逐字未改）。
> 这里是这一主题规则的**唯一全文**；`web/AGENTS.md` 只留速查行。改规则改这里，并同步那一行。
> 看护用例（`web/AGENTS.md` 那一行原「看护」格，2026-10-23 迁入；速查表不再列用例，加用例改这里）：`lib/validation.test.ts`、`lib/issueFocus.test.ts`、`lib/issueFix.test.ts`、`lib/problemList.test.ts`、`lib/subplotParts.test.ts`、`store/validationStore.test.ts`、`tests/test_preflight.py`、`hooks/useServerEvents.test.ts`、`store/statusPassive.test.ts`、`components/renderFailureCard.test.tsx`

<!-- agents-route
sheet: web/AGENTS.md
order: 70
改到: `lib/validation.ts`、`store/validationStore.ts`、`lib/issueFocus.ts`、`lib/problemList.ts`、`lib/subplotParts.ts`、导出对话框的摘要、`uiStore` 的 status 主人 / `components/RenderFailureCard` 与 `lib/renderFailureCard` / `store/renderFailureCardStore`
主题: 统一检查与问题定位 → `validation-and-problem-navigation.md`
必守要点: 摘要只由 `summaryFor()` 组装；定位只有 `focusObject()` 一处；图渲染失败只由右下角失败卡说
-->

- 缩略图与 runtime 预览随项目代际及文档载入代次重新取图。整份恢复同一文档后，问题清单立即清空，再按恢复后的所有画布重算。

完整版在 `docs/adr/0030-validation-and-problem-navigation.md`，改动前先读。
**「这份项目有什么问题」只有一条链**：

```text
preflight.runSpec()      规则求值（两份求值器，golden vectors 对齐）
  → lib/validation.ts    接成可定位问题：画布维度、逐条命中、指纹、fixKind
  → store/validationStore.ts  编排：防抖 250ms + 代次、按画布增量、失败不清空
  → components/left/ProblemPanel.tsx  左侧「问题」抽屉（常驻入口 + 角标）
```

* **导出对话框不再跑第二遍求值器**：它消费 `getValidationSummary(scope, extra)`
  与 `rawIssuesFor(canvasId)`（样式检查报告要的聚合投影，**同一次求值的另一份
  投影**）。摘要的组装只有 `lib/validation.summaryFor()` 一份——**按导出目标
  取范围**（`objectId`：按原图导出只算那张图，页面级问题不算；按画布算整张
  画布），报告那份用 `rawIssuesForObject()` 裁同一刀（审计 T33）。**画布摆放类
  规则**（目录里 `placement: true`：`out-of-page` / `outside-margin` / `overlap`，
  判的是对象在画布页面上的摆法）按原图也不算（`appliesToOriginal()`，QA FLAG-B1）；
  **原图范围裁的不是画布那份结果**（2026-10-19）：画布那份的字号乘了画布缩放、位图 PPI 按摆放宽度算，
  而原图导出不带那次缩放（ADR 0028）——160 mm 的图缩到 80 mm 摆着，9 pt 会被说成 4.5 pt 的阻断。
  原图范围是**同一个求值器**对原图口径输入的一次求值：`preflight.buildOriginalSpec()`（页面 = 图幅、
  margin 0、面板铺满、scale 1，与后端 MCP 入口 `spec_from_manifest()` 同口径）→
  `validation.validateOriginal()` → `validationStore.originalValidationFor()`，摘要与报告再经上面
  那一刀（`summaryFor({ objectId })` / `rawIssuesForObject()`）；图幅取 `useOriginalSpec` 那一份
  （摘要与报告的 `page_mm` 同一个数）。对话框只调 store、不自己求值；看护 `lib/validation.test.ts`
  「原图范围检查的是原图那份产物」与 `ExportDialog.test.tsx`「画布上缩小摆放的图」。问题面板仍按画布那份列
  （它说的是「这页上的图」），按原图导出时两边的数可以不同；
  原图范围的报告 `page_mm` = 图幅、`objects` 只有那张图（`buildProofPayload` 的
  `settings.original` 直接交那张图本身）。原图范围的检查**按那张图所在的画布**裁
  （`findFigurePanel()` 的 `canvasId`），它不一定在当前画布上；**规范也从那张画布的绑定
  解析一次**，摘要、导出上下文检查、报告的规范戳、严格核验的 `profile_id` 都认它
  （Codex 评审 #596 P1）——那张画布不是当前画布时规范下拉置灰并说明，不改错画布。**裁完
  `message` / `detail` 要按留下来的那些命中重挑一次**（尺子与 `Sink` 完全一样：
  带排名的取最糟那次，不带排名的第一次说了算）——它们原本属于**全画布**最糟
  那一次，而 `buildProofPayload()` 序列化的正是这两个字段（不是 occurrences）；
  不重挑的话，按原图导出的样式检查报告会把别的面板的测量值记到选中的那张图
  头上（目标自己 7 pt，报告里写成 4 pt）。
  它**不列第二套清单**（ADR 0031 §四）：2026-10-21 起连原来「阻断项逐条列出」的那个例外也去掉了——导出永远可点、不加警告句，
  检查区只有计数芯片与问题面板入口；
  数量摘要是计数芯片（`ui/CountChip`，颜色只在圆点上；点芯片带着这一档与导出目标去问题面板）；其余等级只给数量 + 「查看问题」，
  完整清单、筛选与修复都在左侧问题面板。「定位」与「查看问题」关掉对话框时
  把用户填的东西留在组件里（`parked`），再点导出原样回来。
* **主对话框栈**（`uiStore.dialogStack`，审计 T35）：导出 → 设置 → 论文样式
  是一条前进 / 返回的小流程。任何时刻只显示栈顶；下面的用 `Dialog` 的
  `covered` 藏起来**但不卸载**（状态、滚动、触发按钮都在，Radix 把焦点还给
  那颗按钮）。从导出深链进设置**不先关导出**；设置「应用到当前图」带着选中的
  样式 id 打开样式对话框（`stylesPresetId`），也不关设置。
* **`ready` / `failed` 不许压扁成「没问题」**：`total === 0` 单独看不足以说
  「检查通过」。打开导出对话框时**当场同步跑一遍**，就是为了不让那 250ms 防抖
  窗口里说出一句假话。**查完且 0 条时也不说「检查通过」**（2026-10-19）：导出对话框的结论行
  （`data-export-check-ok`）说「按「规范名」未发现问题 · 范围」，下面一行小字说覆盖到哪
  （`data-export-check-coverage`：仅检查可识别的文字、线条与版面）——
  「没查出」不等于「合规」，规范名的取法与问题面板的证据句（`NoneEvidence`）同一做法。
* **逐条命中**（`PreflightOccurrence`）是 TS 侧的展开层，**不进跨语言合同**：
  golden vectors 比的仍是聚合投影。看护用例盯着两者一致（命中的 objectId /
  gid 并起来必须与聚合项逐字相等）。每条命中带着自己那次的 `worse`（量化排名，
  没法比大小的规则不带）——上一条的「裁完重挑」靠它，两处不许各排一套序。
  命中对象**只在 `Sink.record` 里造一次**（新增与顶掉旧条目共用同一个字面量）：
  各写一份的话，下一个新增的字段只会被加进其中一条。
* **定位只有 `lib/issueFocus.focusObject()` 一处**：切画布 → 切工作流模式 →
  选中 → 视口 → 高亮 → Inspector → 属性字段，失败回**闭集原因**
  （`canvas_missing` / `object_deleted` / `not_editable` / `document_not_loaded`），
  绝不静默不动。属性字段的落点是 `data-prop`（稳定机器标识），**不是
  aria-label**——那是本地化文案，换语言就选不中。**落点要认主人**（2026-10-23 用户反馈）：锚点自己的
  `data-gid` 或外层图内属性页的 `data-inspector-gid` 必须等于目标 gid（画布对象 = 不属于任何图内元素）——
  同名字段到处都有，从图例跳到图例标题时旧页还挂着，按第一个匹配取会落到上一个元素的「字号」上，新页挂上后
  焦点又被「内容」框抢走。找不到就把请求挂在 `uiStore.fieldLocate`、逐帧重试（≤30 帧）：字段收在「更多」/
  摘要行里时属性页据此打开那一折（`inspector/useLocateReveal`，收起的折不挂控件）；落到了那一行亮一下
  （`[data-locate-flash]`，sel 内环 + 淡底，与画布同一个 `--animate-attention`），画布上那一下闪在问题带 gid 时
  描**那个图内元素**（`IssueOverlay.IssueElementHighlight`，与悬停轮廓同一份换算），不是整张图；两处都亮
  `HIGHLIGHT_MS`（2700）。同时放一段**舞台灯**（`canvas/IssueSpotlight`，2026-10-23 用户提出）：参照 iMessage「聚光灯」——一道光柱从离目标最近的画布角斜射过来，画布整体暗下去、轻微失焦，目标落在一层光圈里（外缘一圈很淡的光晕），整段一秒；只有一层暗幕，光圈与光柱是同一张遮罩里的受光区（暗幕变薄，不叠白），不画描边（动效开着时高亮框只当光圈锚点、不可见）；光圈读覆盖层里那个高亮框的屏幕外接框（不另算几何，视口平移中每帧跟着），挂在选框覆盖层之下，reduced motion 下不放。看护 `lib/issueFocus.test.ts`、`components/inspector/locateField.test.tsx`、`canvas/issueSpotlight.test.tsx`。
* **规则组头说一次要求**（2026-10-31 UI 审计 C4）：同组每条的要求相同（`validationText.sharedTarget()`）时，组头写「标题 → 要求」，对象行尾随格只留当前值；要求因对象而异（或没有要求）时每行各写「当前 → 要求」。每组默认最多露 3 行（`PREVIEW_ROWS`），其余收成「还有 N 个」。组头等级记号：要改 / 留意 = 实心圆（danger / warn），建议 / 无法核验 = 灰空心方块。
* **普通界面不出现 gid / 对象 id**：措辞唯一实现 `lib/validationText.ts`，
  主语取 manifest 的 `label`（过 `engineLabel()`），精确名词只在每行收起的
  「技术详情」里。它是**点一行**弹出的 popover（`data-issue-tech`，落在行右侧；2026-12-21 Desk 定，取代行尾的 ⓘ 按钮，所有档与展开后的子问题行一样）：
  行主按钮就是 Popover 的 trigger，点击 = 画布定位选中 + 弹出详情（不把焦点搬进浮层，点别处 / Esc 收起，点另一行换成那一行的；定位晚几帧把焦点放进属性页字段不算「点别处」——打开后用户还没按键 / 点按时层外焦点不收起；2026-10-07 设计审计 §9.4：此前在行下展开，逐行扫视时每行涨约 20px）；尾随格静止时
  画「当前 → 要求」（`data-issue-values`），指到 / 聚焦 / 是当前行时**同一格**换成「修复」——
  **悬停只改透明度，绝不改 display，行高与列宽永不随悬停变**（`problemPanel.test` 钉着）。
  吸顶组头、游标条与页脚的底色读 `LeftPanel` 按模式设的 `--drawer-bg`（停靠 = bg、覆盖式 = surface），不写死白底。
* **`safe_auto` 的三条判据**：目标值唯一、**修完真的能过**（目标是能通过的最小 0.5 档；
  绝对下限 2026-10-26 起含等号，ADR 0029 §6b）、不动科研数据（色图 / 裁剪 / 重排一律不自动）。
  落地经 `store/issueFixActions.ts` → `documentStore.commit`，一个修复一个事务、
  一批一个批事务；**批量只在当前画布**（撤销栈按画布换入换出）。
* **修复按「修的是谁」分两路，一类对象只有一个计划器（ADR 0080）**：
  **面板内部**（`lib/issueFix.fixRoute() === 'engine'`）的计划、真实渲染与裁决全在
  后端 `/api/engine/specfix`（`engine/specfix.py`）——前端**不算面板的计划**，只把
  此刻的全量列表 + `panelScale()` + 这份规范 + 点名的 `(规则, gid)` 发过去，后端
  回 `ok: true` 才把它回的**整张列表**一次 commit；不通过 / 出错 / 等待期间文档
  被改过（override 列表或 `loadSeq` 对不上）一律**文档零改动**，原因走闭集
  `FixFailureReason`。成功体里下游要读的每个字段都在 `api.engineSpecfix` 验形状，不对就抛；抛的、
  以及后端说 `replay_required` / `worker_retired`（事务里有一次渲染不干净、worker 已作废）的，
  没提交时一律按此刻的列表重放 worker。**native 图（`tavotto run`）不修**：`isNativePanelIssue`
  （判据与面板角标同源：`runtimeAssetStore.profile`，未知按 safe）为真的问题照常列出，修复按钮
  不可用、悬停一句说明，不发请求；后端的 `specfix_native_unsupported` 同样收成 `native_unsupported`、不重放。
  渲染报 `unrestored > 0` 的 native 图由 `renderStore.inconsistent` → `nativePanelState` 标成
  `'inconsistent'`（角标，与 offline 同一套）。**画布层**（标注字号、页宽）仍在 `lib/issueFix.planFix()`。
  可修规则集 `ENGINE_FIX_RULES` ↔ `specfix.FIXABLE_RULES` 是严格同源对。
  摘要条「全部修复 N」的集合唯一出处 `batchable()`（**不含建议档**；一支 / 一组的「修复 N」
  是点名那一堆，带 `includeSuggestions`）；计数与执行是同一个集合。**一个动词**：只有
  修复（单条安全修）/ 修复…（要选）/ 修复 N（批量）三种说法（2026-10-07 审计 §9.4，此前八种）。修复在跑时
  `uiStore.fixing` 把所有修复入口置灰（同一时刻只跑一轮，第二轮回 `busy`）。修复结果
  是非被动 toast，后台渲染通知以 `{ passive: true }` 发、顶不掉它（`uiStore.statusPassive`）。
  错误 toast 不自动消失，所以它可以带**主人**（`setStatus(…, { owner })`，`project.error` 挂 `projectErrorOwner(pj)` 之类）。
  **图渲染失败不再是胶囊**（2026-12，用户：「这个弹窗都显示不全」、修复入口还要先选中图再开属性栏）：SSE 的 `render.failed`
  只收掉文件级「构建中」，失败本身由窗口右下角的 **`components/RenderFailureCard`** 说；`render.done` 在没有失败提示可替换时什么都不说
  （冷启动不再挂顶栏「正在构建…」胶囊，进度在左栏「正在准备图表」）。卡是**渲染态与文档的一份投影**（`lib/renderFailureCard.collectFailureGroups`：画布上还有面板指着
  一个落成 `error` 的变体就在），不是一条要被「撤掉」的通知——渲染成功 / 图被删 / 切项目（渲染态与文档一起换）它自己没了，
  没有主人也没有第二份账。唯一的本地状态在 `store/renderFailureCardStore`：`dismissed`（原因组 key → 关掉那刻的失败发生序号
  `PanelRender.failSeq`，之后同一次失败不重弹、重新失败序号变大才再弹）与 `dialogGroup`；`clear()` 在 `resetForNewProject` 里调（项目代际）。
  分组：缺包按包名合并（两张图都缺 openpyxl = 一张卡、写明几张），其余按「错误码 + 原因句」；不同原因只露最新一张、旁边写「还有 N 项」。
  不出卡：`artifact_source_unavailable`（有自己那句采用失败说明）与 `artifact.backgroundVisibilityRequired`（是一次选择）。
  **主按钮按失败类型给，不要求先选中图 / 开属性栏**：缺一个包且能一键装 =「一键修复」→ `RepairEnvironmentDialog`（「准备环境」同一个标题与外壳，
  正文就是属性栏那张 `DependencyRepairCard`——披露、授权 `planMatchesDisclosure`、进度、取消、重试都是它的；**点一次就开始**：
  对话框里的修复卡带 `autoStart`，起点齐了替用户点它的主按钮（失败卡上那下就是他的点击），失败卡自己**不调 `installNow`**；
  要先让用户看一眼的不替点——预读还在查、已有计划 / 进度 / 失败回执、要先下载私有 Python、被钉住的解释器；每次挂载至多一次，
  store 里已有进度时重开不再起第二次，ADR 0019）；跑前依赖准备（缺好几个包）=「一键修复」→ 把联合计划交回 `DependencyPrepareDialog`；
  脚本自己报错（非环境类、非脚本文件不在、非运行目录 / 数据 / 依赖准备）=「交给 AI 修复」，次按钮「重试渲染」（同一原因的每张图都重排），**不再有「查看详情」**
  （选中图就能看到）：`store/failureAiFix.startFailureAiFix`——准备会话里已有这个脚本的失败运行且给出 `ai_fix` / `connect_ai` 就直接 `aiFixStore.request`
  （同准备卡那颗按钮）；没有就用现成的「打开并运行」`open(scriptTarget, { show: true, run: true })` 按现有运行配置跑一次（`armIfReady` 的守卫照旧：要用户先答的事、
  沿用参数、要装组件都停在准备卡上），**这一次新尝试**以失败且给出 AI 出口收场才自动接 `request`（同意 / 隐私 / 可用条件都在 `request` 里，一步不跳）；
  成功 = 重试这些失败的渲染（卡自己没了）；别的出路（缺包 / 运行目录 / 数据）、取消、换项目、改参数重开、另起一次尝试都丢掉接续，每次点击至多接一次
  （记号 = 项目代 + 条目键 + 会话号 + 尝试号）；打开并运行带来的「跑完自动进入编辑」在这里关掉。看护 `store/failureAiFix.test.ts`。
  「先选运行目录」/「找不到数据」= 属性栏错误块同一颗按钮（同一份载荷、`envStore.requestWorkdirConfirmation` / `requestMissingInput`）；
  没有脚本可跑的失败（运行时图等）=「重试渲染」，「查看详情」为次按钮；要换渲染环境 / 脚本文件不在（出口在属性栏）=「查看详情」
  → `issueFocus.focusObject`（选中那张图并打开右侧）。始终有「复制详情」。
  卡说全了（主按钮是「交给 AI 修复」或「重试渲染」，且没有换运行目录之类的出口）时属性栏不再重复同一句（`useFailureCardCovers`）；
  卡被关掉、被反馈卡顶掉时属性栏照旧显示。失败后左栏与属性栏不说「需要渲染一次」「等待引擎渲染」。
  位置与反馈卡同一套（`fixed bottom-4 right-4 z-drawer w-80`），让位顺序 **反馈卡 > 失败卡 > 动画卡**（`store/feedbackCorner.failureCardShowing`），
  模态对话框开着时不画（状态不丢）；读屏仍是 assertive（`data-render-failure-live`，每次新失败播一遍）。看护 `components/renderFailureCard.test.tsx`。
  **切项目撤旧项目的 toast**：`resetForNewProject` 按主人前缀撤 `project.error:` / `export.result`
  （`clearStatusOwnedByPrefix`）——撤销事件按 pj 过滤、新项目收不到旧项目的，不撤就一直指着旧项目的文件。`project.error`
  挂 `projectErrorOwner(pj)`，同项目后台刷新恢复（`registry.changed` / `assets.changed`）时撤。带 `action` 的 toast（`setStatus` 的
  `action: { label, run }`，通知轨上的「查看」）不自己消失，其余语气规则不变。看护：`store/projectSwitchToasts.test.ts`、`hooks/useServerEvents.test.ts`。
  **toast 的语气**（`uiStore.StatusTone`，2026-10-07 审计 P0）：`info`（缺省，Info 图标）/ `progress`
  （进行中，转圈）/ `done`（做成了，✓）/ `error`。只有 `error` 改变行为（常驻、assertive），其余三档只换
  图标；**每个调用点都显式给出语气**（做成了 `done`、正在… `progress`、中性 / 没做成 `info`、出错 `error`），
  不靠缺省——缺省是 `info`，忘写就会把「已撤销 / 已复制」悄悄从 ✓ 变成 ⓘ（Codex #821 P2）。不许让「正在构建…」打勾。
  看护 `web/src/store/statusTone.test.ts`（源码扫描：无 tone 的 `setStatus` 调用即红）、`web/src/hooks/useServerEvents.test.ts`、
  `web/src/store/statusPassive.test.ts`、`web/src/store/renderStore.test.ts`。
* **就绪度不混进问题清单**：面板底部只放一条通往接入状态的链接。
* **面板的呈现层在 `lib/problemList.ts`（2026-09-06，审计 T09）**，纯函数，
  不跑第二遍求值器：① 范围「当前图 / 整个文档」——当前图 = 快速编辑的
  `activePanelId` → 图内编辑的 `elementPanelId` → 选中的面板，`uiStore.problemScope`
  为 `null` 时有当前图就看它；范围是抽屉标题行里的一枚胶囊（「当前图 13 ▾」，菜单里两档各带自己的数，
  没有当前图时那一档灰掉并说原因；2026-10-07 审计 §9.4：范围页签 / 总数 / 比例条三层头删掉），
  判据同一份（`useProblemScope`）；轨道上**不挂数字**（2026-09-28 起）：有**阻断项**时图标上一颗 danger 色小点
  （`data-rail-blocking`，只为阻断亮），可达名与气泡说「问题 · N 项阻断（共 M）」（它是入口）；轨钮图标是
  `ListChecks`（检查清单，不与警告同形）。② 按 ruleCode 聚合，组头说标题 + 等级 +
  受影响对象数，行里只说「谁、现在多少、要多少」；叶子行仍带
  `data-issue-row[data-issue-rule][data-issue-object]`。③ 逐项游标
  `uiStore.problemCursor`：定位后清单**留在原地**（`enterElementEdit(id, { leftTab:
  'keep' })`，元素树不顶掉左栏），当前行 `aria-current` + 选中底与 600（`listRowClass` 的选中态，**不画左竖条**）
  + 尾随格常亮出「修复」，底部上一项 / 下一项（**F8 / ⇧F8 同一个动作**，一支走完接着走下一支；焦点在输入框 / 对话框里时按 `yieldsCanvasShortcuts` 让位，Codex #832）；那条修好消失后
  「下一项」指向**顶上来的那条**，不跳回开头。指着一行时画布上那个对象描一道悬停轮廓（`uiStore.issueHover` →
  `canvas/IssueOverlay`；问题带 gid 时描**那个图内元素**，换算与图内编辑的 `ElementBoxes` 同一套：
  `useDisplayedExactManifest` + `geomTarget` + `panelFullRect`，再套面板内容的显示变换 `lib/panelTransform.panelTransformSvg(panelContentTransform())`——先翻转、再旋转，与 `PanelView` 的 CSS 同一份权威，只转不翻会在翻转过的图上描到镜像位置；解不出来才退回整张图，Codex #832；看护 `canvas/issueHoverDisplay.test.tsx`：真实 PanelView + OverlaySvg + ProblemPanel，130%，翻转 / 翻转 + 旋转逐一比对）——行 / 卡片只经 `problemTree.useIssueHover()` 写它（指针进出与键盘焦点 / 失焦都算，分桶钮与对象行同一条路，Codex #832），撤一律**比对后再清**
  （`releaseIssueHover`：对象身份即主人，被别的行顶掉的不动）；行被修好 / 筛掉 / 换文档卸载时不发
  pointerleave / blur，卸载时再撤一次，不靠面板卸载那一道（Codex #832）；「⋯」里可打开**画布等级标记**（`uiStore.problemPins`：每张有问题的图右上角外侧一枚（屏幕空间：按 `visualBounds` 的外接框放、整组不随对象旋转，项数永远正着，Codex #832；让开 ne 缩放手柄；底色与项数字色成对取 `canvas/issuePinColors.PIN_COLORS`，`tokenContrast.test` 逐对量 ≥4.5:1——warn 用 `warn-content` 底，锚点 #b07400 衬白字只有 3.9:1，Codex #832），
  点它 = `openProblemAt`）。摘要条（32px）只有等级开关（`ui/CountChip`：颜色只在 6px 圆点上，数字与文字是中性墨色）与一颗 ghost 动作「全部修复 N」（不是填色主按钮，UI 2.0 第二轮 03）；
  正在重新检查时标题行一段 shimmer（`validationStore.queued`，延迟 300ms 才出），首检是静态骨架，「未发现问题」
  带证据（按哪套规范、查了几张图、`validationStore.checkedAt`——「刚刚 / N 分钟前」由证据自己按整分钟走表刷新，不等别的重渲染，Codex #832；规范按**每张装着图的画布各自的绑定**说，与
  `collectCanvases()` 同一份判据——几张画布绑了不同规范时说「按 N 套规范（A、B）」，不拿当前画布那一套冒充全部，Codex #832）。
* **分桶层（2026-09-28 卡片层，2026-10-07 设计审计 §9.4 改成就地展开的披露树）**：面板先是分桶，
  **就地展开**才是上面 ② 的逐组清单（不再整页钻入）：图 32 → 子图 28 → 规则 28 → 对象 28，全部建在
  `listRowClass` 上，每行一个 88px 尾随格（静止是值 / 项数，热了同一格换「修复 N」）。分桶默认收着、拆成子图的
  图头默认开着；展开一支 = 写下 `problemDrill`（直达与定位写的也是它，那一支强制开着、游标在它里面走）。
  两种切法、同一份 `shown`，分桶全在 `lib/problemList.ts`（纯函数）：
  「按图」`bucketsByFigure()`——一张组图按**子图簇**拆（`subject.part`，判据唯一在
  `lib/subplotParts.ts`：宿主认引擎的 `follow_gids`，否则色条轴认色条的 `host_gid`，
  不按几何猜；名字取图里写着的「(a)」，没有就引擎的「子图 N」；只有一个簇的图不拆）；
  「按类别」`bucketsByCategory()`——类别是规则目录的 `category` 字段（目录里每条都得写，
  没登记的 code 落 `other`，不按名字猜）。卡片里装的、点进去列的、卡片「修复 N」修的
  是同一个集合（`drillIssues()` → `batchable(…, { includeSuggestions: true })`，点名
  一支与一组的「修复 N」同口径）。「无法核验」不进分桶，在树底只占一行（虚线圆）。点进哪张
  卡片是 `uiStore.problemDrill`，「正在处理」的游标是 `problemCursor`，两者**与写下它们时的
  现场一起存**（`problemContext` = `problemContextKey()`：排版 `loadSeq` / 生效范围与当前图 /
  切法）。读的一方（`useScopedProblems`）现场对不上就当作回到总览、没有游标——换项目、换
  当前图不需要谁记得来清，面板被卸载时也成立；写的一方一律带上**定位之后**现取的现场
  （`lib/problemContext.problemContextNow()`）。面板挂着时看到现场换了会再把记着的那份丢掉，
  免得换回原来那张图时已经离开的卡片复活。用户显式换范围 / 换切法 / 收起那一支也退回总览。
  **等级筛选不在现场里**：在一支里筛是正常用法（那一支被筛空就暂时不画，人不被踢回总览，取消筛选它带着
  展开态回来）；整个范围被筛空说「当前筛选下没有问题」，与「修完了」分开。直达（`openProblemAt`）自己点开那条问题所在的卡片、落游标（每落一次游标——直达 / 标记 / 定位 / F8——它所在的规则组若被用户折着就当场打开，之后用户仍可再折；挂出来之后把当前行 `scrollIntoView({ block: 'nearest' })` 一次，只滚不抢焦点，普通重渲染不滚，Codex #832），面板里没有
  「看到游标在卡片外就钻进去」的第二套机制。分桶节点的机器标识照旧：`li[data-problem-card=<kind>]` 的**第一个
  子元素是展开钮**，`data-problem-card-key`（`drillKey()`）/ `-rules` / `-objects` / `-count`；新手教程按
  `drillKeysOf(issue)` 找「那条问题所在的那一支」（`> button:first-child`）。
  按图看、清单里只有一张拆不出子图的图时跳过卡片层（只有一张卡，多点一下什么也没多看到；
  判据 `singleDrill()`，面板与直达共用）。卡片缩略图走 `/api/render` 时按共享退避表重取
  （`lib/imgRetry`），真取不到才退回图标。
* **分级呈现 + 条目行（2026-12-09，检查面板第 1 期，视觉规格 `ux-review-1.0-v3.1/appendix-C`；取代上面「规则组头 / 分桶层 / 吸顶组头」的呈现）**：只改呈现、不改判据与同源对。`problemList.tierOf`：`error` →「需要处理」；`warn` + `suggestion` →「建议」；`not_verifiable` →「无法自动检查」。
  面板自上而下：「检查依据」一行（`BasisGroup`，不装卡、平铺在卡片上方；点按 = 期刊选择器，显示的是 `resolveCheckSpec` 解出的检查依据：绑了规范 / 期刊写它的名字，从未绑过写「通用可读性」，`lab-publication-v1` 的界面名是「严格检查」）→「需要处理 N」组外小标题（6px 红点是面板里唯一的彩色；右侧「全部修复」= `batchable()`、不含建议档）+ 一张卡片 → 一组两行摘要「建议」「无法自动检查」（`SummaryTierRow`，就地展开；没有「需要处理」时 `NeedsNone` 是这张卡的第一行）+ 脚注。
  **一行 = 一条规则在一张图（或一个子图）上的问题组**（`problemList.itemsOf` → `IssueItem`，键 `分级|规则|图|子图`，`ProblemCards.IssueItemRow`）：48px 高，左 28px 所在图缩略图，右两行字——行标题（13/18）与「图名 子图 · 当前值 → 要求」（11/15，末尾省略，全文在可达名 / title）；悬停 / 聚焦 / 当前项时右侧出「修复」（`Button size=sm variant=secondary`，静止时只是不画、仍在 Tab 顺序里）；当前项 `bg-selected` + 600（走 `listRowClass`，不写 `font-semibold`）。只有一个对象的行，行本身就是定位（`[data-issue-row]`）；多个对象的行点按 = 就地展开，对象层仍是原有的 `IssueRow`（缩进一级、「显示其余 N 项」照旧）。「按图 / 按类别」只改条目的排列次序，不再有图头 / 子图 / 类别分桶层。
  点名的单位因此是条目行：`ProblemDrill = { kind: 'item', key } | { kind: 'tier', key: 'suggest' | 'unverifiable' }`（`drillKey` = `item:<键>` / `tier:*`；`drillOf(issue)` 给它所在的行；游标在该行的清单里走，F8 按「需要处理的各行 → 建议的各行」走，无法核验不在里面）。`tier:*` 只表示摘要行的开合：「建议」记进 `inspectorPrefs.foldOpen['problems:suggest']`（跨会话、默认收起），「无法自动检查」归现场；F8 / 直达落进「建议」里的一行时那一段被撑开。机器标识：`li[data-problem-card="item|tier"][data-problem-card-key]`，条目行另有 `data-issue-group`（规则码）/ `-rules` / `-objects` / `-count`，第二行文字 `data-problem-item-meta`。范围胶囊的数字只计「需要处理」；等级筛选芯片已移除，`uiStore.problemFilter` 保留，但导出对话框的计数芯片不再设置它（面板里没有可见的清除入口）：芯片经 `openProblems` 只把「建议」一段展开，阻断项始终在最上面。轨道红点规则不变（只为 `error` 亮）。
  **「已通过」一行（第 2 期）**：与「建议」「无法自动检查」同在一组摘要里（`SummaryTierRow tier="passed"`，`ProblemDrill = { kind: 'tier', key: 'passed' }`，开合归现场、默认收起），数字是**图数**。口径是 `problemList.passedFigures`：范围内（与清单同一档范围）、没被隐藏、**各档都没有问题**的面板；展开是只读的图清单（`PassedRows`，缩略图 + 图名中间省略，多画布时行尾带画布名，`data-problem-passed-item=<对象 id>`）。刻意只说「查过哪几张图」：`preflight.runSpec` 只回问题、不回「查了哪些项」，要列已通过的检查名得先扩求值器的返回（同源对），在那之前不编检查项的名字与数字。**口径经用户 2026-12-12 当面认可（「甲」）：1.0 列图、不列检查项名；要列检查项名须另行扩求值器返回（同源对），单独再议。**这一轮没出结果 / 失败时不给这一行；全部通过的空状态下方也保留它；只有它时不出脚注。分组卡片读 `LeftPanel` 给的 `DrawerModeContext`（`data-drawer-mode`）：停靠 `raised`、覆盖 `subtle`。多画布时页面级行（不论落在哪一档）第二行带画布名（`整张画布 · <画布名>`，`ProblemCards.IssueItemRow`）。看护 `components/left/problemTiers.test.tsx`、`problemPanel.test.tsx`、`lib/problemList.test.ts`。
* 看护：`lib/validation.test.ts` / `lib/validationText.test.ts` /
  `lib/issueFocus.test.ts` / `lib/issueFix.test.ts` / `lib/problemList.test.ts` / `lib/subplotParts.test.ts` /
  `store/validationStore.test.ts` / `components/left/problemPanel.test.tsx` / `canvas/issueOverlay.test.tsx`；
  Python 侧 `tests/test_preflight.py` 的跨语言同源一条。

## 速查表原要点（2026-09-25 迁入，#608）

`web/AGENTS.md` 那一行的「必守要点」从这天起只留索引（Codex 自动拼接的 32 KiB 上限，#608）。
下面是当时写在那一格、而本文上面没有逐字出现的要点，原文照搬、一字未改；
它们与上文同等有效，改规则时一并改这里。

- 摘要只由 `summaryFor()` 组装、按导出目标取范围并重挑 message
- `ready` / `failed` 不压成「没问题」
- 定位只有 `focusObject()` 一处、失败回闭集原因
- 字段落点 `data-prop`
- `safe_auto` 三条判据
