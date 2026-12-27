# UI 视觉纪律

> 原文出自 `web/AGENTS.md`「UI 视觉纪律」（2026-09-17 指导文档治理时迁出，正文逐字未改）。
> 这里是这一主题规则的**唯一全文**；`web/AGENTS.md` 只留速查行。改规则改这里，并同步那一行。
> 看护用例（`web/AGENTS.md` 那一行原「看护」格，2026-10-23 迁入；速查表不再列用例，加用例改这里）：`components/ui/foundation.test.ts`、`ui/notice.test.tsx`、`e2e/notice-no-push.spec.ts`、`components/settings/themePreference.test.tsx`、`e2e/theme.spec.ts`、`components/ui/summaryRow.test.tsx`、`components/ui/keyboardPrimitives.test.tsx`、`lib/motion.test.tsx`、`components/ui/icons/motion.test.tsx`、`src/tokenContrast.test.ts`、`iconography.test.tsx`、`e2e/contrast.ts`、`components/canvasToolbar.test.tsx`、`e2e/canvas-toolbar.spec.ts`、`e2e/topbar-narrow.spec.ts`、`lib/keymap.test.tsx`、`canvas/overlayGrammar.test.tsx`、`src/statusErrorActions.test.ts`

<!-- agents-route
sheet: web/AGENTS.md
order: 300
改到: `components/ui/*`、`src/index.css` 的 `@theme` 与暗色值表、`lib/theme.ts`、图标、设置窗口排版、工作台结构
主题: UI 视觉纪律 → `ui-visual-discipline.md`（全文 `docs/ux/DESIGN_CONSTITUTION.md`）
必守要点: 尺寸 / 层级 / 颜色只走语义 token（纸两套同值）；卡只经 `ui/Card`；同类控件第二套先删
-->

全文是 `docs/ux/DESIGN_CONSTITUTION.md`（Paper × Instrument；2026-09-11 Visual
Consolidation Session 1 定稿），值在 `src/index.css` 的 `@theme`，门禁
`components/ui/foundation.test.ts`（类名字面量：像素圆角 / 像素字号 / ink 透明度 hover /
数字时长 / 手拼大写小标题 / 预设投影 / 第二套复选框与开关 / `variant="outline"`）。
这里只留一段速记：

**2026-09-30 重设计（宪法第二十五节）**：灰色桌面 `bg` 上放顶栏 / 左轨 / 停靠抽屉，作品在一块白色圆角工作面板
（`data-work-panel`：画布标签 + 画布 + 属性栏）里；画布灰铺到面板边缘。左轨写短名（`rail.short.*`）。带字的按钮与分段控件是胶囊，
次按钮灰底无边；链接是灰字；品牌蓝 #5A92E5 压深两档当 accent / sel。下面是此前的速记，与第二十五节冲突处以第二十五节为准。

**2026-12-23 按钮材质：哑光纸面（宪法第五节「按钮材质」，取代 12-22 的拟物键帽）**：全产品一副，没有渐变；primary 哑光墨色 / secondary 纸面 + 1px 细边 + 下沿一线纸厚 / danger-tinted 浅红 + 1px 红边
（`.btn-primary` / `.btn-key` / `.btn-danger-key`），ghost / danger 按下出凹槽（`.btn-quiet`），分段是 `.seg-track` / `.seg-thumb`，可编辑框是 `.field-well`（微凹）。明暗过渡一律用内影、不用渐变；力度「不打扰但精致」，不要加重。都在 `index.css` 的 components 层（工具类盖得过），
投影走 `--tw-shadow` / `--tw-inset-shadow` 槽位、三态层数逐层对应；材质 token `--btn-*` 浅深两套 + `[data-on-paper]` 写回浅色。改材质值跑 `tokenContrast.test`（三态字对 ≥4.5:1）。

**2026-10-07 token 分层与暗色主题（宪法第二十八节）**——与下文冲突处以它为准：颜色只经语义 token——界面代码（components / canvas /
playground / mcp / embedded / onboarding、App / main）不写 hex / `rgb()` / `hsl()`、不写 `bg-white` 这类颜色类、`color-mix()` 不调 ink（`foundation.test`
三条门禁；文档数据 / 遮罩 / 第三方品牌色按文件带个数豁免）；墨底上的字 `text-surface`；遮罩从 shadow 派生（`bg-shadow/N`、`--color-scrim`）；
投影只读 `--color-shadow` 与 `--color-shadow-edge`（Tailwind 内联投影串）；浮起的那一块（分段 thumb、开关钮、选项格选中）`bg-thumb`。
**纸**（`--color-paper` / `--color-paper-ink`：画布页面、图的缩略图底 `bg-paper`、纸上的网格 / 棋盘格 / 占位字）两套主题同值，图不反相；
快速编辑给当前那张图垫一张同框的纸；直接坐在纸上的界面（空画布提示）垫 `bg-paper-chrome`（浅色透明、暗色面板色）。暗色值表在 `index.css` 末尾，媒体查询（没选浅色）与 `[data-theme='dark']` 两段逐字相同；
外观偏好在设置 › 通用 › 外观（跟随系统 / 浅色 / 深色，`uiStore.setTheme` → `lib/theme.applyTheme`，本机 `tavotto.ui`）。
把 token 量进 JS / canvas 并缓存的地方（`canvas/Rulers` 的 `readInk`）以 `lib/theme.useEffectiveTheme()` 为缓存键——它跟 `data-theme` 与系统外观，
换主题当场重画；按挂载量一次、永不失效的缓存会留旧色（Codex #834，`canvas/rulers.test.tsx`）。
`tokenContrast.test` 把浅色的每一对字 / 底在暗色里再断言一遍；`DESIGN.md` 的「### Dark」表由 `designMd.test` 对拍；真浏览器
「切了主题计算色真的变了、纸仍是白」由 `e2e/theme.spec.ts`（`@feature:settings.appearance`）量。

**2026-10-07 属性栏与画布栏（宪法第二十六节末）**：属性栏是一张行网格（`Row labelWidth="grid"`：标签 `--insp-label` · 控件 full / half ·
20px 常驻状态槽），恢复钮在槽里、修改点悬挂在标签左 8px（部分修改空心环）；三级标题 32 / 24 / 32；一屏只有节间一条发丝线；折叠只有
SummaryRow / GroupToggle / Details；身份头固定两行；`ColorField` 在属性栏里带可编辑 hex 与取色面板（`ColorFieldContext`）、`disabled` 是真禁用；
OptionGrid 与 Segmented 同皮；说明条只有 `Notice`；页签 属性 | 画布 | 助手。

