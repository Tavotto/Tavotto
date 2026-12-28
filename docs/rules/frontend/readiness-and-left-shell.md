# 接入状态与左侧外壳（2026-08-29，Prompt 08）

> 原文出自 `web/AGENTS.md`「接入状态与左侧外壳（2026-08-29，Prompt 08）」（2026-09-17 指导文档治理时迁出，正文逐字未改）。
> 这里是这一主题规则的**唯一全文**；`web/AGENTS.md` 只留速查行。改规则改这里，并同步那一行。
> 看护用例（`web/AGENTS.md` 那一行原「看护」格，2026-10-23 迁入；速查表不再列用例，加用例改这里）：`store/projectReadinessStore.test.ts`、`store/projectScanStore.test.ts`、`RegistryDialog.test.tsx`、`topBarAnchors.test.tsx`、`WorkdirConfirmDialog.test.tsx`、`WorkdirRow.test.tsx`、`DependencyPrepareDialog.test.tsx`、`store/envAdvice.test.ts`、`notificationRail.test.tsx`、`canvas/drawerViewportResize.test.tsx`、`store/uiStore.test.ts`、`components/left/elementTreeRerender.test.tsx`、`components/left/workspaceList.test.tsx`、`store/projectSwitchSerial.test.ts`、`lib/importOrigin.test.ts`、`lib/importOrigin.structure.test.ts`、`components/ImportOriginDialog.test.tsx`、`tests/test_import_origin_ui_facts.py`、`components/left/stylePanel.test.tsx`、`lib/stylePresets.test.ts`、`store/styleBinding.test.ts`、`inspector/colorScalePanels.test.tsx`
> `web/AGENTS.md`「改到」压缩前原文（2026-10-23）：`lib/readinessText.ts`、`store/projectReadinessStore.ts`、`store/projectScanStore.ts`、`PreparationCard` / `projectPreparationStore`、`RegistryDialog`、左栏偏好、左栏样式面板 `components/left/StylePanel.tsx` / `store/styleBinding.ts` / `store/styleWork.ts` / `lib/stylePanelModel.ts`、`ElementTree` 的行、`WorkdirConfirmDialog` / `WorkdirRow`、`envStore.setWorkdirMode`、`DependencyPrepareDialog` / `depRepairStore.prepare` / `adoptUserEnvironment`、`envStore.checkEnvironment` / `adoptCandidate`、`lib/userEnvironmentText.ts`、通知轨「已改用你的环境」、`lib/importOrigin.ts` / `ImportOriginDialog` / `OriginDetails` / `depRepairStore.openOrigin·bindOrigin·confirmOrigin`
> `web/AGENTS.md`「必守要点」压缩前原文（2026-10-24，与正文同等有效）：句子只有 `statusLabel()` / `reasonText()`；界面不执行动作、冲突不预选；元素归属只读声明；自动让位绝不写回偏好；来源未定的 import 前端零解析，确认页标「未经核实」

<!-- agents-route
sheet: web/AGENTS.md
order: 240
改到: `lib/readinessText.ts`、项目接入 / 扫描 / 准备 store、左栏（偏好、样式面板、`ElementTree`）、工作目录与依赖准备对话框、`lib/importOrigin.ts`（完整清单见细则）
主题: 接入状态与左侧外壳 → `readiness-and-left-shell.md`
必守要点: 句子只有 `statusLabel()` / `reasonText()`；界面不执行动作；自动让位绝不写回偏好；来源未定的 import 前端零解析
-->

「这张图能不能编辑」的**事实**只有后端 `engine/readiness.py` 一个出处
（六个 status + 十个 reason code 的闭集，ADR 0027）。前端只翻译不判断——
界面里**一个 `!!script` 的状态分支都没有**。

- **句子与「待关联脚本」（旧称「待连接」）只有一份实现**：`lib/readinessText.ts` 的 `statusLabel()`
  （读 `status`）、`reasonText()`（读 **`reason_code`**，不读 `status`），
  以及 `PENDING_STATUSES` / `pendingCount(summary)` / `allEditable(summary)`
  ——顶栏的项目锚点（`TopBar.ProjectStatusPill`，2026-10 设计审计第二轮起取代工作面板里的那条横幅）与接入中心顶部说的是同一个数，
  各展开写一遍的话，多一个状态时总有一处会漏掉。`allEditable` 那一档两处表现不同但**判据同一个**：项目锚点不出现
  （`bannerReport` 回 null），接入中心把四个计数换成一句「N 张图都可以编辑」
  （审计 T10：正常项目不该长得像故障排查页）。这一档里**可编辑的图不再逐张
  重复同一句解释**（那句话对每一张一模一样），第一层也只留「添加到画布」——
  「重新试运行」是排障动作，与改绑一起收在技术详情里。四个出口共用它：
  素材卡角标、素材说明条、接入中心每一行、属性栏那条提示。按状态查句子会让
  只读项目里的用户一直等一个永远不来的结果（`auto_linkable` 有四个 code，
  一个是"马上就好"、三个是"不做点什么永远不会好"）。
- **持有者只有 `store/projectReadinessStore.ts`**：并发纪律取 `assetStore` 的这几条
  （请求序号挡旧响应、发请求那一刻的 pj 挡串项目、同批合并、`force` 另起一次、
  失败保留上一次成功那份；`assetStore` 的全文在 `asset-library.md`，它另有项目代际）；**fingerprint 没变时连报告
  对象的引用都不换**。刷新挂在 `liveSync.refreshAssetsAndSync()` 一处，
  与素材清单同一批事件、同一个 `force` 语义。
- **开关只有 `uiStore.registryOpen`**（`RegistryDialog` 的文件名与导出名保留）。
  就绪度 store 只管 `focusId`；`focusPanel(fileId)` 是 17/18 复用的入口。
  关闭后的焦点归位归 `ui/Dialog`，**别再记第二份**。
  正文 `ReadinessBody` 按**项目代际（`scriptRunStore.epoch`）× 打开代际（每次关 → 开 +1）**重挂：开着换项目、或关掉后
  Radix Presence 留着同一份正文放退场动画（data-state=closed，到 `animationend`）时换项目 / 重新打开，上一份的注册表视图、
  试运行结果（runtime 描述符与「添加到画布」）、待重跑的门都不带过来，视图重取；在飞的试运行 / 重取回来时项目代际已变就
  不落地（#831 Codex P1 + 维护者复审）。测试用 `getComputedStyle` 按 data-state 报动画名来模拟退场，生产动画不改。
- **「没测量」三档不许压扁**：`conflicts` 的 `null`、`project.registry_valid`
  的 `null`、`PanelInfo.capability` 的 `undefined`。第三档的界面表现是
  **什么都不显示**——补成 `layout_only` 就是替后端撒谎。
- **界面不执行动作**：试运行走 `/api/registry/probe`（只由用户点出来，点之前
  先说「Tavotto 将运行这个脚本」）、手工关联走 `PUT /api/registry`（键是
  **`ReadinessPanel.stem`**，不是文件名）、重扫走 `/api/registry/scan`；
  每次成功之后只调一次统一刷新，不手拼状态。冲突**一个候选都不预选**。
- **每件事只说一遍**（2026-12-25 用户：「还是很丑」后重做）：不另摆顶部总计，组标题自己带数；「重新扫描」管整个窗口，画在标题行右端、
  不放进任何一组；「需试运行」的行不再画状态记号，文件名下面直接是「点下去会发生什么」那一句；「可编辑」组里已有「添加到画布」的图，
  同脚本、同图名、**不带参数**的试运行结果不再重复一颗按钮（磁盘图不冻结参数，带 `run_config` 的结果照常给；没有图文件的 show-only 照常给）。看护：`RegistryDialog.test.tsx`。
- **图不删，只「在 Finder 中显示」**（用户反馈 2026-10-24：脚本删了、图还在，接入状态里没有出口）：
  `source_missing` 那一档的主按钮是它（重扫扫多少次都还是这一档，重扫留在标题行），其余状态收在 ⋯ 里，不另加说明行；
  走 `lib/desktop.revealProjectFile` → 壳的 `reveal_export`（目录 + 纯文件名，只 reveal 不 open，不加 ACL）。
  删不删由用户在文件管理器里做，删掉后 watcher → 统一刷新，那一行自己消失。只在桌面壳且素材清单里有这一项时摆出，
  浏览器模式回落到重扫；失败把完整路径说出口。看护：`RegistryDialog.test.tsx` 那组「脚本删了、图还在」。
- **`role="option"` 里不许再嵌可 Tab 的控件**：状态角标是 `<span>`，
  「查看接入状态」那个真按钮住在 listbox 外面的说明条里。
- **侧栏的「偏好」与「此刻开着没开」是两件事**（`uiStore` 的模块级
  `prefOpen`）：互斥断点的自动让位、窄屏开机的裁剪只改后者，**绝不写回
  本机偏好**。写反了的表现是"把窗口拖窄一次，常驻左栏就再也回不来了"，
  而用户从没关过它。判据只求值一次（`autoShowProperties` 的 `assetsYield`），
  写状态与写偏好共用它。
