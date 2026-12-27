# 交互式 Onboarding 与本地活动信号（2026-09-02，ADR 0040）

> 原文出自 `web/AGENTS.md`「交互式 Onboarding 与本地活动信号（2026-09-02，ADR 0040）」（2026-09-17 指导文档治理时迁出，正文逐字未改）。
> 这里是这一主题规则的**唯一全文**；`web/AGENTS.md` 只留速查行。改规则改这里，并同步那一行。
> 看护用例（`web/AGENTS.md` 那一行原「看护」格，2026-10-23 迁入；速查表不再列用例，加用例改这里）：`onboardingStore.test.ts`、`lib/onboarding/hintCards.test.ts`、`e2e/hint-cards.spec.ts`、`activity.test.ts`、`lib/onboarding/*.test.ts`、`storyHost.test.tsx`、`story/storyOnboarding.test.tsx`、`lib/liveRegionSelector.test.ts`、`e2e/story-onboarding.spec.ts`

<!-- agents-route
sheet: web/AGENTS.md
order: 150
改到: `lib/activity.ts`、`store/onboardingStore.ts`、`lib/onboarding/*`、`components/hints/*`、`vendor/stageshow`、`data-*` 锚点、活动区
主题: 交互式 Onboarding 与本地活动信号 → `onboarding-and-activity.md`
必守要点: 活动信号闭集；step id 是持久化格式；`[role=status]` 绝不当选择器；动画卡的动作必须和真行为一致
-->

完整版在 `docs/adr/0040-onboarding-coachmarks-and-hints.md`（Activity Bus / 状态 / 提示）与
`docs/adr/0136-native-three-step-onboarding.md`（三步原生教程，取代 0040 的 coachmark 教程）与
`docs/adr/0229-story-onboarding.md`（故事线新手引导，2026-12 取代 0136 的三步教程；流程版本 v5），改动前先读。

* **本地活动信号 `lib/activity.ts` 是闭集**：`ACTIVITY_KINDS` 列 kind、`ACTIVITY_PAYLOAD_KEYS` 列允许的
  字段（只有枚举与计数：**没有 id / gid / name / path / text / value**）。新增一种信号 = 加 union 分支 +
  进两张表 + `activity.test.ts` 加样本；**一个 action 一个发射点、只在成功之后发**，组件里不补第二枪。
  它不是遥测：不出网、不落盘；Prompt 22 映射遥测只许从这张表挑，且必须经同意态与后端白名单。
* **教程状态只在 `store/onboardingStore.ts`**（`tavotto.onboarding`）：状态机 / 步骤 id / 提示记录 /
  用户对新手引导做过选择没有（`welcomeSeenAt`）；不记 DOM、文案、路径、对象 id。v3 三步教程的演示改动 `demo`
  随演示层删除（ADR 0229，旧 blob 里的这一项读时丢掉）。只有 `surface`（引导层显不显示：`none | story`）不持久化。改步骤内容升 `ONBOARDING_FLOW_VERSION`，
  **不改 step id**（`lib/onboarding/stepIds.ts` 是持久化格式的一部分）。删步骤要在 `migratePersisted` 里把停在它上面的进行中 / 暂停用户落到新位置，并同步遥测枚举（前端 / `engine/telemetry.py` / 代理契约三处同源，代理把旧值登记进 `LEGACY_ENUM_VALUES` 继续收）；2026-09-30 取消 `welcome`、2026-10-19 换成三步教程（flow v3，ADR 0136）即照此办理——**升级后旧版留下的已完成 / 已跳过 / 进行中 / 暂停 / 未开始一律迁回新手态（`not_started`、`welcomeSeenAt` 清空、`hintSeen` 保留），把新教程自动看一次，只一次**（2026-10-21 用户裁决，ADR 0136 修订，覆盖此前「已完成 / 已跳过的不被打扰」；迁移纪元为 flow v4——被 v3 代码读过并写回的旧 blob 也要迁；2026-12 换成故事线新手引导，flow v5，ADR 0229，同样迁一次）；之后完成 / 跳过照常是终态。跳过是 `skipped`，绝不伪装 `completed`。**Windows 卸载后重装同样迁回新手态**（2026-10-21，ADR 0136 修订二）：NSIS 卸载器在非 `/UPDATE` 时写 `%APPDATA%\Tavotto\reinstall-marker`，启动后 `autoOpen.ts` 问 `GET /api/onboarding/reinstall`，为真则 `onboardingStore.resetToNewcomer()` 再 `POST …/ack` 删记号（读不删、处理完才 ack）；应用内更新不写记号、macOS / Linux 无此行为；看护 `reinstallMarker.test.tsx`、`tests/test_reinstall_marker.py`、`tests/test_nsis_template.py`。