**2026-10-07 设计刷新 · 基础层（宪法第二十六节）**——与下文冲突处以它为准：墨阶 ink-2 `#4a4842` / ink-3 `#6b6860`（所有底色 ≥4.5:1）；
暖石亚麻中性面（桌面 `#efede8` / 画布灰 `#f6f4ef` / field `#f3f1ec`）；**圆角族 xs 4 / sm 6（含分段滑块）/ md 8（28px 按钮、分段外槽、行、框、菜单项、说明条）/ lg 12（卡、菜单与 popover
外壳、多行浮动面板）/ panel 16（对话框、工作面板、助手输入框、命令面板）/ full（32px 主动作按钮、图标钮、chip、toast、单行浮动条）**，外层 = 内层 + 内边距；
字体角色十个（新增 `type-display` 24 / `type-heading` 17 / `type-reading` 13·1.6；`type-title` 600；`type-caption` 12 / ink-3）；控件高 28 + `lg` 32
（对话框页脚 / 页面 CTA）；投影全部 `color-mix(var(--color-shadow) N%)`，`shadow-card` **只在 `ui/Card`**，画布纸面用 `--shadow-page`；状态色一个锚点派生
`-surface` / `-border` / `-content`（字用 content），旧 `*-subtle` 是别名；z-index 只用 `z-sticky … z-onboarding` 九档 token；焦点环 offset 2、指针操作之后的程序化 focus 不画环（`lib/inputModality` 给 `<html>` 记 `data-input-modality`，`index.css` 在 `pointer` 时关 `:focus-visible` 的 outline；只有 Tab / 方向键 / Home / End / PageUp / PageDown 算键盘，Enter / Space 不算）、
插入点 accent；滚动条 6px、只在悬停 / 内含焦点时出现；加载只有 sweep / 静态骨架 / shimmer / 转圈（禁呼吸动画——唯一例外是改图助手的思考小球，ADR 0165；`ui/ProgressBar` 是点阵（ADR 0168）：12px、未完成稀点 / 已完成密点、同色，canvas 按物理像素画，几何只在 `lib/dotProgress.ts`；不确定态一段密点来回扫）；光标一律箭头（可拖的卡用抓手）。
新原语：`Card`、`Notice`（恢复）、`StatusPill`、`dropZoneClass`（拖放接收态：静态不画、拖入才是 1px accent 虚线 + accent-subtle + 外发光）、`FormSection` + `FieldGroup`（`SettingRow layout="balanced"`）、EmptyState v2、`listRowClass({ size })`
+ `rowMetaClass` + `dropLineClass`、`useRowMenu` + `RowMenu`（⋯ / 右键 / ⇧F10 同一份菜单）；Dialog 宽度 sm 400 / md 480 / lg 560 / xl 760 / shell、
页脚 `{ start, secondary, primary }` 三槽、页脚按钮一律 `size="lg"`（胶囊）且次按钮是 `secondary`（描边）、浮动毛玻璃页脚、`onEscape`（Esc = 安全答案）、栈底才画遮罩；**每个上下文一颗主按钮**；**主按钮例外（维护者 2026-11-24 批，ADR 0206 §三）**：助手里除「发送」外，**最新一张待确认修改方案卡的「查看」**也是实心；更早的卡
（后面还有更新的待确认卡）降为次级——待确认卡带 `confirm`（对数轴下限，ADR 0206 修订 2026-11-26）时，一句问话 + 主按钮「一起改」/ 次级「不改」（`data-change-plan-confirm-log`）取代「查看 / 直接应用」，主次规则同上；一屏至多这两颗主按钮，判据是 `changePlan/ChangePlanTranscript.tsx` 的 `useLatestReadyKey` 算出的 `latest`（助手面板与改脚本会话按时间穿插排，一键排版的整版卡也参与）（`data-change-plan-view` 的 `data-variant`）；对话框页脚的破坏性动作是
`Button variant="danger-tinted"`（浅底危险胶囊，永不实心红）；按钮层级的稳定判据是 `data-variant`。门禁全在 `foundation.test`（含逐页阶段的 `LATER_PHASE` 豁免）。

**2026-10-07 改图助手重做（宪法第十八节「2026-10-07 重做」小节）**：转录是一段对话而不是一轮一张卡——用户消息右对齐气泡（超 3 行折叠，hover 出复制 / 重新发送），
助手回答不装卡、`type-reading` ink；过程折成一行「已思考 Ns · N 步」的环境行（耗时来自 `AiEntry.at` / `AiSession.finishedAt`，缺了不说），
改了脚本是唯一带边框的显著卡（`DiffView`：文件头 + hover 替换计数的操作 + 22px 行 + 4px 变更条 + 行号 + 词级高亮）；代码块无边框 + 语言 + 复制 +
`--color-syntax-*` 语法色（/try 的 Code Sheet 共用）；回答里的链接 accent 是「链接灰字」的唯一例外；输入框 42px 胶囊 ↔ 两行两态、聚焦只加深到
border-strong、上方玻璃上下文带（目标 · 作用范围 chip）、工具行两颗模型 / 推理强度胶囊、26px 圆形发送 / 中止（交叉淡化不缩放，进行中 1px 轨道）；
任务历史是 320px 弹层；错误是 danger `Notice`（一行中性提示，2026-10-16 起，见「说明条与不推挤」）+ 重试。600 字重在 `ai/Markdown`（h2 / h3）与 `ai/DiffView`（「已修改」）有带个数的门禁豁免。
选择器认 `data-ai-*`（`data-ai-input` / `-composer[data-layout]` / `-context` / `-target` / `-pill` / `-user` / `-process-toggle` / `-step` /
`-diff` / `-revert` / `-code` / `-history` …）。

**助手与历史的操作（2026-12-22 用户批准）**：回车发送、Shift+回车换行，输入法组字中的回车不发送；输入框有未发送内容时点画布元素不跳「属性」。历史行删除在原行确认：只把右侧图标换成「取消　删除」（`data-ai-history-confirm`），
状态与时间不动、行高不变，焦点落「取消」；不许换掉整行、不许放比行高大的按钮。看护：`assistantDraft.test.tsx`、`historyDeleteConfirm.test.tsx`、`uiStore.test.ts`。

**改完只留三样（2026-12-22 用户）**：改成功（含已回滚）的一轮 = 一句结论 + 改动卡 + 一行状态（`data-ai-finished`）。结论取最后一条回答的第一段（`splitConclusion`：标题略过、冒号引子连下一段、
有代码围栏不拆），其余文字、中间的话、思考与动作、执行记录都收进那一行，点开可看；执行器名在悬停里。只回答没改 / 失败 / 运行中不折。模型一侧同时由 `ai_prompt_pack.V2` 与内置 `SYSTEM_PROMPT` 要求收尾一句话——
界面这层不指望模型听话。看护：`assistantTranscript.test.tsx`「改完只留三样」。