- **左轨 6 项 + 设置，「大纲」是画布 + 图层一棵树，「图内」仍是独立抽屉**（2026-10 界面审计 A3 / A2，用户验收后裁定）：
  `LeftTab` 是 `workspace | assets | outline | elements | style | problems`（旧本机偏好里的 `canvases | layers` 在 `readPersisted` 落到 `outline`）。
  `OutlineTree` = 画布（顶层，当前画布展开）→ `LayerTree embedded`（图与标注）；图内元素树不挂进大纲，进图内编辑时宽屏自动打开「图内」页签
  （`finishElementEntry`）。`data-tree="layers"` / `data-layer` / `data-el` 钩子不变，画布行是 `data-canvas-row`；选中同步靠它们读写同一份
  `selectionStore`，大纲不记第二份。项目接入状态不占左轨，也不在素材抽屉里放横栏（用户裁定去掉）：入口是「更多 › 文件 › 项目接入状态」与命令面板。
  入口收敛（A2）：时间线只在右栏页签（顶栏时钟钮、排版菜单项删，⇧⌘H 与命令面板不动）；画布设置只在右栏「画布」页签；更多菜单不再放「论文样式…」
  （命令面板 `styles` 保留；设置 ›「样式」页保留）；导出对话框的规范行不再有「编辑」；设置 › 帮助与诊断的「发送问题反馈」打开它自己的确认框
  （只有它有源文件 / 崩溃报告 / 损坏会话三个勾选框；2026-11-04 用户反馈改回），诊断发送关着而联系作者开着时才退回顶栏联系作者对话框；
  联系作者开着时设置里不再单列企业微信行（在那个对话框里）；教程胶囊（`useTutorialChipVisible`）在时更多菜单不放教程项。看护 `components/left/outlineTree.test.tsx`、
  `e2e/narrow-window-layout.spec.ts`。
- **钉住是三态，属性栏 < 1280 默认是覆盖层**（2026-10 UI 审计 B4 / G1）：`leftPinned` / `rightPinned` 是
  `boolean | null`，`null` = 用户没表过态；判据只有 `uiStore` 的 `isLeftPinned`（仅 wide 成立，未表态 ≥1280 默认固定）/
  `isRightPinned`（未表态仅 wide 固定）/ `isRightOverlay`（narrow 一律是；medium 只在没固定时是）——设置页开关、面板头图钉、
  `autoShowProperties` / `autoHideProperties`、开机裁剪、`App` 的 `overlay` 都读它们，不各算一遍。显式值（含旧 blob 里
  不等于旧默认的值）永远优先；v3 迁移只把 blob 里等于旧默认的 `rightPinned:true` 当「没表过态」，`leftPinned:false` 不动
  （分不出是不是亲手关的，宁可只让新装享受新默认）。覆盖层属性栏开机不开、选中即出现、取消选择即收回，不挤占画布；
  遮罩（`data-scrim`）与左抽屉的覆盖仍只在 narrow。窗口 < `RAIL_ICON_ONLY`（1180）左轨只留图标（可达名与气泡仍是 `rail.<id>`）。
  素材抽屉（未固定、挑完即让位）在**指针还在抽屉里**时不收（`autoShowProperties({ holdAssets })`；互斥断点整个推迟），
  指针离开后 `useSelectionRouting` 补一次让位。看护 `store/layoutPinning.test.ts`、`hooks/useSelectionRouting.test.tsx`、
  `e2e/narrow-window-layout.spec.ts`。
- **首开的那一次确认（U03，ADR 0057 §三）**：渲染以 `workdir_confirmation_required` 回来时
  它不是错误块，是缺一个决定——`renderStore` 把 `EngineError.confirmation` 交给
  `envStore.requestWorkdirConfirmation`，`WorkdirConfirmDialog`（md，三档是可选的 `Card`，推荐项是 ok 的 `Badge`，写出文件的后果是
  一行警示 `Notice` + 「详情」气泡，主按钮「在这里运行」，2026-10-07 设计审计 §10.2）渲染三档（项目根 / 脚本目录 /
  继续沙盒）与各档找得到的文件；**推荐项只在后端 `recommended` 有值时预选，歧义时不预选**
  （机器不裁决，界面只翻译）；「运行」= `setWorkdirMode(mode, { confirmed: true })`（一次 PATCH，
  不再弹第二层确认框，成功后 `retryEnvironmentFailures` 把这批面板重排）；「稍后」只关框，载荷
  留在 `PanelRender.confirmation`，错误块的 `WorkdirChooseButton` 能再打开；同一时刻只开一份；
  换项目 `resetProject` 清掉。设置里 `WorkdirRow` 是同一份决定的三档 `Segmented`（切到两个真实目录
  各自确认一次，切回沙盒不确认；老服务端只报两档时第三档不摆）。**三档与选项的文案键写成字面量**
  （`OPTION_LABEL` / `MODE_LABEL` 表），模板拼出来的键死键门禁看不见。MCP 那一面是同一份决定：
  `tavotto_open_figure(workdir=…)`。**运行时引导（#1254，ADR 0084 §三）**：沙盒里 glob / listdir / exists / C++ 读取器落空、
  同一个相对目标在脚本目录里找得到时，错误体带 `workdir_hint`（与确认框同形，**不是** `confirmation`、码不变）；
  `EngineError.workdirHint` → `PanelRender.workdirHint` → 错误块，素材库走 `run.error.workdir_hint`（`WorkdirHintRecovery`），
  **不论错误码**都给既有的 `WorkdirChooseButton`（同一个确认框，不新造组件和文案）；`WORKDIR_CODES` 的老行为不变。
  **成功但图是空的**：成功渲染 / 试运行带 `workdir_hint` 时 `lib/workdirHintNotice.noticeWorkdirHint` 往通知轨挂一条胶囊（`uiStore.setStatus`，
  一句话 + 「选择运行目录…」；owner 前缀 `workdir.hint:`，换项目撤掉）——不是横条；同面板同证据只提醒一次，`decided` 后不提醒，之后不再带 hint 就撤。
  **准备卡片（默认主流程）**：报告里有 `requirements[kind=workdir_hint]` 且已跑过（`outcome.kind !== 'pending'`）时，`SessionCard` 的 slot 多一个
  `WorkdirChooseButton`（同一个确认框、同一套按 `decided` / `source` 选句的逻辑），不改一句话与主按钮。
  看护 `components/workdirHint.test.tsx`、`store/workdirHintSuccess.test.tsx`、`components/PreparationCard.test.tsx`。
- **跑前的那一次授权（U04，ADR 0061 §六）**：渲染以 `dependency_preparation_required` 回来时同样不是
  错误块，是缺一次授权——`renderStore` 把 `EngineError.dependencyPreparation`（整份联合计划 + 可选目标）
  交给 `depRepairStore.requestPreparation`（动态 import，避免 store 环），`DependencyPrepareDialog` 列出
  要装的包（项目声明的完整形态，不翻译）、认不出的 import、只作约束的条数与两档目标（Tavotto 隔离环境
  默认；项目 venv 只在它就是此刻选中的解释器时出现，文案说清会改用户环境）；「准备并继续」= `prepare(target)`
  先绑定计划（`POST /api/engine/dependencies/plan`）再只发 `plan_id`（`/prepare`），进度经同一条 SSE
  `engine.dependency`（`flow: 'joint'`）按 state 换文案、装完 `retryEnvironmentFailures` 重排并关框——
  **只认自己发起的那条**（`depRepairStore.onProgress` 按 `plan_id` 与本地的 `plan` / `jointPlan` / `progress` 比对：
  这条 SSE 不带项目判别、广播给每个订阅者，别的标签页 / 项目的计划装完不能收掉这里的框、不能把这里的渲染重排，
  Codex #470 P2）；
  blocked 的计划把 `joint.blocked` 的理由摆出来、不装；「不准备，直接运行」= `POST /api/engine/dependencies/skip`
  （这道门一直问到有答案——授权或明确跳过），载荷留在 `PanelRender.dependencyPreparation`，错误块的
  `DependencyPrepareButton` 能再打开；同一时刻只开一份；换了项目的旧载荷不弹。素材库试运行撞上同一道门时经
  `scriptRunStore.handOffProbeGate` 交同一份载荷、准备成功后重跑那一行（全文在 `asset-library.md`）。**目标与状态的文案键写成
  字面量**（`TARGET_LABEL` / `STATE_TEXT` / `BLOCKED_TEXT` 表）。MCP 那一面是同一份决定：
  `tavotto_open_figure(prepare_dependencies=…)`。
  **完整 PNG 的编辑准入**同样交出工作目录 / 依赖准备 / 缺数据的结构化载荷；准入发生在加入渲染态之前，
  不把未采用的 PNG 标成待重建。作答经 `retryEnvironmentFailures`（数据改指经 `restaleProjectRenders`）接回显式编辑意图，
  重新校验所选源字节才提交 FRAME / guard 与进入编辑。改指只交接它自己造成的那次渲染作废；等待期间先发生的
  换项目 / 渲染代际、选择或工作区变化、文档或历史变化仍不接回。真实 `pointAtData` 响应与同代 SSE 只恢复一次。
  看护 `store/artifactEntry.test.ts`「selected PNG environment gates」、`e2e/guarded-png-activation.spec.ts`。
  **用户自己的环境（ADR 0079）**：载荷的 `user_environments` 里装齐的排在安装目标前面、同一组单选，
  后端排第一的预选；「改用这个环境」= `depRepairStore.adoptUserEnvironment(id, script)`（只交 id，不认路径），
  成功关框 + `retryEnvironmentFailures`；没装齐的收在 `ui/Details` 里只说还缺什么（不可选）；一个都没装齐
  才说「没有装齐的环境」（老后端没有这个字段时不说）。环境名只有一份实现 `lib/userEnvironmentText.ts`
  （来源 → 文案键的字面量表）。后端在门里**已经自动改用**时不弹框，SSE `engine.environment_adopted`
  进 `envStore.adoptedEnvironment`，通知轨（与「刚为编辑加入本文档」同一档）说一句并给「改回」=
  `revertAdoptedEnvironment()`（`setProjectPython(null)` → 后端 `remember_default`，所有在用的面板
  `markStale`，不只是失败的）。**ADR 0114 §六（2026-10-06）起默认的检测模式下这条 SSE 又会发**（准备 / 运行时
  自动检测采用了能跑的那一个）；确认模式（`TAVOTTO_ENV_ADOPTION=confirm`）下不发：候选里没检查过的（`checked === false`，`ok` / `satisfies` 为 null，
  含 `project_venv` 来源）单列成「还没检查」的单选，选中后主按钮是「检查并使用」，仍是同一个 `adoptUserEnvironment`
  ——后端现场体检、装齐才采用，不冒充装齐也不冒充没装齐；「没有装齐的环境」那句只在没有未检查的候选时才说。