* **入口共用 `lib/onboarding/tutorial.ts`**（`tutorialEntry / runTutorialEntry / storyStationDone / leaveStory /
  finishStory / resetHints`）：主页、全部项目、顶栏更多、命令面板、设置常规、画布空态、顶栏胶囊。
  **不许在入口里判状态**。入口动作本身**不打开用户的项目、不发请求**：只改 onboardingStore 并打开引导层；接引擎的舞台
  由引导自己经 `/api/onboarding-stage/*` 打开随包示例的独立副本（ADR 0229 §3a），不碰用户的项目、最近列表、默认项目与已有连接。
  示例项目（ADR 0039）是另一件事：`openSampleProject()` / `resetTutorial()`（「重置示例项目」）走
  `projectStore.adoptOpenedProject(status, { prepareDocument })`——与打开任何项目同一条认领链路；
  示例画布的 documentId **必须**是 `metadata.document_id`（T-106）；同一项目里再开不走认领；**onboarding 一个字段都不碰**。
  **手里就是示例画布时，打开 / 重置都先 `suspendAutosaveFor` 再调 API**：重置会清磁盘槽位、打开可能
  因资源升级换副本（新项目 id → 走认领，认领第一句就是把当前文档冲刷落盘），不挂起的话旧布局会在
  同一个 documentId 下落回槽位、装回来的还是它；换到示例画布时 `switchDocument` 自动恢复，
  没换文档 / 没做成就 `resumeAutosave` 接回。
* **主页两版只按 onboarding 状态分（2026-09-26）**：`lib/onboarding/tutorial.homeVariant(status)`
  是唯一判据——`completed` / `skipped` → 老手版，`not_started` / `active` / `paused` → 新手版；
  **不另设标志、渲染主页不写任何东西**（派生出来的版式不许回写偏好）。新手版 = 一句大问题 + 拖放区（本身就是导入动作，`data-home-import`；两张入口卡那一版没有拖放卡，保留黑色主按钮「导入我的脚本」），教程入口
  （`runTutorialEntry('picker')`，锚点 `tutorial-entry`，暂停过的显示「继续」）降为次按钮「用示例体验」
  （三步说明卡与提示条已删，拖放区标题本身就是说明；两版共用一个 `DropZone`）。**2026-10-07 设计刷新（审计 §4.2）**：
  拖放区静态时是一张普通 `ui/Card`、只有带文件拖进页面才是接收态（`ui/dropZone`）；两颗 CTA 是 `size="lg"`、一屏一颗
  填色主按钮；老手版标题下是一句叙事句，句中两枚 24px chip（`data-home-chip="recent"` 直接打开最近一个仍存在的项目、
  `"script"` = 导入），整句经 `Trans` 进翻译；两版的最近项目都是 Card interactive 网格（`RecentProject` 不带画布数据，
  缩略图格是画布灰上的文件夹图标）。老手版的「使用示例
  脚本试试看」走 `openSampleProject()`：同一条认领链路打开
  示例项目，**onboarding 一个字段都不碰**、不记 `tutorial_started`——否则一次「看看示例」就把
  `completed` 改回 `active`，下次回主页又成了新手版。「重新开始教程」照旧在「全部项目」视图、帮助菜单、
  命令面板、设置里。新手版的教程入口不依赖后端的教程资源（引导的离线退路是随包快照），总是可用；只有老手版的
  示例按钮在资源坏了（`available: false`）时多说一句「请重新安装」，正常时不说「已内置」。