**长路径 / 长文件名只有一种省略：中间省略（2026-12-10）**——放得下完整显示，放不下保开头与结尾、中间「…」（像手机号遮中间），不许尾部截断（`truncate`）或 `dir="rtl"` 左截断来显示路径与文件名。唯一出处 `ui/MiddleEllipsis`（`kind="path"` 按分隔符断开、最后一段完整；`kind="name"` 尾部带扩展名）+ 算法 `lib/middleEllipsis`；句中嵌路径用 `PathSentence`；全文放 title。看护：`lib/middleEllipsis.test.ts`、`ui/middleEllipsis.test.tsx`。

白色 surface；层级靠留白 / 字号 / 轻微背景差，
边框只给区域边界、选择状态与浮层；可编辑框是 `field` 底、静态无边（聚焦 accent 边）。**持久表面里只有
「真的是一张卡」的东西有投影（`--shadow-card`：素材卡 / 诊断卡；助手的会话卡与任务行 2026-10-07 起撤了卡），浮层用 `--shadow-pop` /
`--shadow-dialog`；改图助手输入框是浮在对话流上的玻璃（`--color-glass` + `backdrop-blur-lg` + `--shadow-composer`）**
（宪法第二十二节，2026-09-15）；画布上的浮条用画布浮层玻璃 `glass-chrome`（2026-12-14，宪法第二十二节：玻璃上的字最浅 ink-2、错误 toast 实底、淡入淡出只做在玻璃元素自己身上）。修改方案弹窗的对比玻璃（`changePlan/GlassCompare` + `lib/glassLens`，2026-12-22）是唯一做折射的地方：中间逐像素原样、位移不折返、窗口不切字。
radius（2026-10-07 起，见上）：`xs` 4、`sm` 6、`md` 8（行 / 输入框 / 说明条）、`lg` 12（卡片 / 浮层外壳）、`panel` 16（对话框 / 工作面板）、`full`（带字的按钮 / 图标钮 / 分段）；
Tailwind 自带的 xl 以上已清空。UI 字号 11-14px（`xs/sm/base/lg`）、六个 `type-*` 字体角色；
控件高 28px、树行高 28px、图标点击区 ≥28px。交互面三档 token：`surface-hover` <
`surface-active` < `selected`（ink 4% / 8% / 12%，selected 是 hover 的三倍；轻 tint + 字重，不靠深灰块）。主按钮近黑色
（`bg-ink`）；按钮四档 primary / secondary / ghost / danger；蓝色只用于选择 / 焦点（链接是灰字，2026-09-30）；
每个上下文最多一个填色主动作（顶栏=导出、助手=发送、弹窗=确认）。禁用态一档 `opacity-40 +
cursor-not-allowed`；未选中复选框 / 单选边框 `border-control`（≥3:1；开关走 `switch-*`，关态柔边是用户 2026-12-15 定的）；焦点环
`focus-ring` 不透明。**跟着选中项走的指示物只有一份实现**（2026-09-14 二审 E2 / E3）：Tabs 的下划线与 Segmented 的选中底
由 `ui/slidingIndicator` 滑动（jsdom 量不到几何，用例要自己给 `offsetLeft / offsetWidth` 装值）；折叠
分组的展开走 `ui/Field.Reveal`（`usePresence` 保活退场那 90ms，所以收起后内容还在 DOM 里一小会儿）；
没写时长的 `transition-*` 默认就是 `--duration-fast` + `--ease-standard`（`motion.test` 守着）。
**Card 几何默认不变，`lift` 是登记豁免**（宪法第二十五节「Card `lift`」，用户 2026-10-15 裁决）：`<Card lift>` 在 hover / 键盘聚焦时 translateY(-2px) + scale(`--card-lift-scale`，默认 1.015、上限 1.02) + 阴影升到 `shadow-lift`（含 1px accent/20% 描边，不要外发光；用户 2026-10-16 选定整卡放大 + 描边），按下回落，

**对话框外框进度描边**（外部审阅分享，用户 2026-11-21，ADR 0187 §八）：`Dialog` 的 `edge` 槽挂 `ui/EdgeProgress`，铺满外壳、不占位、不接事件，给「进度不许撑高卡片」的场合用；不报 `aria-valuenow`、不出数字（ADR 0168）。爬升时长 `--edge-creep-*` 与停靠点只在 `index.css` 的 `edge-progress` 里，是进度节奏而不是界面动效，不进 motion token；合拢时长 `EDGE_SEAL_MS`（两档 slow）由组件内联给 CSS、调用方合拢闸同源。墨色混透明、不发光，蓝色仍只给选择 / 焦点。只此一处，内联 svg 豁免表登记 1 个。

**激活码胶囊与激活礼花**（维护者 2026-11-28，宪法第七节）：`license/CodeCapsule` 的模糊交叉淡化 / 落字 / 光标框回弹 / 「激活码不对」抖动，
与 `license/burst.ts` 的礼花（手写 canvas、经 `motion.tween`、只在这一次 `activate()` 成功时放）是登记豁免；关键帧与超出 token 的三个时长只在
`license/codeCapsule.css` / `burst.ts`，reduced-motion 下全部不播。看护 `settings/licenseRow.test.tsx`、`license/codeCapsule.test.ts`。