- **环境建议（ADR 0114）**：`project.recommendation` / `project.consent` 是后端 `envadvice.recommend()` 的原样投影，
  `envStore` 只保存与转发（`checkEnvironment` = 明确的检查动作、`adoptCandidate` = 在建议上点「使用」，带候选 id 与看到建议那一刻
  的环境代 `expected_generation`），**不自写「能不能跑」的判据**；`EngineEnvironmentCard` 的 `EnvironmentAdviceRow` 只在
  `decision.needs_decision` 时问一句 + 一个主按钮，全局解释器压着（`locked_by`）时只说原因不给按钮。看护
  `store/envAdvice.test.ts`、`components/EngineEnvironmentCard.test.tsx`、`e2e/environment-advice.spec.ts`。
- **来源未定的 import（Import Origin PR6，ADR 0114 / 0115）**：联合计划里没有可信安装名的 import 在界面上有五种展示态——已就绪 / 发现更合适的环境 /
  可以自动修复 / 需要确认 / 尚无法确定——**全部由后端事实派生**（`plan.origins[]`、`checks_of.dependencies.detail.origins`、覆盖度 `detail`、
  进度终态 `dist_reasons`），前端没有一行解析逻辑（`lib/importOrigin.structure.test.ts` 钉着：没有名单 / 映射 / 对 import 名的切分与正则）。
  五种名字只是已有状态的命名（`originViewOfCard` / `originViewOfOffer`，落在 `data-origin-view`）：准备卡新增 `origin_confirm`（`checks_of` 的
  `confirmable > 0`，主按钮「确认包名」）与 `origin_unknown`（有来源事实、没有预填，主按钮是报告里的运行，改口「仍然运行」）两态，**有来源事实的
  `ready_to_run` 不再说「可以运行了」**；每个态默认只露**一句话 + 至多一个主按钮**，每个原因码 / 覆盖度码 / 核验原因码的人话（`prep.origin.*`，闭集三张字面量表）
  只进默认折叠的「详情」。
  **确认包名**（`ImportOriginDialog`，`depRepairStore.openOrigin / bindOrigin / confirmOrigin`）：输入框**只给**后端带了 `suggested_distribution` 的条目
  （初始值 = 预填，原样；别的来源未定的 import 后端会以 `dependency_install_not_allowed` 拒收，所以只在详情里解释）；主按钮「核对包名」=
  `createJointDependencyPlan({ script, user_specified })`，一次授权（所有输入框一份计划一个摘要），不逐包弹窗；**确认页那一句必须说清「用户指定、
  未经可信来源核实」**（读 `plan.impact.user_specified[].trust`，读不到披露就置灰不让继续），「确认并安装」把**这份计划自己的** `impact_digest`
  原样交给 `/prepare`；`package_requirement_invalid` / `dependency_install_not_allowed` 各一句人话。草稿 / 绑定的计划 / 载荷都是项目代际内的状态：
  `clear()`（换项目）、关框、新载荷都丢；绑定回来时已换项目的响应整个丢弃（`projectEpoch` + `busy` 单飞，没有第二套判据）。
  看护 `lib/importOrigin.test.ts`、`lib/importOrigin.structure.test.ts`、`components/ImportOriginDialog.test.tsx`、`components/PreparationCard.test.tsx`（五态矩阵）、
  `components/DependencyPrepareDialog.test.tsx`（unknown 区读 `origins`、备选提示、核验失败）、`tests/test_import_origin_ui_facts.py`。
- **首次构建的进度只在左栏「图内」抽屉说一次（界面精简提案 4）**：判据 `renderStore.isFirstBuild`（冷启动或还在准备环境），文件级 `building` 表是唯一来源；
  `components/left/BuildProgressList`（每张图一行：转圈 + 图名 + 「停止」= `stopBuildOf`，下面一行「运行详情」按需展开阶段与用时，句子只来自 `useRenderProgress`）；
  「图内」轨钮上一颗 accent 小点（`data-rail-building`，不挤页面）。画布角标、属性栏、顶栏胶囊对首次构建一律不说；热路径普通重画仍走原角标。
  停止后图面角标「已停止 · 重新运行」是重试入口；失败只由右下角失败卡说并带重试。看护 `components/left/buildProgressList.test.tsx`。
- **元素树的行只在自己显示的东西变了时重画（2026-09-24，松手卡顿剖析）**：
  `ElementTree` 的 `ElementRow` / `ClusterRow` 是 `React.memo`，props 全是这一行显示与
  交互实际用到的值（`gid` / `label` / `role` / 行名 `name` / `canHide` / `readonly` /
  `hidden` / `locked` / `depth` / `selected` / `tabbable` / `expanded`、面板 id）加上树级
  稳定回调（`useCallback`，行调用时带上自己的 key / gid / 当前展开态）。**不收整个
  `panel`**（每次 commit 都是新引用，拖一下松手 58 行全重画）、**也不收 `el`**（新图到达时
  manifest 每个元素都是新对象）；隐藏的判据照旧是「该 gid 有 `visible=false` 的 override
  或 `isElementHidden(el)`」，在树里按 gid 查表算好再传。比较用 React 默认的逐 prop 浅比较、
  不写自定义比较函数：行里要用到 el 上的新东西就只能先加成一个 prop，「漏比一个字段 =
  改了不刷新」在结构上不会发生。行内文案跟着语言走，每行各自 `useTranslation`。
  数据系列行首的小样（真实颜色 / 线型 / 标记，维护者 2026-12-28）照此办理：`SeriesSwatch.seriesSwatchKey`
  把它序列化成字符串 prop `swatch`，说不出颜色的系列与其余角色仍画 `roleIcon`；看护 `inspector/SeriesSwatch.test.tsx`。看护：
  `components/left/elementTreeRerender.test.tsx`（A1 无关提交零重画 / A2 新 manifest 零重画、
  单行 label 或行名变只重画那一行 / A3 selected·tabbable·hidden·locked·expanded 各自只重画
  那一行并显示新状态；观测点是 `<li>` 上 React 记的 props 对象，读不到直接抛）。
- **元素树与图层树是 ARIA 树（2026-10-07 设计审计 §10.3）**：`role="tree"`，每行 `aria-level` / `aria-posinset` /
  `aria-setsize`；每行一份 `ui/RowMenu`（⋯ / 右键 / ⇧F10，行有焦点时 ⋯ 进 Tab 顺序；开菜单不改选区）。元素行的 ⌫ / Delete
  与画布一样只隐藏、不反向显示，所以菜单只在「隐藏」上标 ⌫，「恢复显示」不标（Codex #832）。图层行的键位：
  Enter = 只选这一个（主操作，此前是改名）· F2 改名 · ⌥↑↓ 改层级 · Esc 清选区（这一下就此为止：拦下、不再冒到窗口级去退图内编辑，Codex #832）；拖放落点是 `dropLineClass`。元素树的
  「只看这一支」是搜索行里的一枚 chip（`data-element-isolate`，× 退出），不再是一条横幅；`ElementTree` 有 `chrome`
  （`drawer` 缺省 / `bare`：别处借用时搜索行自己留边，playground 侧栏用它）。
- 元素树顶层里没有上级、又已隐藏的元素（Origin 图页自带的 `$(v)` 占位）排在最后；别的层级保持引擎次序，隐藏不挪位置。
- **元素树的父级只有 `roles/hierarchy.structuralParent` 一份（ADR 0102）**：先认 manifest 的显式
  `parent_gid`（指向的元素或组确实在），再按 gid 路径回退；组（`Manifest.groups`）挂在整张图下。
  组是**真实节点**（可选中、进面包屑，选中 = 成员一起平移 / 缩放），抽屉是**视图容器**（不可选中、
  不进面包屑、不参与几何）；组下不加抽屉。抽屉按元素**是什么**分（`clusterOf(el)`：色条轴与
  图例同进「图例与色条」），与它挂在谁下面无关。面包屑走 `ancestorsOf` 的真实祖先链，色条轴
  那一级不单列。选中组时属性区是组页（`inspector/GroupPage.tsx` 的 `PanelElementPage` 分流）。
  手动色条缺显式宿主时保持顶层；属性页消费 `owner_status=undeclared` 显示「归属未确定」与
  保留 cax 的可执行 `ax` 关联方式，不由颜色关系推父级（#792）。
  看护：`components/left/elementTreeGroups.test.tsx`、`inspector/groupInspector.test.tsx`、
  `roles/hierarchy.test.ts`、`inspector/colorScalePanels.test.tsx`、`e2e/shared-colorbar-group.spec.ts`。