* **故事线新手引导（2026-12，ADR 0229，取代 0136 的三步演示层）**：入口层 `components/onboarding/StoryHost.tsx`（只由
  `App.tsx` 挂；试用页与 MCP 画布的入口闭包里没有它，看护 `embeddedNoTutorial.test.ts`、`story/storyEntry.test.ts`），
  引导本身 `components/onboarding/story/`。开始 = 第一站点「继续」（`storyStationDone`，头一次记 `tutorial_started`）；
  一站做完（`tutorial_step_completed`，step_id = 站名）只在点「继续」**离开**这一站时记（`storyModel.stationLeft`；脚本站
  「选来源」→「打开并运行」是同一站里换屏，只交 null、不记完成），同一站一轮只记一次；
  两条路互斥（`stepIds.STEP_ROUTES`，与 `storyModel.routeFor` 同源），完成历史按「前一站已走过（精修站可跳过）」归一
  （`normalizeHistory`）：任一条路的中途历史、返回第一屏换了来源留下的两路独占站都原样保住，乱序 / 跳着记的逐条丢掉；
  收尾主按钮 `finishStory(intent)` 记完成（`done` + `tutorial_completed`）并做真实的第一步，进引导前开着项目的走「回到〈项目名〉」
  （`finishStory(null)`，项目原样开着）；「跳过，直接进入工作台」`leaveStory()`。三步教程的演示层（`demoFigure.json`、生成脚本
  `gen_tutorial_demo_figure.py`、它的同源看护用例、Demo*Step / Tutorial* 组件）已删。
* **按任务触发的提示 `layout_page_bounds`（P04，2026-10-20）**：第一次因第二张图进来而**进入多图排版**
  （`store/workspace.startWorkspaceModeSync` 发唯一一枪 `workspace.entered_layout`，无 payload；换文档 / 切画布 / 删光 / 启动恢复
  的切换不发，所以「启动时恢复到 layout」不触发）→ 一条非模态说明「白色纸面就是导出的
  Figure 尺寸，单栏 / 双栏宽按当前规范」，**落在右栏底部**，不盖住对象名（`components/inspector/PageBoundsHint`，一颗「调整」）；对话框开着、反馈卡 / 失败卡在场时不画也不走表。
  规则：① 带锚点的提示（`hints.ANCHORED_HINTS`）不进通知轨，仍占 `useHintStore.current` 这一个槽位，与轨上的提示互斥不叠；
  ② 锚点判据读 store（`hints.anchorAvailable` = `uiStore.rightOpen`），不读 DOM；锚点不在（右栏收起 / 窄屏抽屉互斥收掉）
  **不出现、也不记看过**，已出的随右栏收起一并收掉（`startHintEngine` 订阅 uiStore）；③ 看过记在 `onboardingStore.hintSeen`
  （本机、跨项目、跨重启；`resetHints` 清）→ 每台机器一次，关掉后不重现；④ 教程进行中不出；⑤ 发射点在重新选中那张图**之前**，
  先到先占槽位（否则 `panel_editable` 抢走）；⑥ 悬停 / 聚焦不走表，reduced-motion 下关闭即卸载。**没有新增遥测**。
  看护：`lib/onboarding/hints.test.ts`、`components/inspector/pageBoundsHint.test.tsx`、`activity.test.ts`。
  已评估**不做**：「选中多张 → 组合成 Figure / 进入排版」——活动信号里「多选」与「导入多个文件」不可区分
  （`selection.changed` 只有 count；导入是 `figure.added_to_layout` / `project.opened`，不带来源），P04 明说导入多文件≠组合意图，
  没有干净信号就不做；多选对齐 / 分布由选区旁的浮动栏自己说（`multi_select` 2026-12-28 起不再触发，id 保留），问题定位 / 修复入口由既有 `problem_found` + 问题抽屉覆盖。