第二处登记豁免：改图助手的附件预览卡（`components/ai/AttachCards.tsx`，用户 2026-11-11 裁决，ADR 0175）：静止时略微倾斜（确定性角度序列）、悬停 / 聚焦摆正并 translateY(-2px)、`prefers-reduced-motion` 下不位移；只此一处，门禁按文件登记次数。
第三处登记豁免：改图助手输入框的弹性边（`components/ai/ElasticComposerEdge.tsx`，用户 2026-11-30，ADR 0175 修订）：拖着文件靠近时外框朝光标鼓起（≤ 6px、画在输入框外留白里、不碰布局），进框收拢，松手在落点轻陷回弹；手写弹簧（`elasticEdge.ts`），只在拖拽 / 回弹期间挂一层 SVG，静止时 DOM 不变；减少动态效果时整套不启动。内联 svg 豁免表登记 1 个。
第四处登记豁免：主页拖放区的点阵聚拢（`components/home/DotDropField.tsx` + `lib/dotField.ts`，用户 2026-11-30，ADR 0168 修订）：拖着文件时卡上铺稀点、光标附近按噪声阈值变密、松手一圈密点扩散；手写 canvas 动画、按物理像素画，只在拖动与波纹期间挂画布，静止时 DOM 不变；减少动态效果时整套不启动。
第五处登记豁免：一键排版预览浮层里的 stage view 小动画（`components/hints/QuickLayoutScene.tsx` + `quickLayoutScene.css`，用户 2026-12-10，ADR 0199 修订「示意预览」）：只有一个场景——四张预渲染的示例科研图先乱放（水平放正，没有旋转），光标点一下「一键排版」，每张图在 1000 ms（`--ease-snap`，相邻图错开 70 ms；两版图 560 ms 交叉淡入；超出 motion token 的时长只在这个 css 里）里过渡到求解器真排出的 2 × 2 网格，序号随后淡入，之后停住不循环（点舞台才重播）；沿用动画卡的舞台（`vendor/stageshow`，只许从 `components/hints/` 引用，浮层按需加载）。减少动态效果时舞台直接显示排好的终态，演示用的「一键排版」按钮与光标都不画、过渡全关。图是静态 SVG 资源（`<img>`），没有内联 svg 豁免。
reduced-motion 下只换阴影 / 描边，disabled / selected 不浮起；静止态写恒等变换（`translate-y-0 scale-100`）以免 none↔非 none 引发重排。只许首页项目卡（品牌位置）用，别处不开。
门禁 `foundation.test`（交互态位移 / 缩放仅 Card.tsx 一处）+ `foundationPrimitives.test`（≤2px 整数、缩放 ≤1.02）。
**键盘契约在原语里**（2026-09-14 apple-design 审计批次 1）：Dialog 打开后焦点
在容器、关闭钮 DOM 排最后；Segmented / Tabs 一个 Tab 停靠点 + 方向键；`keyboardPrimitives.test`
与 `foundation.test`（`role="radio"` / `aria-haspopup` / disabled 写法 / `ring-accent/N`）守着。
**可编辑框只有一副**（`ui/fieldBox.ts`：`field` 底、无边，聚焦 accent 边；TextInput / NumberField / Select /
SearchInput / `inspector/controls/PickerTrigger` 共用；批次 2，形态 2026-09-15 参考 Codex 改成只换底色）；带样张的取值选择器一律 `Popover + PickerTrigger + OptionGrid`
（`onPick` 收弹层、方向键漫游不收）；数值与单位 `formatQuantity`；token 配对对比度由
`src/tokenContrast.test.ts` 守着（焦点环 / 控件边界 ≥3:1，要读的字 ≥4.5:1）。文字对比：
`ink-2`/`ink-3` 均 ≥4.5:1（文字选区上也算：`::selection` 把选中的字换成 `ink`，纸上改字的选区自己定不透明的底 `paper-selection` / `-deep` 配纸墨（`lib/canvasSelection`），宪法第二十八节），`ink-faint` 仅装饰 / 禁用——装饰记号（`当前 → 要求` 的箭头、
`状态 · 时间` 的间隔点）必须 `aria-hidden`：e2e 的自算对比度尺子（`e2e/contrast.ts`）只放过
「aria-hidden **且**自己的文字里没有字母数字」的元素，其余用 `ink-faint` 的字照样量、照样红
（折叠 summary 是要读的字，用 `ink-3`；未选中的分段标签用 `ink-2`——2026-09-30 起分段槽叠在灰桌面上，ink-3 不到 4.5:1）。选中态不只靠颜色（字重 / check /
形状变化）。下拉的记号只有 chevron-down。支持 `prefers-reduced-motion`。
Document 字体（Times）与 UI 字体严格分离。

设置窗口（Session 5 / 6，2026-10-07 修订）：`SettingsDialog` 1000×680、`Dialog chrome="shell"`、导航 200px（顶上 28px 搜索，
`settings/settingsRegistry.ts`；项 30px / 13px / 8 圆角，选中 600）四组（`NAV_GROUPS`）、内容模式 `CONTENT_MODE`（normal 一列居中
最大宽 680 / wide 铺满）、每页一个页头（type-heading + 一句说明；钻入页是面包屑）；一行设置是
`settings/SettingRow`（标题列弹性 + 控件列定宽 240、normal 48 / compact 32、`control="fill"`
整行宽、`below` 跨两列的 fill 行；**控件对齐 28px 的标题行而不是整行中线**，`description` / `status`（只放文字）/ `illustration`
都在标题列），分组 `ui/FormSection` + `ui/FieldGroup`（组里的说明条是 `ui/Notice`，原地展开的是 `DiagnosticDisclosure variant="row"`）；
页面不带外层 gap（`display: contents`），分区间距由外壳给。样式 / 规范页是「一行库（一个 Select + ⋯）+ 编辑器」，规范页顶部
「正在使用」组（四栏关键数 + 跟随更新），可编辑那份有吸底保存条；`CopyButton` 建在 `Button` 上；
键位提示用 `ui/Kbd`。细则在 Design Constitution 第十二、十三节。**用例里渲染任何含
`IconButton` 的设置页要包 `TooltipProvider`**（与 RegistryDialog.test 同一写法）。

公共 primitive 只在 `components/ui/`：Button / IconButton（长得像按钮的 `<a href>` 用 `ui/buttonClass` 取同一份外观，不手写按钮类名）、TextInput（框内 `suffix`）、
NumberField（框内 `unit`）、Select、Checkbox、Radio、Toggle、Badge、Kbd、Tabs（视图）、`listRowClass`、
TreeRow（`treeIndent` / `TreeChevron` / `TreeIcon` / `TreeCount`）、SearchInput、Notice、StatusPill、Card、
FormSection / FieldGroup、RowMenu、Section / Disclosure / Details、Dialog、Popover、Menu、Tooltip、Segmented（取值）、
EmptyState、TaskChecklist（多步任务的进度：灰底块 + 列全的步骤，做完灰勾连字划掉、进行中转圈 + 只放真数字的胶囊，行数不变；2026-11-25 用户拍板。`bare` = 只要步骤不要标题行、行距收紧一档（修改方案卡）；`busyIcon={null}` = 标题行不画转圈（宿主旁边已有在动的标记时））。**同类控件出现第二套实现先删第二套，不给新写法开豁免。**
树的键位只有 `ui/treeKeys` 一份、列表行焦点环内凹 `focus-ring-inset`；抽屉 / 栏的宽度把手只有 `ui/ResizeHandle`（双击复位、拖动中 Esc 回滚、键盘步进 + Home/End）。子树展开 / 折叠只有 `ui/TreeBranch`（grid rows 过渡，收起保活期间 inert；可见行查找 `findVisibleRow`）；抽屉的**整区空**（整个抽屉或一个区一条都没有：素材的图 / 脚本、数据、大纲、图内元素、问题）一律 `ui/EmptyState`（线稿 + 标题，至多一个按钮；2026-12-17 用户：一行小灰字像草稿、各页字号不一，取代 UI 2.0 第二轮 09 的「抽屉空态只有一行」）；`ui/EmptyLine` 只留给列表顶部的**状态**（筛不到 / 需要渲染 / 被拒）。
跨区域的语义图标在 `ui/semanticIcons.ts`（「可编辑的图」= `EditableFigureIcon`，左轨 / 图层
角标 / 素材卡 / 元素树空态从同一处取）；角色图标在 `inspector/roles/roleIcons.ts`。
数据页「需要你确认」的三选一是示意小图 + 短名（`datastudio/ConfirmPicker`，维护者 2026-12-28）：点选或回车才算确认，方向键只移动；
示意图固定，不画用户数据算出的误差长短（免得引导挑最短的一种）。
图内元素的**归属**（谁挂在谁下面、面包屑里子图与元素之间那一级）只有
`inspector/roles/hierarchy.ts` 一份判据，元素树建树与身份头共用；对象头显示的名字过
`identityCrumbs.displayLabel`（mathtext → 可读文本），源码只在输入框里。首屏字段的分组小
标题由 `RoleProfile.primaryGroups` 声明（曲线 = 线条 / 数据点），不在组件里手排
（2026-09-13 审计 P1 第二批，细则在宪法第十六节）。