- **左栏「项目」抽屉（2026-09-24；轨名 2026-10-07 起与短名同为「项目」）**：切项目的列表**只有一份**，住在
  `components/left/WorkspaceList.tsx`（当前 · 收藏 · 最近，最近不截断）。当前项目是一张白卡，项目行点一下展开 / 收起，它的排版画在同一张卡里（`left/ProjectLayouts.tsx`，2026-12-24）：清单与「打开排版」同一份 `/api/layouts`，
  打开也同走 `store/openProjectLayout`，不许另写一条读排版的路；行序跟清单走，正开着的那份只标选中、不挪位置，没存进项目的列在最前。**抽屉的行**：`ProjectPickerRow.ProjectRow`（32px 单行：图标 · 名字 · 右端所在文件夹 `recentProjects.projectPlace`，同名的给最短可辨认的那一段；完整路径只在悬停提示里，行上不印整条路径；Project Picker「全部项目」自 2026-10-28 起不再用它——那一屏是手帐索引页，行是 `ProjectIndexRow`，
  「•」· 名字 · 虚点引线 · 短日期，单击 / 聚焦选中、双击 / Enter 打开，打开 / 在 Finder 中显示 / 从列表移除都在右栏详情卡里）。抽屉的行有菜单
  （`ui/RowMenu`：⋯ / 右键 / ⇧F10）、两处同一套键位（一列一个 Tab 停靠点 `left/rovingList`——每次渲染后归一，子组件自己展开挂出的新行（Picker 的失效组）由它对整列子树的 MutationObserver 再归一一次，Codex #832；↑↓ / Home / End 走行，Enter 打开，
  收藏行 ⌥↑ / ⌥↓ 与菜单的上移 / 下移、拖动同一个按路径的 move，拖动时画 `dropLineClass` 落点线）。当前项目那张卡
  **不再在收藏区重复**（此前被收藏时一屏画两次选中）；卡本身不可聚焦，项目行是漫游列表的一站，它的 ⋯ 常驻 Tab 顺序
  （`RowMenu tabbable`）。目录已不在的行「打开」是 `aria-disabled`（不是 `disabled`）：仍是漫游列表的一站，⋯（移除 / 收藏）
  够得着，点了不打开；切换中 / 正在打开照旧 `disabled`（Codex #832）。页脚是左栏统一的页脚语法
  （`border-t px-1.5 py-1`、抽屉底、28px ghost 钮）。Project Picker 不在工作台的 TooltipProvider 里，「全部项目」自己包一层。顶栏项目名
  （`ProjectSwitcher`）只做 `railClick('workspace')`，不再自己弹菜单——两处各列一遍
  就是两套判据。同名区分 / 筛选 / 失效分组共用 `lib/recentProjects`；「打开文件夹 /
  新建项目」与 Project Picker 共用 `useProjectEntry`（桌面走系统选择器）。收藏的事实
  在后端 `config.pinned_projects`，改动**一次一个按路径描述的操作**（`POST
  /api/projects/pinned`：add / remove / move，move 用相对 `delta` 或 `to_path`），由
  `config.edit_pinned` 在锁里对照最新那份执行——**不发整张列表、不按下标**：整张替换会
  让两个标签页互相盖掉，按下标排队的挪动会移错项（Codex #550）。上移 / 下移（⌥↑ / ⌥↓）跳过藏起来的
  当前项目、与可见的邻居换位，邻居在收藏队列**轮到执行时**按最新列表才找（`movePinned(path, { step, skip })`），
  不在按键那一刻定——不然连按两下拿同一个旧邻居，第二下挪回原处（Codex #832）。前端每个标签页一条
  收藏队列、一条切项目队列（`projectStore.serialQueue`），切换期间所有「打开」入口置灰；
  `init` / `refreshRecent` 回来时若收藏修订号已变就不写 `pinned`。界面以回包为准、失败
  不动列表；PUT/POST 前先解析 pj，失效时 409 且配置不变。与最近列表互相独立（从最近
  移除不取消收藏）。行与当前卡片的右键 / ⇧F10 开出与「…」**同一份**清单（`ui/RowMenu`）；
  其中「在 Finder 中打开」只在桌面壳摆出（`lib/desktop.canRevealInFileManager`，文案按
  `fileManagerKind` 分三档），失败把完整路径说出口。收藏里是用户的项目路径：诊断包的条数化与路径记号两处都要带上它。
  看护：`components/left/workspaceList.test.tsx`、`store/projectSwitchSerial.test.ts`、`tests/test_projects.py` 的 pinned 六条、
  `tests/test_diagnostics_bundle.py::test_pinned_projects_are_redacted_like_recent_ones`。