* **动画卡提示（2026-11-10，ADR 0177）**：藏起来的手势用窗口右下角一张会动的小卡教（`components/hints/HintCard` + `scenes.tsx`，
  舞台来自 `vendor/stageshow`，整块按需加载）。规则：① **看到笨办法才出**（画布跑偏停手 2 秒 / 排版里拖边改了图幅 / 30 秒内挪 3 次对象；第二层：手走直线 / 跟吸附较劲 / 一点一点挪 / 旋转差一点，
  全表（三批共 12 条，含评估后不做的两条及理由）在 ADR 0177；一次拖动**先判具体的、都不是才算一次「挪」**），
  **自己用过一次就算学会、永不再提**；每条最多 2 次、隔 20 小时，每次启动最多 2 张，点 × = 别再提，到时收起 / 场景变了收起不算；
  ② 账在 `onboardingStore.hintStats`（`hintSeen` 仍只管一句话提示），「操作提示」开关 `hintsOff` 两类一起关，`resetHints` 两本账一起清；
  ③ 与一句话提示共用 `useHintStore.current` 一个槽位，轨上不画卡片种类（`isCardHint`）、活动区照播；④ 不出的原因一律**不记账**；
  ⑤ **场景里每个动作必须和真行为一致**，胶囊文案用真画布同一条译文、键帽用 `ALT` / `MOD`——改了手势先改场景；
  ⑥ 新增一张卡 = `HINT_KINDS` + `CARD_HINTS` + `CARD_TIER` + 场景 + 两种语言的 `hints.<kind>` + `e2e/fixtures.ts` 的 `CARD_HINTS`
  （e2e 默认把卡片记成学会了，否则它会在别的用例里冒出来；`e2eFlowVersion.test.ts` 看护）；⑦ 卡片与反馈卡、图渲染失败卡（`RenderFailureCard`，让位顺序 反馈卡 > 失败卡 > 动画卡）同角：它们在场让位，
  属性栏收起时抬到通知轨之上；⑧ `vendor/stageshow` 原样不改，唯一的本地改动是 `keys.tsx` 的键帽表用 `MOD` / `ALT`（升级按上游同名文件替换后重打这一处；出处、提交号与许可在 `THIRD_PARTY_NOTICES.md`），只许从 `components/hints/` 引用。**没有新增遥测。**
  看护：`lib/onboarding/hintCards.test.ts`、`components/hints/hintCard.test.tsx`、`e2e/hint-cards.spec.ts`。
* **引导层的边界**（`StoryHost`）：portal 到 `body`、`z-overlay`（对话框压在它上面），打开期间 `#root` 加 `inert`；层里的按键
  不冒泡到 window（工作台快捷键不在看不见的画布上生效）；系统拖进来的文件拒收（`dropEffect = 'none'`，不读
  `DataTransfer.files`）只说一句，主页的 `onNativeFileDrop` 在引导层开着时也不认（第二道闸）。**匿名统计询问开着时
  （`telemetryStore.askOpen`）只铺底色、不挂引导、不进场、不抢焦点，表态之后才开始**；「有新版本」对话框本身让位于统计询问，
  之后照常压在引导层上面（与旧教程层同一规则）。新手态（没开始过、`welcomeSeenAt` 空）且启动后停在主页才自己出现，只一次——
  **不再看有没有自己的项目**（升级的老用户被迁回新手态后走同一条路径）；上次停在引导中途的再出现一次（从第一站重走，舞台副本不跨启动保留）。
  **`welcomeSeenAt` 只在用户做了选择时写**（在第一站点「继续」/「跳过，直接进入工作台」/ 收尾 / 关掉顶栏「新手教程」胶囊 `TutorialChip`），`openStory()` 只显示不写——关窗、退出应用不算选择（2026-10-30，ADR 0136 修订，ADR 0229 沿用）；启动即进项目的新手态不弹整页，顶栏出 `TutorialChip`（看护 `tutorialChip.test.tsx`）。
  e2e 的 `noProject` 用例由 fixture 默认记成「欢迎页已出现过」，测教程的 spec `test.use({ firstRunWelcome: true })`。
* **锚点是稳定的 `data-*`**：`data-onboarding-anchor="export | export-scope
  | tutorial-entry | help-tutorial | settings-tutorial"`、`data-object-id`、`data-card`、`data-rail`、
  `data-issue-row[data-issue-rule][data-issue-object]`、`data-multi-selection-context-bar`、
  `data-element-svg`（+ manifest bbox）、新手引导的 `data-story-host` / `data-story-step` / `data-story-{next,leave,option,…}`、
  `data-world-transform`（`CanvasStage` 唯一的世界变换节点，
  教程不用它，e2e 靠它量视口有没有被还原——`e2e/nav-audit.spec.ts`，2026-09-06 审计 T01）、
  `data-status-live`、`data-fast-edit-live`、`data-dialog[="<名字>"]`、`data-dialog-close`、
  `data-overlay-svg`、`data-inspector-panel`、`data-prop`。
  **aria-label / 文案 / class / ARIA role 都不能当选择器。**
  改了引导这些属性要同步 `components/onboarding/storyHost.test.tsx`、`story/storyOnboarding.test.tsx` 与 `e2e/story-onboarding.spec.ts`（`data-world-transform` 同步的是
  `nav-audit.spec.ts`）。