**2026-10-07 外壳与画布浮层（宪法第二十七节·外壳）**——与下文冲突处以它为准：画布视口四个角位各 12px 内距，右上一个堆叠容器
（缩放 → 会话卡 → 探针，`data-canvas-corner="top-right"`）；覆盖层只描边不着色、虚线只有 `--sel-dash` 一种且只给暂定的东西、框选实线、
手柄 8 + 16 命中 + 沿边命中带、吸附线带 × 帽、吸附反馈（跨图目标的 `--sel-dash` 虚线框，不框自身 + 自身那条边加粗 2px）；拖动读数贴着选区（`canvas/MeasureChip`：读数是逻辑盒，贴在 `visualBounds` 的并下面；标尺选区带同样按 `visualBounds`，与 `zoomToSelection` 同口径，取的对象也同一判据 `renderedSelection`——快速编辑里只认正在编辑的那张图，Codex #833），HUD 只剩工具提示；顶栏 = 首页胶囊（含品牌）/ 面包屑 /
项目锚点（项目接入状态胶囊）/ 文档状态芯片 / 时间线 ……撤销重做 / 导出 / 更多（空心环 = 未写进项目文件，实心 accent 点 = 有更新）；工作面板里**没有任何提示条**（2026-10-16：「构建版本不一致」也成了顶栏右侧的 `BuildMismatchChip`，`BannerStack` 已删）；
快捷键只出自 `lib/keymap.ts`（`lib/keymap.test.tsx` 对拍 `useKeyboard`，按美式布局合成真浏览器给的事件：⇧ 改写后的 key，⇧⌘] 是 `}`）；命令面板 = `Dialog chrome="palette"`。

顶栏状态胶囊不铺彩底：字 ink-2、`border-strong` 细环，语义色只在图标上，只有出错那一档字与环用危险色（2026-12-24）；图上的「渲染失败」「脚本已更新」角标同理，底是界面 surface；
**同一件事只在一处说**：本机写盘失败由底部提示说（带「重试保存」），顶栏说明块不再自动展开（写进项目文件失败没有那条提示，照旧展开）；AI 这一轮没做成且正显示在助手里时，底部不再弹（`data-ai-session-id`）；
工作台结构：顶栏 44px（左=首页胶囊/文档名/状态芯片/时间线，右=撤销重做/导出/更多）；
画布工具（选择 / 文字 / 标注 ▾ / 序号 | 适应）在画布底部居中的**浮动工具条**
（`CanvasToolbar`，`data-canvas-toolbar`，只在排版模式出现、快速编辑时整条不在），缩放菜单在画布
标签行最右（快速编辑没有标签行，悬在画布右上角），写回在「⋯」菜单「文件」组
（`useWriteBackMenuEntry`，计数 n 在项右侧，属性栏「源文件」里那一颗不动）。工具条（12 内距 + 40 高）占掉画布
底边约 64px：底部居中的 toast 列与左下 HUD 在它显示时抬到 `bottom-16`（`useCanvasToolbarVisible`
一处判据），`fixed` 的选中浮动栏 / 右键快编落位时给窗口底边留 `BOTTOM_SAFE`
（`canvas/context-bar/position.ts`），三者都不许盖住工具条上的按钮；
`data-tool` / `data-fit-canvas` / `data-zoom-menu` / `data-write-back` 钩子跟着元素搬，
写回在菜单里，e2e 要先开 `data-more-menu`；
左侧 44px 常驻图标轨道（素材/结构/图内元素）+
280–360px 上下文抽屉（再点收起）；右栏 296–320px 三模式（属性/改图助手/
画布），无选择且未钉住时不占位；断点 ≥1440 双栏可钉住、1024–1439 左右
互斥、<1024 覆盖式抽屉。底部无常驻状态栏：拖动中的几何读数贴在选区下方（`MeasureChip`；放不下翻到上方，最后整体夹进舞台，选区占满 / 出界时也不被裁掉；底部浮动工具条显示时那一条（`viewportStore.fitBottomClear` = `TOOLBAR_FIT_CLEARANCE`，与「适应」取景同一个值）不算舞台，翻转与夹取都让开它；图内编辑态的方向键微调贴在被推的图内元素下面——位置与 Δ 都取 `InFigureMove.preview` 发布的预览（`elementPreview` / `gidDrag`，与 `ElementBoxes` 同源），落到页面走画布画这张图的同一个变换 `lib/panelTransform`（先翻转再旋转，翻转面板上贴在镜像后的元素下、Δ 报看得见的方向，#832 评审），子图贴边被钳住时芯片跟着停、Δ 报真正挪了的量，权威缺席时不报，不拿面板的框顶替，Codex #833），左下 HUD 只有工具提示，
通知只有一条轨（`NotificationRail`，底部居中、宽 ≤ 360、**最多三条**叠着、最新的最靠近底边；`StatusBar` 的 `RAIL_MAX`）：普通状态短暂即逝
（成功类 4 秒收，`STATUS_AUTO_DISMISS_MS`；带动作的状态默认常驻，唯一例外是声明了 `dismissMs` 的导出成功胶囊——6 秒收，`EXPORT_DONE_DISMISS_MS`，悬停 / 聚焦暂停）、错误常驻可关（胶囊 + 复制详情）、操作提示可关、「已为编辑加入本文档」带撤销；入场
`rise-in`（180ms，opacity + 4px 位移 + scale .98→1）、退场 `rise-out`（120ms ease-in）；保存状态是顶栏文档名旁的状态芯片。**两条以上叠成一叠**（`components/toastStack`，看护 `toastStack.test.tsx`）：悬停 / 键盘焦点 / 触屏点按展开，先后由 `stackOrder` 定（自己会走的 > 引擎退出 > 错误 > 其余）；位置只用 `translate` / `scale`，`transform` 留给进退场动画。**状态分两槽，后来的不顶掉要读的**（`uiStore.besideAfter`，看护 `components/statusSlots.test.tsx`）：错误与 `setStatus` 声明了 `sticky` 的提醒（「本次未写入」「没能确认已写入磁盘」）是常驻的，后来的普通提示另起一条、不覆盖它；错误到来时，带按钮（撤销、重试）的提示挪到旁边、入口不丢；同一 `owner` 的后续结果照样换掉自己那条；错误只留最新一条；每条的 × 只关自己（`dismissStatus`）。代码要收掉自己的提示走 `clearStatusOwnedBy` / `dismissStatus('main')`，不用 `setStatus(null)`（它两槽一起清）；判「我的按钮还在不在屏上」用 `statusActionShown`。**有模态对话框开着时**（`ui/Dialog` 经 `dialogLayerStore` 登记）整列通知移进 body 的 `z-toast` 层压在对话框上面（画布列里的那条会被遮罩盖暗），但**只压对话框自己动作的结果**（状态 / 引擎退出 / 环境与答案提示）；背景性的加入说明、操作提示、作者回信胶囊在模态期间不画（浮在遮罩上只会打岔，关掉后照常回来）；留在遮罩下的那几条由 `useToastStack` 的 `under` 单独重排，不留淡掉内容的空壳；点它不算「点了对话框外面」（`Dialog` 的 `onInteractOutside` 认 `[data-notification-rail]`）。