- **左栏「样式」面板（2026-09-24）**：`components/left/StylePanel.tsx`，排在「问题」前面。
  **当前图**与问题面板同一个判据（`useCurrentFigure`）；面板**不判规范、也不显示问题**（用户 2026-09-26：
  行尾的等级记号去掉，字号被阻断这类情况样式页不提示，问题只在左侧图标栏带计数角标的「问题」面板里看）。数字是**页面上
  的 pt**（× `panelScale`，写入 ÷ 回去，与样式应用同一个换算）；图内元素经 `useTextStyleAdapter`、画布标注经
  `useCanvasTypography` 写（Inspector 同一条路，一次改动一次 commit）；多个值是「多个值」不压扁。**2026-11-20 起顶上一个「画布 | 单图」开关（ADR 0081 §十四，维护者二次拍板）**：开关复用 `ui/Segmented`，**粘性**（`components/left/styleScope.ts`，只由用户点改、不随画布选中翻；从没选过时按面板打开那一刻有无选中图定起点，之后不再翻）。**画布**档 = `CanvasStyleLayer`（顶上唯一的「跟随样式」选择器 + 样式下拉的小样张与摘要 + 这套样式本身的值，行零件在 `styleRowParts`；改一格 = `editBoundStyle`，整张画布跟着变）。**单图**档 = 顶上一排图条（`FigureStrip`：当前画布上每张图一块、`readingOrder`、有子图序号写「a 图名」、横向滚动不换行、← → 走图、点一块 = 选中那张图）+ 选中图自己的值；**改一格永远只改这张图**，不论画布绑没绑样式：写这张图自己的 override（`useTextStyleAdapter` / 属性页手改同一条路，`releaseOwned` 注销登记，从此归用户，样式再改、重跑、对齐都不碰）；与画布样式不一样的行（`styleBinding.figureStyleDiff`）行末一颗「跟回画布」（`followCanvasStyle`：这几项换回样式的值、重新登记成样式写的，一次 commit 可撤销；没绑样式不出）。画布标注属整张画布：绑着样式时在画布档改，没绑才在单图档直接改。底部画布级动作 `StyleCanvasActions` 两档共用。样式写入（改样式 / 库更新跟上）不覆盖用户手改的 override（`changesFor(…, keepUserOwned)`）；绑定 / 恢复原样是整张重排，不在此列。下一句里「滚动区最后一节的可折叠节」是此前的形态，选择器已搬到画布档顶部、折叠节已删，其余语义（先存库、对齐、恢复、不跟随）照旧。滚动区最后一节是可折叠的
  **画布跟随样式**（2026-10-07 设计审计 §10.3：此前是钉在底部的约 150px 页脚；节头收起时仍说此刻跟着哪一套 / 有几处不一致，
  开合按本机记）（ADR 0081，唯一编排 `store/styleBinding.ts`；在途计数与欠账唯一持有者是叶子 `store/styleWork.ts`，原图准入直接读同一份）：选一套 = 绑定并立刻对齐整张画布（一次 commit）；已绑定时各格
  的改动改的是**这套样式本身**（先存库、存成功再一次 commit 对齐改了的那一项，内置样式先复制一份再改绑）；「不跟随
  样式」只解绑；「恢复原样」清整张画布样式管得到的 override 并解绑。写入前一律过 `effectiveChanges`，已合样式的图零
  commit。设置 › 样式页的「用于当前画布」调同一个 `bindCanvasStyle`；样式对话框只编辑、不应用。
  **脚本重跑后脚本赢**（用户 2026-09-25 裁决，ADR 0081 §十三）：样式只在绑定 / 改值 / 库更新 / 新图第一次拿到 manifest
  时自动写；重跑后的不一致（脚本改了的值、新 gid）由面板显示「N 处与样式不一致」+「对齐」（`styleMismatchPlan` /
  `alignCanvasToStyle`，一次 commit，用户手改的不算不动，为 0 时整行不出现）。样式写的每条 override 登记在
  `style.owned`（连同写入时脚本的原生值），精确 manifest 的 `value_original` 与基线不等时让位（`yieldToScript`，一次
  commit「脚本改动优先于样式」）；登记只在 override 仍是那个值时算数（`lib/styleOwned.ownedLive`），用户经
  `updateObject` / 混排对齐 / 一键修复写过的那一条当场注销；老文档、老引擎不让位；恢复原样连样式写的孤儿（gid 已不在 manifest 里）一起清，解绑只清孤儿；恢复原样挑「样式管得到的」要求此刻 manifest 确实暴露这条属性（用户的孤儿不删）；按 (gid, prop) 取 override 一律走 `effectiveOverride`（重复条目 last-wins，#587），`styleOverrideLookup.test.ts` 按 TS AST 结构性看护（不用源码正则）。
  **能改哪些、怎么排**（2026-09-26 用户反馈）：文字各行 = 字体 + 字号 + 粗体 / 斜体（`FIGURE_TEXT_ROWS.faceRole`；
  图例的在 `legend_text` 上；刻度文字的引擎字段没有 `weight` / `style`，不摆开关；画布标注写 `bold` / `italic`，
  绑定时存成样式里的 boolean），线条 = 数据线宽 / 边框线宽 / 刻度方向 / 刻度长度 / 刻度线宽。行是两列固定网格，
  与属性栏同一副（2026-10-07 设计审计 §9.2 / §10.3）：标签列 `var(--insp-label)`（属性栏那一期定义之前退回同一个
  `clamp(88px, 28%, 112px)`）、列间 8、控件列（字号 / 线宽 / 方向这类「值」格同一个宽 `VALUE_W`，从左缘起排）；没有状态列，控件行里只有
  控件（`data-style-cell` / `data-style-face`），框只有 `fieldBox` 一副。绑定时的写入排队存库（`editBoundStyle` 返回 Promise），每一格记住最后一次排进去、
  还没落定的值（`usePendingWrites`），显示与「在当前值上做」的动作（粗 / 斜体开关、↑↓ 步进）都按它算，落定后放掉
  （Codex #662 P2：否则连点两下加粗会排进两次 `bold`）。文字颜色、线条 / 边框颜色没进面板：取色是连续手势，绑定时每一下都要存一次库，得先有「一轮取色 = 一次
  存库」的收口。
  **设置 › 样式页与面板同一张行表**（2026-09-28）：`settings/StyleProfileFields.tsx` 的行从 `FIGURE_TEXT_ROWS` /
  `FIGURE_LINE_ROWS` 派生（另加「其余文字」= `element.text`），面板加一行、设置跟着多一行，不另抄一份角色 × 属性。
  编辑的是样式本身，所以每格多一档「未设置」（占位写「未设置」不写「多个值」），且**每一格都能单独回到它**：数字框清空后
  回车 / 失焦删掉这个键、不写 0（`NumberField.onClear`），字体下拉顶上一项「未设置」，粗 / 斜体的三态循环；行尾 ×
  是「整行清除」（名字写明整行）；删空的角色不留空壳。控件认不出的值（字号 `large`、字体是一串候选、画布标注的
  粗斜体不是 boolean、线宽 / 刻度长宽不是数、刻度方向不是字符串；规范页的数字字段同样）照原值显示（`profilePath.rawValueText`）、
  不当成没设，不点就原样保存，也能单独清；只读摘要同口径。粗 / 斜体是
  看得出的三态：未设置（面板「多个值」同一副第三态视觉、`aria-pressed="mixed"`，名字换成「未设置」）→ 开 → 显式关
  （写 `normal` / false，应用时一律去掉，≠ 未设置的「保留原样」）→ 回到未设置，悬停三句各说应用时会怎样；从图里提取的非规范值（`semibold` / `600` / `oblique`）
  按 `lib/typography.weightIsBold`（≥ 600）/ `styleIsItalic`（非 normal，与引擎 #704 同一口径）显示成开 / 关、悬停说原值，
  不点就原样保存，点了按显示的那一态往下走；字体选项 = 通用三族 + **每一张**已渲染的图里引擎报过的首选项与本机族（逐张走 `withMachineFamilies`，按键排序）
  + 样式里已写着的名字；`options_unavailable` 跟着并，口径「任一运行时画得出就不算不可用」（样式里写着、没有哪张图
  请求过的名字：**每一张**图的运行时都报了完整本机表时不在任何一份里就标，混着老引擎、可用性未知时不标），标记与 warning 用属性页
  同一副（`FontMissingTag` / `FontMissingHint`），名字不换；内容没变时选项对象引用不变（选项与标记都比）；
  改动以函数交出（字体下拉按数据 memo，回调不许捏着旧草稿）。只读那份每行一句摘要（字体 · 字号 · 粗斜体）。
  示例图（`lib/styleSample.ts`）每一笔只读它自己那一维（同一张行表），没设是示例默认、不从别的角色回落——应用时
  `element.text` 只落在 `text` 角色上、边框线宽不改刻度线宽，示例跟着变就是预告不会发生的事。
  字重 / 字形照原值画（`light` → 200、`600`、`oblique`，与 `planStyle` 交给引擎的同一个值），归一只给开关与字宽估算。
  字号超出示例预算时几何里**所有**长度（字号、线宽、边框、刻度长度 / 线宽）乘同一个系数（`fitSampleGeometry`），
  版面与画框再按缩后的几何现算（`sampleLayout`），比例与应用后一致。
  图例在框内右下角（2026-10 设计审计第二轮）：两条曲线（`SAMPLE_SERIES`，组件与用例共用 `sampleSeriesPoints`）都从左下升到右上，
  此前放在右上角的图例线正好压在快的那条曲线上；`lib/styleSample.test.ts` 按图例外框与折线的竖向关系量它。
  候选按序取第一个不碰曲线的（按画出来的折线段与线宽算）：框内右下、跨过朝里刻度时让刻度长 → 同一处不让刻度
  （14 pt 图例 + 朝里 20 pt 刻度；压刻度只是框边一小截，压曲线读不出数据）→ 框外右侧、底边对齐（粗体 14 pt
  图例 + 7…10 pt 数据线时框内放不下；曲线横向不出框，这一处总是干净的）。
  看护：`components/left/stylePanel.test.tsx`、`lib/stylePresets.test.ts`、`store/styleBinding.test.ts`、`lib/migrate.style.test.ts`、
  `components/settings/profilesSettings.test.tsx`、`lib/styleSample.test.ts`。
- **「样式」面板第三档「样式刷」（2026-12-22，ADR 0250，Pro）**：`components/brush/`、`store/brushStore.ts`、`lib/styleBrush.ts`、
  `lib/styleops/kernel.ts`。
  - 哪一处写成什么只由 `styleops/` 的 WASM 内核定，前端只编码、解码；内核没加载出来就提示未能套用，不写第二份规则。
  - 原本不同的颜色不许变成一种，跨类（线与散点）与多项叠加也算，判在 `planBrush`；例外只有用户明确选的「统一颜色」。
  - 套用只在用户点图后渲染那一张。从读到元素表到写入之间不许有 `await`；等待中的图在按 Esc、切换文档后作废。
  - 整张画布 / 整份排版（`applyBrushToAll`）：全部读完才写，写之前停下一处都不改；每块画布一条历史（`setOverridesOnCanvas`），
    收边距用 `amendLast` 的 `canvasId` 并进去。没打开的排版不改，按钮不写「整个项目」。
    进度与结果由 `BrushMap` 画成缩略版面，不写可见的句子；整句只进 `role="status"` 给读屏。
  - 收回边距时只比真正送去计算的输入（`fitInput`），不比面板对象本身：系统会写回出图快照等派生字段。
  - 卡片里有什么就套用什么：不加开关，不加「已选几项」。
  - 来源用的是内置色系时，目标图多出的颜色从同一色系接着取（`fillFromScheme`）；移除的那一条、用户自选的颜色都不补。
  - 看护：`lib/styleBrush.test.ts`、`store/brushStore.test.ts`、`e2e/style-brush.spec.ts`、
    `scripts/dev/startup_models/StyleBrush.tla`、`StyleBrushBatch.tla`、`styleops/src/proofs.rs`。
- **自建配色（ADR 0210 修订 2026-12-24）**：`components/palette/`、`lib/palette/{parseColors,userPalettes}.ts`、`profileStore.palettes`。分类与数值两种用途共用一个对话框，各列各的，不互相冒充。
  画布解析方案一律用 `schemeOfTable`（目录或 `colorKeys.custom` 快照），不直接 `paletteById(scheme)`；`palettesReady` 为假（没有后端）不摆「新建」。
  看护：`lib/palette/parseColors.test.ts`、`components/palette/paletteLibraryDialog.test.tsx`、`canvasPalette.test.tsx`「自建配色」一组、`e2e/custom-palettes.spec.ts`。