* **指代一个具体单例，就不许用「取第一个匹配」（issue #307）**：`querySelector` / `.first()`
  配一个不唯一的语义（role / class / 裸标签 / 本地化文案），赌的是「以后不会有人在它前面插一个
  同类」——那个赌注在写下的当天是对的，一直对到某个无关的改动插进来为止（PR #296 已经输过一次）。
  扫集合（`querySelectorAll`）、同质列表里「随便哪一行」（`[role="treeitem"]).first()`）、
  谓词（`el.closest('[role=dialog]')`）、把一次扫描限定进某个容器（`AxeBuilder.include`）不在此列。
  这一族的锚点：
  - **`data-dialog` = 共用对话框外壳**（`components/ui/Dialog.tsx` 的 `RD.Content`），
    `anchor` prop 给它一个名字（`data-dialog="export"` = 导出对话框）。`role="dialog"` 在这个
    应用里有**五个**产出点（本组件、`canvas/QuickEdit.tsx`、`onboarding/StoryHost.tsx`、
    `components/VersionDialog.tsx`、`playground/PlaygroundApp.tsx`），所以
    `querySelector('[role=dialog]')` 拿到的是「排在最前的那个」——旧的 coachmark 教程 e2e 被迫
    写成 `:not([data-onboarding-coachmark])` 就是撞过的证据（新手引导认 `data-story-host`）。
  - **`data-dialog-close` = 对话框右上角的关闭按钮**（同一个文件的 `RD.Close`）。
    它的 `aria-label` 是 `actions.close` 的译文，换语言就选不中。
  - **`data-overlay-svg` = 画布覆盖层 SVG**（`canvas/OverlaySvg.tsx`）：选中描示、参考线、
    手柄都画在它里面。以前拿那个「不吃指针事件」的工具类 `pointer-events-none` 当选择器
    ——CSS class 是排版手段不是标识。本文件从 2026-09-14 起可以写出完整类名（扫描面收到
    `web/src`，见 `docs/rules/frontend/verification.md`）；`OverlaySvg.tsx` 里那段注释**仍然**拆着写——它是 `.tsx`、
    在面内，实测把 `web/src` 里 40 处真实用法全中和掉之后，一句注释就能把规则吊在产物里。
  - **`data-inspector-panel` = 右侧检查器栏**（`components/inspector/Inspector.tsx` 的 `aside`）：
    左抽屉（`data-left-drawer`）、版本面板、快捷任务卡也都是 `aside`。
  - **`data-prop` = 属性字段行**（`inspector/ElementInspector.tsx` 的 `FieldBlock`、
    `inspector/controls/TypographyControls.tsx` 的 `Anchor`，值一律从
    `lib/typography.propertyPathOf()` 出）：e2e 要走到字号 / 线宽输入框时用
    `[data-prop="fontsize"] input` / `[data-prop="linewidth"] input`，不是
    `input[aria-label="字号"]`。同一条规则在 `docs/rules/frontend/typography-capability-layer.md` 里已经写着，
    这里只是把 e2e 侧的落点点名。
* **`data-status-live` = 状态播报区**：`components/StatusBar.tsx` 的 `StatusToasts` 里那块常驻
  `aria-live="polite"` 的 sr-only 区，内容是 `uiStore.setStatus` 的 info 档（error 档在它旁边的
  `role="alert"` 里）。问「**应用刚说了什么**」的一律认它——`e2e/twin-axes-pick.spec.ts`（⌥ 轮换
  播报 `status.elementCycled`）与 `e2e/cross-tab-paste.spec.ts`（已复制 / 已粘贴）靠它。
  **`role="status"` 不是唯一的**：快速编辑那行常驻说明、素材库、导出面板、问题面板、设置页、
  onboarding 层…… 十几处都在产出，所以 `[role="status"]` / `getByRole('status')` 拿到的是
  「文档里排在最前的那个」，不是播报区。T06 给上下文条加的那行 `fastEdit.addedForEdit`
  排在播报区**前面**，就是这么把 twin-axes-pick 的判据主语从「刚播报了什么」换成「那行说明写着
  什么」的——产品行为完好，红的是判据。scope 在自己渲染根里的单测（如 `RegistryDialog.test.tsx`
  的 `host.querySelector`）可以继续用 role：那里主语唯一。
  看护：`lib/liveRegionSelector.test.ts` 用 AST 扫 `e2e/` 的字符串字面量，任何
  `[role=status|alert|log|marquee|timer]` 当选择器都点名——**活动区天生是复数且与 DOM
  顺序相关**，「the status region」这个说法本身不成立，所以这条规则是绝对的、豁免为零。
  `role=dialog` 那一族不进这条门禁：它还有「把 axe 扫描收进对话框」这类正当的限定用法，
  判不死，硬加只会逼出一张越来越长的豁免表。
  jsdom 单测**整片**不进（那 5 处此刻都对：三处 scope 在自己的渲染根里，两处只挂一个设置页
  组件），但门禁另钉一条**真的变了的交集**：`CanvasStage` 自带一块常驻活动区
  （`data-fast-edit-live`），所以挂载它的单测里「一次只挂一个组件、`document` 就是渲染根」
  **不再成立**——那些文件不许用活动区的 role 当选择器。今天这个交集是空的（3 个文件挂载
  `CanvasStage`，0 个这么写），两条规则的豁免都是零。