**浮层菜单**（看护 `components/ui/menuBounds.test.tsx`）：下拉、右键、子菜单按 Radix 的可用高度限高、超出在自己里面滚；一律从触发器那一角展开（`--radix-*-transform-origin`，不写死方位）。**菜单与下拉打开没有入场动画、直接到位，关闭只有 120ms 淡出（`menu-out`）**，菜单项高亮也不加过渡（用户 2026-12-25：一天点几十上百次，动画只会挡手）；对话框走 `dialog-in`（180ms，scale .96→1，`--ease-spring`），命令面板仍是 `pop-in`；时长与形态看护 `lib/motion.test.tsx`。其余浮层（popover、提示）入场 `pop-in` 的 2px 位移由 `data-side` 定方向（始终从触发器一侧出来，不加回弹）；手写浮层照样标 `data-side` 与对应的 `origin-*`，不另开一套关键帧。

**图标**（2026-09-06 统一，2026-09-15 换成自绘图标集，ADR 0052；细则 `docs/ux/ICONOGRAPHY.md`）：
全产品只有 `components/ui/icons` 一套（几何 `defs.ts`、工厂 `createIcon.tsx`，142 个名字与
lucide 时代相同），**任何第三方图标库都不许再 import**；尺寸四档 `ICON_SIZE.{xs,sm,md,lg}`
= 12 / 16 / 16 / 20（2026-10-31 起 sm 由 14 改 16，ADR 0157），默认 sm，描边 1.5 按比例缩放、几何吸到 0.75 网格，都由 `components/ui/Icon.tsx` 的
`IconProvider` 在三个根上给。写法 `<X size={ICON_SIZE.md} />`，不写 size 即默认档，不写
strokeWidth；开关 / 激活态写 `filled`（29 个有实心孪生，其余忽略）；折叠 / 下拉箭头一律 xs；
折叠块用 `ui/Details`。不许手写内联 svg 当图标（画用户数据的样本图、品牌标与图标集本体
按个数豁免）、不许引入图标集里没有的名字、不许拿字符 / emoji 当图标、不许裸 `<summary>`
——`iconography.test.tsx` 用 AST 逐条守着。同一语义只用一个图标（表在文档第四节）；加新
图标是在 `defs.ts` 里**画**，不是去别的库挑。
**对齐、加载、状态**（2026-10-28 图标审计）：①「图标 + 文字」行的图标一律包 `ui/Icon` 的 `IconSlot`
（槽高 = 该行行高 `1lh`、图标居中），行容器 `items-start`；图标 / `Spinner` 的 className 上不许写
`mt-px / mt-0.5 / mt-[3px]` 之类的 margin-top 微调（`iconography.test` 的 `icon-nudge`，豁免表
`NUDGE_ALLOWLIST` 目前为空）；文字的行高在兄弟元素上时给槽写同一组文字类（`text-xs leading-relaxed`）或
`h-5`。②「加载中」只有 `ui/Spinner`（淡底环 + 约 100° 短弧，描边 2.5/24、12 / 14px 档不低于 1.4px，
减少动态效果时不转），不再有 `LoaderCircle` 式 3/4 弧；其余图标的描边仍按比例缩放、不设下限。唯一例外是 AI 的「正在想 / 正在做 / 想过了」：
`ui/ThinkingOrb`（ADR 0165，改自 thinking-orbs）。只出现在改图助手：过程组组首的图标槽（16px，进行中按最新一步换形态，结束后
ink-3 半速、仍在动）、发出后到第一个字之间状态行前那一格（16px `connecting`），以及空白面板（见 ④）。形态是封闭集六种，按 ADR 0165
的表映射，不为单个调用处新加；墨色只取 canvas 自己的 `text-ink` / `text-ink-3`，深浅只经不透明度；减少动态效果时画静止帧；
滚出视口不画。尺寸只写 `size="row" | "hero"`。文件读写、导出、安装这类「加载」照旧 `Spinner`。
④ **手帐线稿（2026-10-28，framed-icons 审计）：图标不套底座。** 空状态的图形是 `ui/Sketch` 的线稿（封闭集 11 幅、54×42（唯一尺寸例外：首页拖放区的 `drop` 96×72，`SKETCH_SIZE_OVERRIDE`）、1px 发丝线落在 .5 坐标、45° 整像素排线、仅 `currentColor` = ink-faint，亮暗同源；`EmptyState` 的 `art` 属性按意思选，同义复用，不为一个调用处新画）。唯一例外：改图助手还没开始对话的空白面板，图形是 64px 的 `searching` 思考小球（`EmptyState` 的 `figure`，ink-3、半速；ADR 0165），标题与说明照旧。行首 / 标题行的角色图标（项目行、属性栏标题、连接 AI 方式行、教程脚本卡）是无框 16px + `IconSlot`，居中在**第一行文字**上（名字折两行也不动）；不再有 `bg-surface-hover` 一类的 28/32/40px 图标底座，也不再有 48px 绿底圆盘（联系作者「已发送」是标题行首的 ok 色对勾）。缩略图占位是 `.hatch-box`（发丝框 + 与进度条同一张 45° 排线瓦片，`index.css`），不画图标。`Sketch.tsx` 在 `iconography.test` 的内联 svg 豁免表里占 1 个。
③ 状态不画彩色圆盘：语义色只留在图形上，状态图标用实心孪生（`CircleCheck` / `CircleAlert` /
`CircleQuestionMark` 的 `filled`），进行中是 `Spinner`；点状标记（脚本行状态点）6px、空心环描边 1.5px，
与文字同在一个 `items-baseline` 组里、用 `vertical-align: middle` 对准小写字母中心，不靠 margin。