- **画布档的「配色」一节（ADR 0210 方向 A，入口 2026-11-30 起随 1.0 打开）**：`components/left/CanvasPaletteSection.tsx`，挂在
  `CanvasStyleLayer` 的行之后，只在 `lib/paletteUi.paletteUi()` 为真时渲染（总开关常量 `RECOMMENDED_PALETTE_UI = true`；
  开发键 `tavotto.dev.paletteUi = '1'` 保留，常量为 `false` 时才起作用）。方案下拉 = `ui/SearchSelect` 的 `grouped`
  弹层（「适合这张画布」在前、期刊风格在「更多」）；↑↓ / 悬停经 `onActiveChange` 改弹层底部的预览，并经
  `store/palettePreviewStore` 让所有面板在画布上一起换色（只动 DOM；`PanelView` 预览期间改挂这一版确切的矢量 SVG，
  没有的记成画不了；选用后挂着等新图，撤销了就地还原），回车 / 点选才写（`store/paletteActions`：色键表、各面板颜色 override、样式登记的让渡**一次 commit**，`releaseOwned` 注销样式写的那几格；
  手改过的不动并数出来）。中性灰、并组只建议，点了才写；第一次建表有同名不同身份的组时 `askConfirm` 问一次。
  文档里有 `colorKeys` 的画布，`planStyle` 不再按样式的 `palette` 循环上色。色觉预览（`store/cvdPreviewStore`）
  只给世界层挂 SVG 滤镜（`canvas/CvdPreviewFilter`，与模拟同一个 Machado 矩阵），不写文档，这一节卸载就回正常。
  看护：`components/left/canvasPalette.test.tsx`、`components/ui/searchSelect.test.tsx`、
  `components/settings/aboutPaletteCredits.test.tsx`、`store/palettePreviewStore.test.ts`、
  `canvas/palettePreviewPanel.test.tsx`。
  2026-12-22 改版：面板上只有当前那一套（`data-palette-current`；没统一过 = 「原图配色」，色带与组圆点都是图上此刻的真实颜色，`lib/palette/currentColors.ts`），跨图不同色的组叠几颗圆点；
  色觉预览在标题右侧；方案来源只在悬停里；只在一张图里出现的组不标张数。
- 看护：`store/projectReadinessStore.test.ts`、`components/RegistryDialog.test.tsx`、
  `components/WorkdirConfirmDialog.test.tsx`、`components/WorkdirRow.test.tsx`、
  `components/DependencyPrepareDialog.test.tsx`、`components/notificationRail.test.tsx`（「已改用你的环境」）、
  `components/topBarAnchors.test.tsx`、
  `components/left/AssetBrowser.readiness.test.tsx`、
  `canvas/panelReadinessEntry.test.tsx`、`components/inspector/panelCapabilityNote.test.tsx`、
  `canvas/drawerViewportResize.test.tsx`、`store/uiStore.test.ts` 的两个左栏
  describe；e2e `a11y.spec.ts` 的接入状态两条 + `golden-paths.spec.ts`。

## 导入即扫描（T02，`store/projectScanStore.ts` / `lib/projectScanText.ts`；呈现在 T13b 的引导卡）

后端规则全文在 `docs/rules/backend/registry-discovery-and-probe.md`「导入即扫描」。前端只做三件事：取回快照、翻译、
决定引导卡要不要露出来。**T13b 起没有顶部检查条**（用户硬性要求：页面不下移）——扫描结果只由画布右下的引导卡呈现
（见下一节「准备引导卡」）。

- **接在统一认领与启动恢复上**：`projectStore.adoptOpenedProject`（打开 / 切换 / 教程换画布都走它）认领完成后、
  `init()` 发现项目还开着时，各调一次 `projectScanStore.start()`（后端单飞 + 新鲜复用，重复认领便宜）。**不 await、不阻塞**
  认领——静态素材此刻已经可以排版；教程副本不扫。不要只在某个 picker 按钮上接。准备会话跑出结果后（`onCompleted`）
  再 `start({force:true, reason:'refresh'})` 一次（零执行），快照随结果更新。
- **事实在后端**：phase / outcome / 目标选择 / 每项检查的状态都读快照，前端没有第二份「有没有脚本 / 能不能运行」的判据。
  句子只在 `lib/projectScanText.ts`（按 outcome / 账本 code / role 查，不从计数里推结论）。运行中**没有百分比**。
  环境线索不再显示（T13b：用哪一套由程序在准备时决定，ADR 0114 §六）。
- **要不要露出来也在那一处**（`scanCard`）：`discover` / `choose`（有待准备的绘图脚本，卡片）、`scanning`（慢于 `SLOW_SCAN_MS`，
  只出角标）、`stuck`（没看全 / 失败 / 取消，角标，点开一句话 +「重新检查」）、`quiet`（静态项目、脚本都已连接、空项目——只在用户
  从命令面板「显示项目检查结果」时出现，`forced`）、`null`（什么都不露）。
- **几个不同的动作**：「稍后」/「—」缩成角标、×收起（都只改呈现，`uiStore.guideCard`）；「取消检查」只打取消扫描的端点；
  切项目 `clear()` 换代并停轮询（后端那笔账在项目关闭时才收）。没有一个会碰执行 / 安装 / worker。
- **补拉失败不停轮询**：扫描还在 `running` 时一次 GET 失败（网络抖 / 5xx）按 1.5 / 3 / 6 / 10 s 退避续排，下一次读到快照即清零；
  连续五次都失败才置 `pollLost`，`scanCard` 把它读成 `stuck`（角标「没能读到检查进度」+「重新检查」），不再永远转「检查中」。
  终局快照上的失败不续排；`clear()` 换代后旧项目失败的补拉不再续排。不新增业务状态枚举（`pollLost` 只是前端读不到进度的事实）。
- **同一目标再次打开**（卡开着时点素材库 ▶）：动作在飞（`pending` 是动作种类）时不再 `check`、不抹 `pending`——防连点的闸不能被一次重开打开。
- **safe → native 静默回退成功**（ADR 0127 D1，默认句子与主按钮不变）：只在详情折叠里补一行（`data-prep-native-fallback`），
  判据是后端账本 `attempt_history`（本次 run 最后一次尝试是 native 且相对上次换了 `profile`）+ 这次捕获的图 `execution_profile === 'native'`；
  「改动不会写回脚本」读描述符自己的 `can_writeback_source`，前端不推。老后端没有账本就不说。`nativeFallbackNote()` 唯一出处在 `lib/preparationText.ts`。
- **进度条只有一个实现**：引导卡的不定态进度是 `ui/ProgressBar`（`pct=null`）；断线 / 引擎已停（`offline`）**不画条**（没有东西在推进）。
- **迟到响应**：请求序号只认最后发出的、发请求那一刻的项目 id、`clear()` 换代、同一 `scan_id` 内 `observation_seq` 不许倒退；
  POST 回包是「此刻谁在跑」的最新事实，不比序号。后端 404（`project_scan_not_started`）= 丢掉旧快照等下一次 `start()`。
- 看护：`store/projectScanStore.test.ts`、`lib/projectScanText.test.ts`、`store/projectSwitchScan.test.ts`、
  `components/preparationEntries.test.tsx`「引导卡：扫描发现绘图脚本」；真浏览器 + 真后端：`e2e/project-scan.spec.ts`（只有脚本的
  项目自动弹卡、页面不下移、脚本零执行且没建会话、每个项目只自动弹一次；静态项目无卡；目录读不动出角标；教程独占）。

## 准备引导卡（T09 / T13b，ADR 0116：`store/projectPreparationStore.ts` / `lib/preparationText.ts` / `components/PreparationCard.tsx`）

后端会话合同全文在 `docs/rules/backend/preparation-and-receipts.md`「准备会话」。前端只做四件事：保存报告投影、冻结参数快照、订阅 / 补拉、
翻译成一句话 + 一个主按钮。T13b 把 T09 的准备面板（贴在检查条下、挤占布局）换成画布工作面板右下的**一张浮动卡**（设计稿 v2）：
不占布局、页面不下移，宽 400，浮动工具条上方。

- **三种呈现，一个开关**：`uiStore.guideCard`（`card` / `pill` / `closed`，不进持久化）。「稍后」「—」「放到后台」缩成角标；
  角标或卡上的 × 才收起。缩成角标时只有**脚本发问**才自动展开（跑完、出错只改角标）；收起时等作答的 input 由原对话框接着问
  （同一问只有一个展示面，`scriptInputStore.claimPresentation('prep-card')`）。**进入编辑之后卡片自动收起、不留角标**。
- **每个项目只自动弹一次**（`lib/guideCardSeen.ts`，本机 localStorage 按后端 `project_id` 记）：扫描给出 `discover` / `choose`
  时弹；**弹出时不建会话**——建会话 = 检查 = 检测候选（会起解释器），扫描阶段零执行；用户点「打开并运行」才 `open()`。