* **`data-fast-edit-live` = 「这张图刚为编辑加进文档」的读屏播报**：挂在 `CanvasStage`（两种模式
  都常驻），**不在上下文条里**——后者是进快速编辑那一刻才挂上的，活动区跟它一起插进来时就已经
  填好了字，那种「带着内容整个插入」的活动区各家 AT 很可能一声不吭。可见的那一份在
  `WorkspaceContextBar`，锚点 `data-fast-edit-added-note`，**不带 role**：一条提示不播两遍。
* 看护：`onboardingStore.test.ts` / `activity.test.ts` / `selectionStore.test.ts` /
  `lib/onboarding/{tutorial,hints}.test.ts` / `components/onboarding/storyHost.test.tsx` / `story/*.test.ts(x)` /
  `components/home/HomeView.test.tsx`（两版判据、示例入口不改状态、教程入口不依赖资源）/ `e2e/home.spec.ts` /
  `e2e/story-onboarding.spec.ts`（首启自动出现与跳过、v4 老用户迁移、数据路走到收尾并做真实第一步、接引擎的精修、1024×680 + reduced-motion 的布局、axe）。jsdom 里所有盒子都是 0×0：依赖布局的判据放 e2e。

## 速查表原要点（2026-09-25 迁入，#608）

`web/AGENTS.md` 那一行的「必守要点」从这天起只留索引（Codex 自动拼接的 32 KiB 上限，#608）。
下面是当时写在那一格、而本文上面没有逐字出现的要点，原文照搬、一字未改；
它们与上文同等有效，改规则时一并改这里。

- 活动信号闭集、一个 action 一个发射点
- step id 是持久化格式
- 四个入口共用 `tutorial.ts`
- 锚点是稳定 `data-*`（清单在细则里）
- `data-status-live` 是唯一的播报区、`[role=status]` 绝不当选择器
* **「新功能」卡（ADR 0254）**：升级后第一次进工作台时居中出现一张，**每页一项**新功能（人人能用的在前、Pro 的在后）：会动的示意 + 标题 + 一句话。**多页不带跳转**：只有「下一项」，末页「完成」；**只有一页时**才是「暂不」+ 跳转主按钮。
  介绍什么、该不该出只在 `lib/featureAnnouncement.ts`（`CURRENT` 按页序排，没有就写空数组）；外观只有 `components/announce/FeatureCard` 一副；
  时机只在 `FeatureAnnouncementHost`。规则：① 每项只出一次，卡片打开就把整张各页一起记账（`tavotto.announcement.seen`，存不下就不出）；② 用工作台的第一天算新用户，
  不出并记成看过；③ 让位给一切对话框、新手引导与统计询问，等它们关掉；④ 用户已经在界面上点了或按了键就不打断，下次启动再说；
  ⑤ 单页的主按钮只把人带到功能那里，不改文档；有没有 Pro 都出，用不了的主按钮是「了解 Pro」（`usable`）；⑥ 示意里的动作与真行为一致，场景放 `components/hints/`（stageshow 只许从那里引用）并按需加载；
  ⑦ 没有遥测；⑧ 统计要重新同意时占最后一页（`telemetryStore.askInCard`，规则见 `docs/rules/backend/telemetry.md`）。换介绍 = 改 `CURRENT` + `AnnouncementId` + e2e 夹具 `CURRENT_ANNOUNCEMENTS` + 场景 + 中英 `dialogs:announcement.<id>.*`。
  看护：`components/announce/featureAnnouncement.test.tsx`。