## 说明条与不推挤（2026-10-16 UI 2.0·PR10，规格 02 / 05；与上文冲突处以本节为准）

用户原话：「大卡片黄色/红色字体图标有点丑」「看到这些红色橙色的大块图标就很焦虑」「不太喜欢突然出现一段文字，然后把整体页面往下移」。

- **`ui/Notice` = 一行中性提示**：8 圆角（`rounded-md`）、`bg-surface-hover` 底、**无边框**、最小高 30；**文字永远是 ink**（有 `title` 时
  `children` 是次要灰字 ink-2——不用 ink-3，说明条常坐在桌面灰上，ink-3 叠 5% 墨底实测 4.2:1 过不了 AA；不是染色）；图标 14px 单色 ink-3，**只有 `tone="danger"`（需要用户处理的那一档）图标染 danger 色**；
  warn / info / ok / neutral 同样安静，靠图标形状分严重度（警告三角 / 信息圆 / 完成对勾 / 阻断圆叹号），不再是「同形换色」。
  `role` 不变（只有 danger 默认 `alert`，其余不带，调用方可显式传）。
- **一句话 + 至多一个动作 + 可选详情**：`title`（主句）· `children`（次要灰字）· `action`（一颗 `sm` 按钮，直接放、外面不包元素；`index.css` 的 `.notice-action` 把它画成右端一颗纸面小按钮，`stacked` 时放不下就换到下一行靠右）· `detail`
  （默认折叠，「详情 ›」展开，`Reveal` 的 grid 行过渡，里面是等宽小字灰底块 +「复制」）。错误码 / HTTP 状态 / 后端 detail / 请求 id / 长路径 /
  traceback 一律放 `detail`，**正文只放读得完的一句**；`lib/noticeText.ts` 的 `splitNoticeText`（> 80 字或多行 → 详情）与 `describeRequestFailure`
  （「HTTP 500」这类裸状态换成通用原因，原话 + 状态 + 稳定码 + 诊断引用进详情）是这条规则的唯一实现。
- **门禁**（`ui/foundation.test.ts`「说明条不再用彩底 / 彩框」，正面形式）：`Notice.tsx` 源码里唯一的语义色是 danger 图标上的 `text-danger`；
  所有写出 `<Notice className=…>` 的调用处，className 只许是版面类（外边距 / 内边距 / 宽 / 收缩 / 字号 / 换行）。`ui/notice.test.tsx` 钉：
  底中性、文字不染色、只有 danger 图标染色、五种 tone 的 role 不变、详情折叠 / 展开 / 复制、动作槽里是调用方给的那一个。
- **助手发送失败**：一句话「没有发出去 · 原因」（后端给了读得懂的一句就用它，否则通用原因）+「重试」，HTTP 状态 / 后端 detail / 诊断引用在详情里。
- **不推挤**（原则：系统触发的变化绝不位移用户正在看的东西；用户触发的可以，但要有过渡且限在自己的盒子里）：
  - 工作面板的文档流里**不再有任何提示条**——`DocumentBanner` 的 `Banner` / `BannerStack` 已删，**绝不往工作面板文档流插提示条**。
  - 长期状态 → 顶栏状态芯片：「构建版本不一致」是顶栏右侧的 `BuildMismatchChip`（24 高、surface 底 + 1px 描边环、6px warn 圆点 + 一句
    「界面需要刷新」；点开是一句话 + 一个「刷新」；窄于 900 只留圆点）。文档级的事在文档状态芯片、项目接入在项目锚点（既有）。
  - 一次性消息 → 通知轨（见上）。预留不了、必须就地展开的（左栏刷新失败、问题面板「保留上一轮结果」、属性栏 `capability-note` /
    `frame-note`）→ 包 `NoticeReveal`（`Reveal` 的 0fr → 1fr + 淡入，退场期间留着最后一份内容），它长出来时下面的内容是顺着滑下去的。
  - 失败不能只靠 toast：错误类 toast 常驻到用户关（`STATUS_AUTO_DISMISS_MS` 只管非错误）。
- **同一原则的其它落点**（第二轮盘点）：`ui/StatusPill` 带圆点时只是「6px 圆点 + 灰字」、不垫底色，不带圆点（版本号、选区）才是中性底胶囊；语义色只在圆点（门禁在 `foundationPrimitives.test`）；素材页 runtime 卡 stale
  行文字 ink-3、只有 14px 图标染 danger；素材首次读不出是一行 Notice（原文进详情，不再整屏空态里摆原始文本）；导出脚部状态区的失败条
  **同时最多一条**（拒绝 / 启动 / 取消 / 状态 / 在文件夹中显示五路，后来的替换前一条，`ExportDialog` 的 `useLatestFailure`），标题是一句人话
  （「导出没有完成」），裸的「HTTP 500」、过长或多行的原文连同稳定码进详情；接入状态对话框的过期 / 错误条包 `NoticeReveal`、多条只留第一条在行上、
  其余折进详情；属性栏 `capability-note` / `frame-note` 是「一句话 + 详情 › + 入口」（换不过去的原因常显，按钮 `aria-describedby` 指它）；属性栏空选态
  「本排版」是一行 Notice（事实用 · 连起来 +「画布设置 ›」，起步提示折进详情）。
- **时长**：只用现有 motion token（详情展开 `Reveal` 180ms；通知轨入场 180 / 退场 120 = base / fast，规格的 200 / 130 落到最近一档）；位移 ≤ 4px 的
  纪律保留（规格写的 6px 没采，`motion.test` 的 ≤4px 门禁在）；reduced-motion 由 index.css 全局兜底直接切换。

## 失败出口三种结局与红色提示门禁（2026-11-11）

每个失败出口只能是三种结局之一：① 静默做完并说一句；② 一句话 + 一个能直接完成用户原动作的主按钮；
③ 真做不了 →「发给我们看看」（`feedbackAction()`）。禁止「纯文字报错，用户不知道怎么继续」。

门禁 `web/src/statusErrorActions.test.ts`（扫描器 `web/src/test/statusErrorScan.ts`，TypeScript AST）：
`setStatus(…, 'error')` 的每个调用点要么第三实参带 `action`，要么登记进台账 `web/src/statusErrorLedger.json`——
键 = 文件 + 文案 key（不用行号，同键多处用 `count`），`reason` 一句人话说明为什么不需要按钮
（用户再做一次原动作就行 / 紧跟着弹出带按钮的卡片 / 改选后再点……）。实际集合与台账必须相等：
新增未登记红，台账里有陈旧条目（提示已加按钮或已删）也红。
认出的包装助手：`sayDrop`（别名 `say`）、`sayNotebook`、`store/actions.ts` 的 `status`；新的包装只要把 tone 当形参透传给
`setStatus` 就会被自动认出。tone 是变量 / 调用、opts 是展开的调用点「判不出就别判」，不进红。
`reason` 以 `TODO(dead-end): ` 开头 = 真死胡同、理由写不出、待修（写明该怎么修）；这类条目数钉在测试的
`DEAD_END_CAP`，**只许降不许升**——修掉一条（加按钮或改结局）就删台账条目并把上限改小。