- **入口 = 明确的「打开并运行」**（V2 PR4，ADR 0124 / 0127）：卡上「打开并运行」（原「开始准备」）、素材库脚本行 ▶、接入中心逐行「试运行并连接 /
  重新试运行」（T09b：接入中心先让开）都是 `projectPreparationStore.open(scriptTarget(script, { reuse: true }), { run: true })`（同时把卡展开）：
  打开 = 后端只读检查；检查完**只有这条路径**代用户认领报告里后端生成的 `run_when_ready`（`armIfReady`：报告有这个动作、且 `prepView` 算出来卡片会说「可以运行了」
  （`state === 'ready'`；沿用了上次的参数也代认领，ADR 0239 D3 / 裁决 2）；授权合同摘要由 `act` 回显）——此后准备、运行、（后端会话内的 safe→native 静默回退）、进入编辑一次点完。
  目标已有**已结束**的会话（completed / partial / action_required / cancelled：后端复用它，报告只有 `run`、没有 `run_when_ready`）时，同一入口在同样的门槛下认领 `run`——门槛 = `prepView` 说卡片可以直接再跑（结果卡，或主按钮本身就是 `run`）；有要用户先答的事（参数 / 目录 / 依赖 / 数据 / 环境 / 弹窗提醒）仍停在卡上；动作成功后才武装，旧结果不触发自动进入，只认新一轮跑完。
  有要用户先答的事（运行目录 / 环境 / 数据 / 必填参数）、要装进**用户自己环境**的组件（该先看见装什么、装到哪）、弹窗 / 来源不明的提醒、重启后重建的会话，都**停在各自的卡上**，
  由用户点那张卡的主按钮（有 `run_when_ready` 时它同样是「打开并运行」，认领即授权）。**例外（ADR 0239 D4-3）**：用户点过「打开并运行」（`wantsRun`）、缺组件卡（`deps`）的主按钮是 `run_when_ready`（只进 Tavotto 受管环境、不改用户环境、非 `runtime_missing`）时 `armIfReady` 直接认领、装完自动续跑；`accept` 见到报告里的 `managed_install` 就记进 `envStore.managedInstallNotice`，`NotificationRail` 画成**常驻**一条（与「已改用你的环境」同档、无走表 timer；用户关闭 / 撤销 / 30 分钟窗口 `MANAGED_INSTALL_NOTICE_MS` 期满 / 换项目才收走，不被后续状态顶掉）：一句话 +「撤销」（`envStore.undoManagedInstall`，窗口已失效被后端拒绝时说「未能撤销…」并收走胶囊；→ `POST /api/engine/environment/undo-install`，成功后同「改回」重建在用的面板），同一个 `id` 只说一次。刷新 / 重连 / 重建会话 / 普通 `open()` 都不认领；`recheckIdle` 只在这个条目的运行意图还在（`wantsRun`、没退役、没被重启重建）时，重新检查完按同一道门槛 `armIfReady(key, false)` 续跑（ADR 0239 D3「运行意图跨过待答卡」：回答运行目录 / 环境 / 数据 / 依赖这类问题 = 继续同一次运行；只认领 `run_when_ready`、不在已跑完的会话上重跑；必填参数的「继续」本来就带着 `wantsRun` 重开）；一个试运行请求都不发；**前端永远不发 `execution`**（回退是后端同一会话里的第二个 attempt，`scriptTarget` 不带它）；
  参数草稿在这一刻取拷贝（`scriptTarget`），之后再改草稿不动这份会话——草稿与会话冻结的不同（`draftDiffers`）时卡片说「参数已填好」、
  主按钮「继续」（按新参数重新检查）。本地开关 `lib/preparationFlag.ts`（`localStorage['tavotto.preparationPanel']`，默认开，`'off'` 时
  「开始准备」/ ▶ / 接入中心回到**同一台**旧状态机 `scriptRunStore.run`；接入中心委派它、读它的状态显示那一行；参数草稿照样经
  `probeWithDraft` 带上，保留一版）。渲染路上的门与完整 PNG 准入**不走**会话：它们是编辑已知图的执行器（合同 §A），对话框是
  `pool._new_worker` 两道门的薄展示适配器，答完续上的是被挡住的那次渲染 / 准入（ADR 0116 §二）。同一份依赖需求两个展示面的下游效果只有
  一种：授权框 / 修复卡装完或明确跳过 → 空闲会话 `recheckIdle`；会话里的依赖作业装完 → `renderStore.retryEnvironmentFailures()`。
- **按钮只来自报告**：`lib/preparationText.prepView` 按 phase / outcome / requirement kind 查标题（一句话、不带句号），主按钮只来自
  报告里后端生成的 `actions` 与 `requirements`——有 `run_when_ready` 就是「打开并运行」（取代「运行」；缺组件且只进 Tavotto 自己环境的「安装」也由它取代，
  装完自动接着运行；要改用户自己环境的安装不在授权合同里，仍是逐次确认的「安装」），没有它（老后端；已经执行过一次之后的再来一次也只有 `run`）才回到「运行」。
  `TAVOTTO_EXECUTION_FALLBACK=0` 只关后端的静默回退，不影响这个按钮；有 `prepare_dependencies` 才有「安装」（回显 `impact_digest`）。前端没有新开关。环境不让用户选（ADR 0114 §六）：「用的是哪一套」只在详情一行人话（报告 `environment.kind`），界面不出现
  环境 / 解释器 / venv 字样；`environment_choice` 只在确认模式出现。**必填参数没填齐时任何卡都不说「可以运行」**：参数 schema 是报告里
  `script_arguments` 待办的载荷，草稿缺几个必填项由 `lib/scriptArgsForm.missingRequired` 读出来（`ctx.missingArgs`），这时换成参数卡
  （只摆必填项；其余参数、原样 token、粘贴命令在折叠里）、主按钮置灰。参数块在可以运行 / 出错 / 没出图 / 画好的卡上以折叠摆着，按同一个
  React key 留在原位——改参数时输入框不重建、焦点不丢。一句话 + 至多一个主按钮，其余在默认不展开的「详情」；看护
  `PreparationCard.test.tsx` 的「每一种状态 × 每一种语种」（`visibleSentenceCount` / `visiblePrimaryButtons`）。
- **脚本会弹窗**（`gui_dialog` 待办，后端静态识别，不阻塞）：`ready_to_run` 且报告带它时，标题换成一句「脚本会弹窗选文件 / 询问，
  这里弹不出来，请把文件路径 / 答案写进脚本」（`state = gui_dialog`），主按钮仍是报告里的 `run`，文案「仍然运行」；怎么改（路径写进脚本、
  数据放项目里用相对路径）与哪几行、哪个调用在默认收起的详情里。报告没有 `run` 动作就没有按钮；叠栈里没有「让助手改脚本」的现成入口，
  不为它另造。必填参数没填齐时仍让位给参数卡。看护 `PreparationCard.test.tsx`「脚本会弹窗」。
- **运行目录在卡里选**：推荐项（后端 `recommended`）预选，「换一个」才展开其余；歧义时全部摆出、不预选、选中前按钮置灰。确认 =
  `envStore.setWorkdirMode(mode, {confirmed:true})`（与原对话框同一次 PATCH），会话随 `envStore` 订阅只读地 `recheck`，**不运行**；
  按钮说「用项目根目录」之类，不说「运行」（原对话框同改为「用这个目录」）。缺数据仍交 `envStore.requestMissingInput`；
  确认模式下的环境候选用 `envStore.adoptCandidate`。作答后**绝不认领 `run`**。
- **随图输入选择也沿原卡**：`InputDeclarationControls` 放在准备卡折叠详情，仅显式展开时读取冻结声明 scope、整库 CAS 和已批准输入位置。参数草稿变化先用原检查流程得到新 scope，前端不算 rc_ID/cwd。picker/精确路径经后端核项目相对 ID，外部 file/prefix 只勾选原批准规则，不为临时选择调用立即生效的 addInputRemap。草稿不写文档/历史；取消零设置写，保存只沿原 recheck，不创建运行意图。409/503、同 scope 重查保留本地增删，异 scope 保稿但失去保存资格；项目代际、会话/配置及请求序号挡迟到。封存摘要只读后端实际 capture，草稿变化或保存后不能沿用旧摘要表示新选择已执行。看护 `InputDeclarationControls.test.tsx`、`api.inputDeclarations.test.ts` 及原 `PreparationCard.test.tsx`。
  原脚本菜单的输入入口用 `open(..., {run:false})`，已确认运行目录、无准备条目的项目也能先设置输入。原“继续”改参数会暂时令 report=null，卡体以局部 checkpoint 保临时输入草稿，不保旧 report 作新事实；恢复后旧 scope 保稿且禁写，显式重读后才可采用新范围。取消/明确折叠清 checkpoint，项目代际失效不恢复。显示封存摘要还须同次声明行的非空 selection_revision 与冻结 context 相等，且 context 的已知 input_remap_generation 与实际读取批准表的 generation 相等；仅草稿等于当前行不足以证明当前选择及目标执行过。看护 `ScriptLibrary.inputDeclarations.test.tsx` 及原卡的 report=null 集成路径。
- **自动进入编辑 + 只开一个标签页**（V2 PR4）：认领过「打开并运行」的条目带 `armed` 记号（只是这个窗口里的用户意图记号，不是后端事实）；会话
  `completed` 且恰好捕获一张图时由 `store/prepEnterEdit.enterEdit` 自动进入编辑（与卡片上「进入编辑」是同一份实现）；**只在用户正看着这张卡时**（聚焦且展开）——
  放到后台（角标）/ 收起 / 切去看别的卡之后他可能正在编辑别的图，不抢工作区，角标上仍有「进入编辑」；多张图要用户挑、这次替换掉了旧图名（`unlinked_stems`，恢复提示要看见）、
  失败 / 取消 / 没出图撤掉记号不进入——撤销即**退役**这次意图：`armed`、`wantsRun`、`armMaybe` 一并清，之后同一会话里普通的「重试」不再被恢复逻辑重新武装，要用户再点「打开并运行」。回退产生新的 `attempt_id` 不撤记号（中途 `safe_file_operation_blocked` 且账本还没记「为什么没回退」时可能紧接着就是回退）。面板身份是资产 id，
  回退后仍是同一块面板；桌面拥有的 native 会话不再被 `nativeSessionStore` 自动 build / 放置（见 `tavotto-run-desktop-side.md`）。argv 换了且旧会话里意图仍
  `active`：下一次认领带 `transfer_from`（旧会话 id），被拒（不可转移）就不再带；前端状态丢了（刷新 / 切项目）而服务端 409 `preparation_run_intent_conflict` 时，用它带回的 `params.session_id` 转移、只重试一次。
  **状态以后端报告为准恢复**：认领响应丢了（连接失败，`armMaybe`）或页面刷新后同一入口重新打开，只要报告里意图仍在（`active` / `launched`）且会话没跑完，就恢复「自动进入编辑」（`accept`）；报告里仍有 `run_when_ready` 动作 = 没收到，记号清掉。回退文案（`fellBack`）只看当前尝试所在的 `run`。
- **safe 被拦、后端没有回退**（`file_ops_blocked`，ADR 0127）：自动回退存在时这张卡不会出现；只剩后端明确没回退（项目设为只用安全运行 / 运维关了回退 / 老后端）时
  才出现，一句话按账本里的闭集理由 `declined` 说原因（`policy_safe_only` / `fallback_disabled`，其余用原来的一句），**没有主按钮**。换成原样运行之后又出错：
  一句话「安全运行不能照常执行，改用原样运行后又出错了」+ 再试一次；`attempt_history`（执行语义 · 结局 · 没换的闭集理由，无路径 / argv）在默认折叠的详情「运行记录」里。
- **沿用上次成功的参数**（#982）：明确的打开动作带 `reuse_last_success`（`scriptTarget(script, { reuse: true })`，草稿有参数时用户给的赢；目标构造点仍只有
  `scriptTarget`，`recheckIdle` / 草稿变化不发请求，「继续 / 再试一次」重新打开沿用同一个标志，所以不翻转）。后端核验解释器 / 环境 / 脚本 / helper / 数据全部仍成立才沿用；
  沿用了几个只说个数（`report.target.argv_count`，值不回前端），在「可以运行」卡的参数行说「沿用上次成功的 N 个参数」并给一个文字钮「不沿用」（重新按无参数检查，不替用户运行，
  不占主按钮）；「打开并运行」沿用了参数时同样代认领（ADR 0239 D3），个数留在详情的参数行里；「不沿用」只在停在「可以运行」卡上时出现。
- **三种关停**：收起 / 角标 = `uiStore.guideCard`（订阅照旧）；切项目 = `clear()` 换代、停轮询、零请求（后端一样不取消），卡片收起；
  停止 = 会话的 `cancel` 动作（按 owner，当场）——运行 / 安装中它是文字按钮，主按钮是「放到后台」。
- **连接不是执行**：取报告带看门狗（`REQUEST_TIMEOUT_MS`），超时 / 断网只把 `connection` 标 `lost`、退避补拉，phase 原样、不标失败、
  动作失败不重发；SSE `preparation.session` 与事件流重连只触发补拉；404 `unknown_or_restarted` → 重建只读检查（`restarted`），不运行。
  迟到响应：项目代际 + 发请求那一刻的 pj + 同一会话修订 / 观察序号只许前进 + 重建后不被旧会话 id 的回包换回去。
- **结果分层**：`facts.execution_finished` / `facts.figure_captured` 读后端（详情里分开说）；`first_edit_ready` 是渲染态观察。
  「进入编辑」用报告的 `captured` 走 `openFastEdit`（清单还没有这张图时先 `addRuntimePanelToCanvas` 描述符），多张图开
  `ProbeResultsDialog` 逐张加。跑完没图：「跑完了，没有出图」+「知道了」，原因在详情。失败：「运行出错了」+「再试一次」，详情第一行是
  **错误原文**（`result.error.params.error`，其次 `message`；traceback 只取最后一帧），下面是 `TaskDiagnostic`（`preparation` / `dependency`）。
  无参数运行替换掉的旧图名（`unlinked_stems`，T09b）在「画好了」卡的详情里说清怎么恢复。
- **重新提问的原因分开说**（ADR 0099 §十）：`ScriptInputForm.suggestionText` 按 `recheck` 选句子——`legacy_answer`（这台电脑上没有当时的记录）
  不说成「输出变了」；`config_changed` 说参数变了；其余说输出变了。
- 看护：`store/projectPreparationStore.test.ts`、`components/PreparationCard.test.tsx`、`components/preparationEntries.test.tsx`、`store/openAndRun.test.ts`、`lib/preparationApi.test.ts`、
  `components/ScriptInputDialog.test.tsx`、`store/projectReadinessStore.test.ts`（A → B → A）、`components/EngineEnvironmentCard.test.tsx`；
  真浏览器 + 真后端：`e2e/preparation-card.spec.ts`（只有脚本与数据的项目：页面不下移、卡自动弹出且不建会话 → 选目录 → 改参数 → 答 input →
  进入编辑后卡片收起，执行恰好一次；收起卡片换展示面、放到后台、HTTP 断开、应用重启、明确停止）、`e2e/first-run-qualification.spec.ts`
  （必填参数未填时「继续」置灰、进入编辑后取景与元素树可点）、`e2e/registry-center-preparation.spec.ts`（接入中心 → 同一张卡、点下去不执行、
  无参数重跑的可恢复提示；开关关闭时委派旧状态机、零会话请求）、`RegistryDialog.test.tsx`。旧路径的 e2e（`asset-library` /
  `dependency-one-click` / `missing-input*` / `script-input`）在开关关闭下跑。

- **浏览器模式被拦下的确认卡（ADR 0127 修订 2026-10-30，#1500）**：报告里有后端发的 `confirm_native_run` 动作时，`file_ops_blocked` 换成 `file_ops_confirm`：一句话「这个脚本要真的把文件写到磁盘上才能跑完」+ 唯一主按钮「允许并运行」（认领该动作，并把动作上的一次性 `confirm_token` 原样回显；token 只随页面 cookie 认证的报告来，前端不造不存）。remedy 是 `switch_native{silent:false}`，所以不摆 AI 次按钮；文案不出现 safe / native / 执行器 / 沙盒。没有该动作（只用安全运行 / 开关关）仍是原来的无按钮句子。点过一次之后同一份脚本（字节不变）由后端按记录自己回退，不再出这张卡；前端不读也不发任何「已记住」字段（ADR 0127 修订 2026-12-18）。看护 `PreparationCard.test.tsx`「浏览器模式：被拦下后给一次确认」。
- **准备卡的智能修复（ADR 0148 提议）**：`prepView` 只读报告的 `remedy`（`lib/fixRemedy.ts`，与后端 `fixrouter` 同源对）画主按钮；每张失败卡（`switch_native` 静默 / 运行中 / 教程层激活除外）都有显眼的次按钮「使用你的 AI 来修复」（Sparkles 图标 + 蓝色描边走语义 token，每次失败都出，不因 `ai_fix_available === false` 隐藏）。点它：没连 AI 开设置 AI 页、连好自动接着修（`store/aiFixStore.ts`）；已连调 `POST /api/ai/fix`，`ai_fix_unavailable` 落成「AI 暂时还不会修」+「发送」（反馈卡，0118 规矩不变）。界面只说「AI」，不出现「执行器」「CLI」「agent」。

## 速查表原要点（2026-09-25 迁入，#608）

`web/AGENTS.md` 那一行的「必守要点」从这天起只留索引（Codex 自动拼接的 32 KiB 上限，#608）。
下面是当时写在那一格、而本文上面没有逐字出现的要点，原文照搬、一字未改；
它们与上文同等有效，改规则时一并改这里。

- 句子只有 `statusLabel()` / `reasonText()`（读 `reason_code`）
- `allEditable` 一档不逐张重复
- 「没测量」三档不压扁
- 界面不执行动作、冲突不预选
- 首开的运行目录确认框只翻译后端的三档载荷、歧义不预选、「运行」一次 PATCH、「稍后」留在错误块
- 跑前的依赖授权框只翻译整份联合计划、先绑定计划再只发 plan_id、blocked 摆理由不装、「不准备直接运行」是明确的 skip
- 装齐的用户环境排在安装目标前、只交 id 采用，后端已自动改用时不弹框、通知轨给「改回」（ADR 0079）
- 侧栏「偏好」与「此刻开着」是两件事、自动让位绝不写回偏好
- 切项目的列表只有工作区抽屉一份、顶栏项目名只开抽屉、收藏按路径发单个操作（不发整张列表）、切项目与改收藏各自串行
- 元素树行 memo、props 只收显示字段（不收 `panel` / `el`）、回调树级稳定
- 样式面板（ADR 0081）不判规范、不显示问题（2026-09-26 起问题只在问题面板里看）、数字是页面 pt（× `panelScale`，写入 ÷ 回去）、多个值不压扁
- **应用样式只有绑定一条路**（`styleBinding`）：库写入一条队列、写文档前比代次、只认精确 manifest、欠账、写入前过 `effectiveChanges`（已合样式零 commit）、future 非空时不自动写、撤销只退画布并标「已脱离」（不推回库）
- 重跑后脚本赢：不自动对齐，面板给「N 处不一致」+「对齐」，样式写的 override 登记在 `style.owned`、脚本改了（`value_original` ≠ 基线）就让位，用户写过的当场注销（ADR 0081 §十三）
- **从数据出图的对象名**（2026-12-24）：模板给的 label 是 `图元@层 | 分组 | 分面`，引擎按它找数据，不许改。显示时由
  `roles/registry.engineLabel` 去掉图元代号（`hline_summary` → 汇总线、`fit_line` → 拟合线、`identity_line` → y = x 参考线，其余保留「曲线 / 散点」）；
  「名称」输入框仍是原始 label。只认登记过的图元代号。
- **左轨短名不许被裁**（2026-12-24）：`leading-tight`（`leading-none` 会裁掉 j / p / р 的下半截）；新语言的 `rail.short.*` 放不下就换更短的词。