## 不许无声失败（2026-12-11，维护者硬规则）

**一条定义：用户的每一次点击，要么有看得见的结果，要么当场说清「为什么不行」和「下一步做什么」。**
有三种漏法，各有一道门：

1. **置灰却不说原因**（合并作图按钮 `count < 2` 灰着，没人知道要选两张）。门禁 `web/src/disabledReasons.test.ts`
   （扫描器 `web/src/test/disabledReasonScan.ts`，TypeScript AST）：每个可能为真的 `disabled` / `aria-disabled` 身边要有一句**随状态变**
   的原因——原生 `title` / `aria-describedby` / `Button` 的 `disabledReason`（共享载体，落成 `title` + `aria-description`）/ 菜单项的
   `reason`、`tip` / `<Tip><span tabIndex><Button disabled/></span></Tip>` 的包一层写法；**置灰的原生控件收不到指针事件，直接包在外面的
   Tip 与 `IconButton` 的 `tip` 不算**。忙碌（自己转圈 / `busy`、`switching` 这类名字）、转发（`disabled={disabled}`）、空值
   （`!x.trim()`、`xs.length === 0`）、边界（`i === 0` 的上移）、表单锁定（`!editable` 且由 busy 算出）几类用户当场看得见原因，形状写死、
   各有单测，不进台账（`loading={busy}` 这类忙碌标记只解释与它同名的 `||` 条件，`busy || !ready` 里的 `!ready` 仍要各自有原因）；其余无原因的登记进 `web/src/disabledReasonLedger.json`（键 = 文件 + 外层组件 + 标签 + 表达式，不用行号；
   `reason` 以 `TODO(silent): ` 开头 = 真无声置灰、待补，站点数钉在测试的 `SILENT_CAP`，**只许降不许升**——补上原因就删条目并把上限改小）。
2. **点了完全没反应**（Shift+点未识别的 CSV 被吞掉）。门 `web/e2e/no-dead-clicks.spec.ts`（探测器 `web/e2e/deadClicks.ts`）：
   在代表性界面（首页、有图的项目、数据页、排版选中、助手、设置）把可见可点未置灰的控件逐个在新鲜状态下真点一次，DOM / 网络 / 焦点（落在
   自己身上不算）/ 对话框 / 下载 / 剪贴板都没变就红。不点的控件只经 `SKIPS` 表、每条写理由；探测器自带植入死按钮的反证用例。
3. **失败提示没有出口**。红色提示由上一节的 `statusErrorActions.test.ts` 管。非红（`info`）的失败文案**没有机械判据**：tone 不区分「失败」
   与「普通说明」。2026-12-11 量过两个候选——`catch` 里不带 action 的非红 `setStatus`（全仓 166 处非红里 8 处，多半是 React 自己的 `setStatus`）、
   「`info` 提示后紧跟 `return`」的拒绝式提示（13 处、12 处不带 action，其中 3 处是普通说明）——都太窄且要靠人再分，不加弱检查；
   这 12 处记在评审清单里，改文案要维护者认可，其余仍靠评审与第 2 条的实点。

新文案须维护者认可；补原因用一句正式、亲切、不带感叹号的话，说缺什么、怎么办。

## 速查表原要点（2026-09-25 迁入，#608）

`web/AGENTS.md` 那一行的「必守要点」从这天起只留索引（Codex 自动拼接的 32 KiB 上限，#608）。
下面是当时写在那一格、而本文上面没有逐字出现的要点，原文照搬、一字未改；
它们与上文同等有效，改规则时一并改这里。

- radius 四档、字号 11–14、控件高 28
- 同类控件第二套先删
- 图标只有一套、加图标是画不是挑
- 装饰记号 `aria-hidden`
- `IconButton` 的用例包 `TooltipProvider`

2026-10-08 又收了一次（Windows 检出是 CRLF，同一串多出一行一字节，暗色主题加进那一格后越过 32 KiB）。
那一格当时的原文照搬如下（按「；」分条），与上文同等有效：

- 圆角族 4·6·8·12·16、字体角色、控件高 28 / lg 32、z-index 与状态色只走 token、卡只经 `ui/Card`
- 颜色只经语义 token（纸两套同值）
- 同类控件第二套先删

**卡片减字与层级（2026-12-22 维护者：「每一张卡片都有非常多不必要的说明文字」）**：一张卡只留标题、内容、至多一句提醒和按钮。重复标题的话删掉；次要事实收进「详情」，排成「标签 + 值」（转换对照卡 `convertDetails`）；
控件的补充说明进悬停。选项菜单一行只有名称（推理强度，2026-12-23 维护者：每行带说明「太丑太乱糟糟」）；浮动条里此刻做不了的动作不摆灰按钮；报错正文不露原始字典 / 字体清单，放「详情」。含长文本的 `fieldset` 要写 `min-w-0`（默认最小宽是内容宽，会撑出弹窗）。图内多选时身份头写「已选 N 个元素」（混选画布标注写「N 个对象」），分组标题只写「文字」「对齐」，不再列名单；分组名用 `type-section`，不用 `plainTitle`。算不出的只读值不占一行写「未知」。
看护：`identityHeader.test.tsx`、`textStyleBatch.test.tsx`、`groupInspector.test.tsx`、`PreparationCard.test.tsx`。
- **对话框页脚左侧的无底按钮**文字与正文左缘对齐（`ui/Dialog` 统一用 `-ml-3.5` 抵掉内边距，2026-12-24），各对话框不要自己再加。
- **并排按钮在外语里放不下就换行**（`flex-wrap` + `grow basis-[calc(50%-3px)]`），不许用等分网格把字挤出按钮（2026-12-24，`PanelSection` 的「完整放入 / 填满框」）。
- **同一栏里的同级元素只有一套写法、一条边线**（2026-12-25，第十七批）：属性栏里图内元素与画布对象的小节标题都用 `type-section`（`GroupHead` 24px、`Section` 32px，只差盒高）；相邻折叠行一律 32px 节拍，行与行之间不再加外距；身份头名字在上、类型小字在下，多选不写构成摘要；
  并排的图标工具组共用同一副灰托盘、占满控件列。左栏卡片的左右边线 = 抽屉标题与搜索框的 12px；行尾为隐藏的悬停按钮留位会让常驻文字悬在半空，按钮改绝对定位、文字贴右边线。看护：`identityHeader.test.tsx`。
