/**
 * Design Constitution 的门禁（docs/ux/DESIGN_CONSTITUTION.md）。
 *
 * 2026-09-11 收敛之前，圆角、字号、hover 透明度、动效时长在页面里各写各的：
 * `rounded-[3px]` 18 处、`text-[11px]` 52 处、`hover:bg-ink/[.0xx]` 九种透明度。
 * token 定好之后要有一道门，否则下一次「顺手写个 `rounded-[5px]`」几分钟就把
 * 阶梯打回随机。判据是**类名字面量**：改动的是「写法」，没有语义可 AST。
 *
 * 读文件走 `import.meta.glob('?raw')`，与 `nativeSelect.test.ts` 同一手法同一理由
 * （src 归 tsconfig.app.json 管，不引 node:fs）。注释先剥掉——解释「为什么不用
 * `text-[11px]`」的那句话不该被自己咬到。
 */
import ts from 'typescript'
import { describe, expect, it } from 'vitest'

const SOURCES = import.meta.glob('/src/**/*.{ts,tsx}', {
  eager: true,
  query: '?raw',
  import: 'default',
}) as Record<string, string>

const stripComments = (src: string) =>
  src.replace(/\/\*[\s\S]*?\*\//g, '').replace(/(^|[\s;{}()])\/\/.*$/gm, '$1')

interface Rule {
  name: string
  pattern: RegExp
  fix: string
  /** 一条能被抓住的样例与一条不该被抓住的样例：证明判据是活的、且不过宽 */
  catches: string
  spares: string
  /**
   * 按文件豁免，带个数与理由。个数写死：豁免的是「这几处」，不是「这个文件」，
   * 文件里多写一处照样红。
   */
  exempt?: Record<string, { count: number; why: string }>
  /** 只判这些路径（不给 = 全部 web/src） */
  only?: RegExp
}

// 逐页阶段迁移的豁免表（LATER_PHASE）已删空删掉：shadow-card 的素材卡、问题卡、左轨激活态在左栏阶段迁完，
// 版本对话框的缩略图框在对话框阶段迁到 Card（2026-10-07）。

/** 画界面的代码（颜色门禁的判据范围；lib / store / types 里的颜色是文档数据） */
const CHROME = /^\/src\/(?:(?:components|canvas|playground|mcp|embedded|onboarding)\/|(?:App|main)\.tsx$)/

const RULES: Rule[] = [
  {
    name: '圆角只来自 token（xs / sm / md / lg / panel / full），没有任意值',
    pattern: /\brounded(-[trbl]|-[trbl][lr])?-\[/,
    fix: 'rounded-xs(4) / rounded-sm(6) / rounded-md(8) / rounded-lg(12) / rounded-panel(16) / rounded-full',
    catches: '<div className="rounded-[5px] rounded-t-[var(--r)]" />',
    spares: '<div className="rounded-sm rounded-t-xs rounded-full rounded-panel" />',
    exempt: {
      '/src/components/onboarding/story/StoryOnboarding.tsx': {
        count: 1,
        why: '新手引导右侧舞台底板的左上角（26px，ADR 0229）：占半屏的暖色底板，最大档 panel(16) 在这个尺度下明显变硬；用户按原型点过头',
      },
    },
  },
  {
    name: '圆角不写内联样式（borderRadius）：同一件事只有 token 一条路',
    pattern: /\bborderRadius\s*:/,
    fix: 'className="rounded-md"（或 rounded-lg / rounded-panel）',
    catches: '<div style={{ borderRadius: 6 }} />',
    spares: '<div className="rounded-md" style={{ width: 6 }} />',
  },
  {
    name: 'Tailwind 自带的 xl 以上圆角已被清掉，写了也不生效',
    pattern: /\brounded(-[trbl]|-[trbl][lr])?-(xl|2xl|3xl|4xl)\b/,
    fix: '对话框 / 工作面板 / 命令面板用 rounded-panel(16)，再大的圆角不在体系里',
    catches: '<div className="rounded-xl" />',
    spares: '<div className="rounded-lg" />',
  },
  {
    name: '字号只有 xs(11) / sm(12) / base(13) / lg(14) / xl(15) 五档，没有像素字面量',
    pattern: /\btext-\[\d+px\]/,
    fix: 'text-xs / text-sm / text-base / text-lg / text-xl，或六个 type-* 角色',
    catches: '<p className="text-[11px]" />',
    spares: '<p className="text-xs type-meta" />',
  },
  {
    name: '不用 :empty 藏整行——<input> 也是空元素，会把它所在的那一行一起藏掉（2026-09-15 审计 D01）',
    pattern: /has-\[[^\]]*:empty\][^\s"']*:hidden/,
    fix: '没话说的行由组件自己 return null，不靠选择器',
    catches: '<div className="has-[>div>:only-child:empty]:hidden" />',
    spares: '<div className="empty:hidden" />',
  },
  {
    name: '交互面用 surface-hover / surface-active / selected 三档 token，不写 ink 透明度',
    pattern: /\b(hover|active|focus-visible|data-\[[^\]]+\]):bg-ink\/\[/,
    fix: 'hover:bg-surface-hover / active:bg-surface-active / bg-selected',
    catches: '<div className="hover:bg-ink/[.055]" />',
    spares: '<div className="hover:bg-surface-hover bg-ink/[.72] hover:bg-ink/90" />',
  },
  {
    name: '动效时长只来自 token（duration-fast / base / slow / exit）',
    pattern: /\bduration-\d+\b/,
    fix: 'duration-fast(120) / duration-base(180) / duration-slow(240)',
    catches: '<div className="transition duration-150" />',
    spares: '<div className="transition duration-fast" />',
  },
  {
    name: '时长 token 用同名工具类，不拿任意值写 duration-[var(--duration-*)]（值相同，写法只许一种）',
    pattern: /\bduration-\[var\(--duration-/,
    fix: 'duration-fast / duration-base / duration-slow / duration-exit',
    catches: '<div className="transition duration-[var(--duration-base)]" />',
    spares: '<div className="transition duration-base" />',
  },
  {
    name: '分区小标题是 type-section，不手拼大写 + 字距',
    pattern: /\buppercase tracking-/,
    fix: 'className="type-section"',
    catches: '<h3 className="text-xs uppercase tracking-[.06em]" />',
    spares: '<h3 className="type-section" />',
  },
  {
    name: '卡片的抬升只有 ui/Card 一处：shadow-card 不在页面里手写（2026-10-07 设计审计 §5）',
    pattern: /\bshadow-card\b/,
    fix: 'import { Card } from "@/components/ui/Card"（appearance / padding / interactive / selected）',
    catches: '<div className="rounded-md bg-surface p-3 shadow-card" />',
    spares: '<Card padding="md" className="shadow-pop" />',
    exempt: {
      '/src/components/ui/Card.tsx': { count: 2, why: '它就是那一处实现（raised）+ lift 变体按下时阴影回落到 card 档' },
      '/src/components/WorkspaceFrame.tsx': {
        count: 1,
        why: '工作面板（data-work-panel，宪法第二十五节）不是卡，是一块面板；它的抬升与卡同一档是拍板过的，常驻豁免（随工作台骨架从 App.tsx 抽到这里）',
      },
    },
  },
  {
    // 「几何永不变化」的唯一登记豁免是 ui/Card 的 lift 变体（ui-visual-discipline.md「Card lift」）：别处不许在交互态上写位移 / 缩放
    name: '交互态不位移不缩放：hover: / active: / focus-visible: 之后没有 scale-* / translate-*（唯一豁免 ui/Card 的 lift：translateY ≤2px 整数 + scale ≤1.02，用户 2026-10-15 裁决）',
    pattern: /\b(hover|active|focus-visible|group-hover|has-\[[^\]]*\]):(motion-safe:)?-?(scale|translate)-/,
    fix: '用 outline / 背景色 / 阴影表达交互态；要浮起走 <Card lift>（只首页最近项目卡）',
    catches: '<div className="hover:scale-105" />',
    spares: '<div className="hover:bg-surface-hover" />',
    exempt: {
      '/src/components/ai/AttachCards.tsx': { count: 4, why: '改图助手附件卡的悬停摆正 + 抬起（translateY -2px，motion-reduce 下回 0；用户 2026-11-11 裁决，ADR 0175）' },
      '/src/components/ui/Toggle.tsx': { count: 1, why: '开关按住时钮朝行进方向拉长 2px（开态同时左移 2px，让远端不动；用户 2026-12-15 选定 A1 原型）' },
      '/src/components/ui/Card.tsx': { count: 6, why: 'lift 变体（用户 2026-10-15 裁决）：hover / 聚焦各 -translate-y-0.5 + scale-(--card-lift-scale)（≤2px、≤1.02，读 index.css 变量，foundationPrimitives.test 钉上限）、按下 translate-y-0 / scale-100' },
    },
  },
  {
    name: '投影只有 shadow-pop（浮层专用），没有 Tailwind 预设投影',
    pattern: /\bshadow(-sm|-md|-lg|-xl|-2xl)\b/,
    fix: '浮层 shadow-pop；常驻表面不用投影',
    catches: '<div className="shadow-sm" />',
    spares: '<div className="shadow-pop shadow-[inset_0_1px_0_0_var(--color-accent)]" />',
  },
  {
    name: '600 字重只在原语里：选中态（页签 / 分段 / 列表行）、表单分区标题、危险浅底胶囊（2026-10-07 设计审计 §2）',
    pattern: /\bfont-semibold\b/,
    fix: '页面里只有 400 / 500；标题走 type-title / type-heading / type-display（600 在角色里），选中行走 listRowClass',
    catches: '<span className="font-semibold" />',
    spares: '<span className="font-medium type-title" />',
    exempt: {
      '/src/components/ui/tabClass.ts': { count: 3, why: '选中的页签（下划线式与分段式各一处）：600 + ink，与未选中的拉开两档；分段式另有一处隐形 ::after 的 600 副本，只为按加粗宽度预留格宽（2026-12-05）' },
      '/src/components/ui/Segmented.tsx': { count: 1, why: '选中的分段项：白色 thumb 上 600 + ink' },
      '/src/components/inspector/controls/OptionGrid.tsx': { count: 1, why: '样张网格与 Segmented 同一副皮（2026-10-07 §9.2）：选中格浮起 + 600' },
      '/src/components/ui/listRow.ts': { count: 1, why: '选中的列表 / 树行：selected 底 + 600（2026-10-07 §10.3）' },
      '/src/components/ui/FormSection.tsx': { count: 1, why: '表单分区标题 13 / 600（没有对应的 type 角色，只此一处）' },
      '/src/components/ui/buttonClass.ts': { count: 1, why: '对话框页脚的危险浅底胶囊（danger-tinted）：600' },
      '/src/components/ai/Markdown.tsx': {
        count: 2,
        why: '助手回答的 h2 14 / 600、h3 13 / 600（h1 走 type-title；没有 14 / 13 的 600 角色，宪法第十八节「2026-10-07 重做」）',
      },
      '/src/components/ai/DiffView.tsx': {
        count: 1,
        why: '显著卡文件头的粗体动作「已修改」13 / 600（OpenBitFun 的 ProminentToolCard，宪法第十八节「2026-10-07 重做」）',
      },
    },
  },
  {
    name: '复选框只有 ui/Checkbox 一种',
    pattern: /<input[^>]*type="checkbox"/,
    fix: 'import { Checkbox } from "@/components/ui/Checkbox"',
    catches: '<input type="checkbox" checked />',
    spares: '<Checkbox checked />',
    exempt: {
      '/src/components/ui/Checkbox.tsx': { count: 1, why: '它就是那一处实现' },
    },
  },
  {
    name: '滑动开关只有 ui/Toggle 一种',
    pattern: /role="switch"/,
    fix: 'import { Toggle } from "@/components/ui/Toggle"',
    catches: '<button role="switch" aria-checked />',
    spares: '<Toggle checked aria-label="x" />',
    exempt: {
      '/src/components/ui/Toggle.tsx': { count: 1, why: '它就是那一处实现' },
      '/src/components/inspector/controls/TickAndSpineDiagram.tsx': {
        count: 2,
        why: '刻度 / 边框示意图里四条边的开关是画在图上的位置块，语义是 switch、外形是图的一部分（网格 X / Y 已改回 Toggle）',
      },
    },
  },
  {
    name: '分段选择器只有 ui/Segmented 一种：role="radio" 不在页面里手拼',
    pattern: /role="radio"/,
    fix: 'import { Segmented } from "@/components/ui/Segmented"（空间型选择器走 OptionGrid）',
    catches: '<button role="radio" aria-checked />',
    spares: '<Segmented value={v} items={items} onChange={set} />',
    exempt: {
      '/src/components/ui/Segmented.tsx': {
        count: 3,
        why: '它就是那一处实现（另两处是键盘漫游里的 closest 选择器与滑动选中底量测用的选择器字面量）',
      },
      '/src/components/inspector/controls/OptionGrid.tsx': {
        count: 1,
        why: '视觉选择器的二维网格：radiogroup 语义 + 方向键漫游，与 Segmented 同一套约定',
      },
      '/src/components/inspector/controls/ColormapPicker.tsx': {
        count: 1,
        why: '色图样张网格，OptionGrid 的同族（样张要自己画）',
      },
      '/src/components/inspector/controls/LegendPositionPicker.tsx': {
        count: 4,
        why: '九宫格 + 外侧带的空间型 radio（含一处 querySelector 字面量），自带 roving tabindex',
      },
      '/src/components/inspector/RefPointGrid.tsx': {
        count: 1,
        why: '变换面板的九宫格参考点（ADR 0185 M4）：28 px 空位里的空间型 radio，与 LegendPositionPicker 同族，自带方向键漫游',
      },
    },
  },
  {
    name: '下拉 / 弹层触发器来自 ui/（Select / Popover / Menu），不手写 aria-haspopup',
    pattern: /aria-haspopup=/,
    fix: 'Select（取值）/ Popover + OptionGrid（带样张的取值）/ Menu（命令）',
    catches: '<button aria-haspopup="listbox" aria-expanded />',
    spares: '<Select value={v} options={opts} onChange={set} />',
  },
  {
    name: '禁用态只有一档：opacity-40（宪法第五节）',
    pattern: /\bdisabled:opacity-(?!40\b)\d+/,
    fix: 'disabled:cursor-not-allowed disabled:opacity-40',
    catches: '<button className="disabled:opacity-35" />',
    spares: '<button className="disabled:cursor-not-allowed disabled:opacity-40" />',
  },
  {
    // 上一条只抓 `disabled:` 前缀。浮动栏的「水平等距」不用原生 disabled（原生 disabled
    // 不发 pointer 事件，tooltip 里那句「需要三个对象」会一起消失），走 aria-disabled +
    // 手写 opacity——那条路上的 `opacity-35` 三个月没人发现（2026-09-15 打磨 F5）
    name: '禁用态只有一档：aria-disabled 那条路的 opacity 也是 40（宪法第五节）',
    pattern: /cursor-not-allowed (?:[a-z-]+ )*opacity-(?!40\b)\d+|opacity-(?!40\b)\d+ (?:[a-z-]+ )*cursor-not-allowed/,
    fix: "cn(blocked && 'cursor-not-allowed opacity-40')",
    catches: "<Button className={cn(blocked && 'cursor-not-allowed opacity-35')} />",
    spares: "<Button className={cn(blocked && 'cursor-not-allowed opacity-40')} />",
  },
  {
    name: '禁用态不用 pointer-events-none（会把 title / tooltip 一起吞掉）',
    pattern: /(disabled:|disabled && ['"])pointer-events-none/,
    fix: '原生 disabled 已经挡住点击；光标用 cursor-not-allowed，原因走 title',
    catches: '<div className={cn(disabled && \'pointer-events-none opacity-40\')} />',
    spares: '<div className={cn(disabled && \'cursor-not-allowed opacity-40\')} />',
  },
  {
    name: '焦点环不透明：不写 ring-accent/N',
    pattern: /\bring-accent\/\d+/,
    fix: 'focus-visible:focus-ring 或 ring-2 ring-accent（不透明；透明版对底色不到 2:1）',
    catches: '<span className="peer-focus-visible:ring-2 peer-focus-visible:ring-accent/50" />',
    spares: '<span className="peer-focus-visible:ring-2 peer-focus-visible:ring-accent" />',
  },
  {
    name: '加载只有四种写法：sweep（含进度条排线流动）/ 静态骨架 / text-shimmer / 转圈——没有 Tailwind 的 animate-pulse（宪法第七节）',
    pattern: /\banimate-pulse\b/,
    fix: '不定进度 ProgressBar（排线流动）；骨架静态 bg-surface-hover + opacity-65；进行中的字 text-shimmer；按钮 / 行内 Spinner（animate-spin）；一次性「看这里」animate-attention',
    catches: '<span className="h-2 w-2 animate-pulse rounded-full" />',
    spares: '<span className="animate-sweep animate-spin text-shimmer animate-attention" />',
  },
  {
    name: '层级只来自 z-index token（z-sticky / z-canvas-chrome / z-drawer / z-overlay / z-dialog / z-popover / z-tooltip / z-toast / z-onboarding / z-window-controls），没有数字',
    pattern: /(?:^|[\s'"`:])-?z-(?:\d+|\[)/,
    fix: 'index.css 的 --z-* 表里挑一档；新的一层先在那张表里加 token',
    catches: '<div className="fixed z-50" /> <div className="z-[59]" />',
    spares: '<div className="fixed z-dialog sticky z-sticky" />',
  },
  {
    name: '内联样式的 zIndex 也只来自 token',
    pattern: /\bzIndex\s*:\s*-?\d/,
    fix: "zIndex: 'var(--z-onboarding)'",
    catches: 'const style = { zIndex: 60 }',
    spares: "const style = { zIndex: 'var(--z-onboarding)' }",
  },
  {
    name: '光标一律箭头：没有手形光标类（宪法第五节；可拖的卡用抓手，不在此列）',
    pattern: /\bcursor-pointer\b/,
    fix: '删掉它；index.css 的 base 层已把 button / summary / label / 复选单选兜成箭头，手形只给真正的 <a>',
    catches: '<button className="cursor-pointer" />',
    spares: '<div className="cursor-grab active:cursor-grabbing cursor-default" />',
  },
  {
    name: '原语里没有写死的白（bg-white / text-white）：界面外观走 surface token，暗色只换值',
    pattern: /\b(?:bg|text)-white\b/,
    only: /^\/src\/components\/ui\//,
    fix: 'bg-surface / text-surface（「纸」——图与页面内容——才是真白，不在 ui/ 里）',
    catches: '<span className="bg-ink text-white" />',
    spares: '<span className="bg-ink text-surface" />',
  },
  /*
   * ---- 颜色只经语义 token（2026-10-07 设计审计 P2 #13，暗色主题的前提）----
   * 主语：界面代码（components / canvas / playground / mcp / embedded / onboarding、App / main）里**写出来的颜色字面量**。
   * 换主题只换 index.css 的值表；组件里多一处 `#fff` / `rgba(…)` / `bg-white` / `color-mix(ink…)`，暗色里就多一块
   * 不跟着走的颜色。判不出「这是界面色还是文档数据」——所以豁免表按文件、带个数、写明是哪一种：
   *   - 文档数据：属性的缺省值（取色框没值时的 `#000000`、新填充的 `#FFFFFF`）、colormap 色标、样张图——那是图的颜色，
   *     导出就是它，不该跟主题走；
   *   - 遮罩：`mask` 里的黑白只是不透明度，不是颜色；
   *   - 第三方品牌色（编码助手的标）。
   * 前提：lib / store / types 里的颜色都是文档数据（覆盖值、样式预设、导出默认），不在判据范围内——它们不画界面。
   */
  {
    name: '界面代码里没有原始颜色字面量（hex / rgb() / hsl()）：颜色只经语义 token（暗色只换值表）',
    pattern: /(?<![\w&])#(?:[0-9a-fA-F]{8}|[0-9a-fA-F]{6}|[0-9a-fA-F]{3,4})(?![\w-])|\b(?:rgba?|hsla?)\(/,
    only: CHROME,
    fix: 'var(--color-*) / bg-* text-* 语义类；纸上的东西用 --color-paper / --color-paper-ink；投影与遮罩从 --color-shadow 派生',
    catches: "<rect fill=\"#fff\" /> const scrim = 'rgba(27,27,24,0.34)'",
    spares: "<rect fill=\"var(--color-paper)\" /> <a href=\"#top\" /> url(#${maskId})",
    exempt: {
      '/src/components/StyleDialog.tsx': { count: 2, why: '文档数据：文字样式的缺省颜色 #000000' },
      '/src/components/VersionDialog.tsx': { count: 2, why: '文档数据：页面底色缺省 #FFFFFF（比较两版页面是否同底）' },
      '/src/components/ui/scrollFade.ts': { count: 4, why: '遮罩：滚动边缘渐隐的 mask-image（原在 CanvasTabs，抽成共享件后豁免随之搬来、个数不变），黑只表示不透明度' },
      '/src/components/ui/Input.tsx': { count: 1, why: '文档数据：原生取色框没有值时的占位 #000000（input[type=color] 只认 hex）' },
      '/src/components/ui/icons/createIcon.tsx': { count: 4, why: '遮罩：图标的镂空 mask（白 = 留、黑 = 挖），不是颜色' },
      '/src/components/inspector/StrokeSection.tsx': { count: 1, why: '文档数据：新加填充的缺省色 #FFFFFF' },
      '/src/components/inspector/CanvasPage.tsx': { count: 2, why: '文档数据：页面底色缺省 #FFFFFF' },
      '/src/components/inspector/TextSection.tsx': { count: 2, why: '文档数据：文字框底色 / 边框色的缺省值' },
      '/src/components/inspector/ElementInspector.tsx': { count: 2, why: '文档数据：取色框没有值时的 #000000' },
      '/src/components/inspector/pendingGlyph.ts': { count: 1, why: '文档数据：图例句柄与线条颜色缺省 #000000（随取值从 LegendCard 搬来）' },
      '/src/components/inspector/controls/ColorbarPickers.tsx': { count: 2, why: '文档数据：色条样张的兜底色标' },
      '/src/components/inspector/controls/SpineFrameCard.tsx': { count: 2, why: '文档数据：边框 / 刻度颜色缺省 #000000' },
      '/src/components/inspector/controls/TypographyControls.tsx': { count: 1, why: '文档数据：文字颜色缺省 #000000' },
      '/src/components/settings/StyleSamplePreview.tsx': { count: 9, why: '文档数据：样式样张是一张小图（印刷色，跟纸一起不随主题变）' },
      '/src/components/hints/PreviewScene.tsx': { count: 12, why: '文档数据：三套示例配色的色块，与旁边那张图的柱子同色（gen_feature_card_assets.py 的 PREVIEW_COLORS）' },
      '/src/components/settings/AgentIcon.tsx': { count: 1, why: '第三方品牌色（编码助手的标）' },
      '/src/components/settings/brandLogoData.ts': { count: 23, why: '第三方品牌色（厂商彩色标志，取自 lobe-icons 的 -color 版；VS Code 取自 Simple Icons）' },
      '/src/canvas/context-bar/ElementBar.tsx': { count: 1, why: '文档数据：取色框没有值时的 #000000' },
      '/src/canvas/context-bar/textQuick.tsx': { count: 1, why: '文档数据：文字颜色缺省 #000000' },
      '/src/canvas/interactions.ts': { count: 1, why: '文档数据：新画的文字的缺省颜色（标注的缺省墨色在 lib/drawDefaults）' },
      '/src/components/license/FoundingPlate.tsx': { count: 7, why: '实物：创始会员铭牌上蚀刻的镜面银徽记（一块金属，浅 / 深两个主题同一块，不跟主题走；官网同款）' },
      '/src/components/license/plate/plateFaces.ts': { count: 46, why: '实物：铭牌的 PBR 贴图（深空钛 / 蚀刻字 / 镜面银的物理色，逐字移植自官网；不是界面色）' },
    },
  },
  {
    name: '界面代码里没有写死的白 / 黑颜色类（bg-white / text-black / fill-white …）：界面走 surface / ink，纸走 paper',
    pattern: /\b(?:bg|text|border|fill|stroke|ring|inset-ring|outline|from|to|via|shadow|decoration|caret|divide|placeholder)-(?:white|black)\b/,
    only: CHROME,
    fix: '界面：bg-surface / text-surface（墨底上的字）/ text-ink；纸（页面、图的缩略图底）：bg-paper',
    catches: '<div className="bg-white" /> <span className="text-black" />',
    spares: '<div className="bg-paper text-surface fill-current" />',
  },
  {
    name: '界面代码里的 color-mix 不调 ink：ink 在暗色里是浅色，叠加 / 遮罩 / 纸上的线要用语义 token',
    pattern: /color-mix\([^;'"`]*--color-ink/,
    only: CHROME,
    fix: 'hover / active / selected / group / border（都已是 ink 的 N%）；遮罩 --color-scrim 或 bg-shadow/N；纸上的线 --color-paper-ink',
    catches: "const grid = `color-mix(in srgb, var(--color-ink) 7%, transparent)`",
    spares: "const grid = `color-mix(in srgb, var(--color-paper-ink) 7%, transparent)`",
  },
  {
    name: '按钮层级是 primary / secondary / ghost / danger，没有 outline',
    pattern: /variant=["']outline["']/,
    fix: 'variant="secondary"',
    catches: '<Button variant="outline" />',
    spares: '<Button variant="secondary" />',
  },
]

const sources = () =>
  Object.entries(SOURCES).filter(
    ([path]) => !path.endsWith('.test.ts') && !path.endsWith('.test.tsx'),
  )

describe('Design Constitution：token 之外没有字面量', () => {
  for (const rule of RULES) {
    it(rule.name, () => {
      const offenders: string[] = []
      const exemptSeen: Record<string, number> = {}
      for (const [path, raw] of sources()) {
        if (rule.only && !rule.only.test(path)) continue
        const src = stripComments(raw)
        const hits = src.match(new RegExp(rule.pattern.source, 'g'))?.length ?? 0
        if (hits === 0) continue
        const ex = rule.exempt?.[path]
        if (ex) {
          exemptSeen[path] = hits
          if (hits > ex.count) offenders.push(`${path}（豁免 ${ex.count} 处，实际 ${hits} 处）`)
          continue
        }
        offenders.push(`${path}（${hits} 处）`)
      }
      expect(offenders, `改法：${rule.fix}`).toEqual([])
      // 豁免表里的每一条都还在用：没人用的豁免是过期的盲区，该删
      for (const [path, ex] of Object.entries(rule.exempt ?? {})) {
        expect(exemptSeen[path], `${path} 的豁免已经没人用了，删掉它：${ex.why}`).toBe(ex.count)
      }
    })
  }

  it('自检：每条判据抓得住反例、放得过正例（不是空门禁）', () => {
    for (const rule of RULES) {
      expect(rule.pattern.test(stripComments(rule.catches)), rule.name).toBe(true)
      expect(rule.pattern.test(stripComments(rule.spares)), rule.name).toBe(false)
      // 注释里提到禁写法不算：那正是在解释为什么不用它
      expect(rule.pattern.test(stripComments(`// 别写 ${rule.catches}`)), rule.name).toBe(false)
    }
  })
})

/*
 * ---- 纸上的东西用纸上的墨（2026-10-07 暗色主题，宪法第二十八节）----
 * 主语：画界面的代码里，**画在纸上**（纸两套主题同值，暗色里仍是白）的 JSX 子树中写出来的界面墨类
 * （`text-ink` / `text-ink-2` / `text-ink-3` / `border-ink-faint` / `var(--color-ink-*)` …）。界面的 ink 一族在暗色里
 * 变浅，落在白纸上只剩 1.8:1（ink-2）/ 2.8:1（ink-3）——缩略图里的文字框、标注线就这样看不见了（Codex P2）。
 * 纸上的记号用 paper-ink / paper-ink-2 / paper-ink-3 / `paper-ink/N`。
 *
 * 「画在纸上」怎么认（AST，不是子串）：
 *   - 元素自己的 className 里有一个字面的 `bg-paper` / `bg-paper-tint` / `bg-paper-checker` 类（不透明的纸底；
 *     不含 bg-paper-chrome / bg-paper-ink）→ 这个元素整棵子树；
 *   - SVG 图形 `fill="var(--color-paper)"`（缩略图的页面矩形）→ 它的父元素整棵子树（后面的兄弟画在它上面）。
 * 判不出的（写明盲点，不假装覆盖）：`bg-paper` 存在变量里再拼进 className（RegistryDialog / FigurePicker 的 `box`）、
 * 纸色经常量传入（PageSheet 的 `fill={PAPER}`）、内容经 children 从别的组件传进纸盒（AssetBrowser 的 CardPreview）。
 * 这些处今天里面只有 <img> 或已按同一规则改过；新写的纸面请把 `bg-paper` 写成字面类。
 */
const INK_ON_PAPER =
  /(?<![\w-])(?:[\w-]+:)*(?:text|border(?:-[trblxy])?|fill|stroke|bg|ring|inset-ring|outline|divide|decoration|placeholder|caret)-ink(?:-[23]|-faint)?(?![\w-])|var\(--color-ink(?:-[23]|-faint)?\)/g
/** 不透明的纸底：纸本身与从纸派生的不透明纸色（`paper-tint` 占位纸片 / `paper-checker` 棋盘深格），都两套主题同值 */
const BG_PAPER = /(?<![\w-])bg-paper(?:-tint|-checker)?(?![\w-])/

function stringsIn(node: ts.Node, out: { text: string; pos: number }[] = []) {
  if (
    ts.isStringLiteral(node) ||
    ts.isNoSubstitutionTemplateLiteral(node) ||
    ts.isTemplateHead(node) ||
    ts.isTemplateMiddle(node) ||
    ts.isTemplateTail(node) ||
    ts.isJsxText(node)
  ) {
    out.push({ text: node.text, pos: node.getStart() })
  }
  ts.forEachChild(node, (c) => void stringsIn(c, out))
  return out
}

function attr(el: ts.JsxOpeningLikeElement, name: string) {
  return el.attributes.properties.find(
    (p): p is ts.JsxAttribute => ts.isJsxAttribute(p) && p.name.getText() === name,
  )
}

/** 一份源码里「纸上用了界面墨」的每一处（`行:类`） */
function inkOnPaper(path: string, src: string): string[] {
  const sf = ts.createSourceFile(path, src, ts.ScriptTarget.Latest, true, ts.ScriptKind.TSX)
  const scopes = new Set<ts.Node>()
  const visit = (node: ts.Node) => {
    if (ts.isJsxOpeningElement(node) || ts.isJsxSelfClosingElement(node)) {
      const self = ts.isJsxOpeningElement(node) ? node.parent : node
      const cls = attr(node, 'className')?.initializer
      if (cls && stringsIn(cls).some((s) => BG_PAPER.test(s.text))) scopes.add(self)
      const fill = attr(node, 'fill')?.initializer
      if (fill && stringsIn(fill).some((s) => s.text.replace(/\s/g, '') === 'var(--color-paper)')) {
        const parent = self.parent
        if (ts.isJsxElement(parent)) scopes.add(parent)
      }
    }
    ts.forEachChild(node, visit)
  }
  visit(sf)
  const hits = new Map<number, string>()
  for (const scope of scopes) {
    for (const s of stringsIn(scope)) {
      for (const m of s.text.matchAll(INK_ON_PAPER)) {
        const line = sf.getLineAndCharacterOfPosition(s.pos).line + 1
        hits.set(s.pos * 1000 + (m.index ?? 0), `${line}:${m[0]}`)
      }
    }
  }
  return [...hits.values()]
}

describe('纸上的东西用纸上的墨（宪法第二十八节）', () => {
  it('画在纸上（bg-paper / fill=var(--color-paper)）的子树里没有界面的 ink 一族：用 paper-ink / paper-ink-2 / paper-ink-3', () => {
    const offenders: string[] = []
    for (const [path, raw] of sources()) {
      if (!CHROME.test(path) || !path.endsWith('.tsx')) continue
      for (const h of inkOnPaper(path, raw)) offenders.push(`${path}:${h}`)
    }
    expect(offenders, '纸两套主题同值，界面的 ink 在暗色里变浅：改用 text-paper-ink / -2 / -3 或 paper-ink/N').toEqual([])
  }, 60_000) // 逐文件建 AST：冷启动或满载的 CI 上要几秒（同 statusTone 扫描）

  it('自检：抓得住纸上的界面墨（父元素是纸 / 兄弟矩形是纸），放得过纸上的纸墨与纸外的界面墨', () => {
    const catches = [
      '<div className="bg-paper"><span className="text-ink-3">x</span></div>',
      "<div className={cn('rounded', on ? 'bg-transparent' : 'bg-paper')}><i className=\"border border-ink-faint\" /></div>",
      '<svg><rect fill="var(--color-paper)" /><g>{xs.map(() => { const c = { className: \'text-ink-2\' }; return <text {...c} /> })}</g></svg>',
      '<span className="bg-paper text-ink" />',
      '<div className="bg-paper-tint"><span className="text-ink-3" /></div>',
    ]
    for (const c of catches) expect(inkOnPaper('x.tsx', c), c).toHaveLength(1)
    const spares = [
      '<div className="bg-paper text-paper-ink"><span className="text-paper-ink-2" /><i className="border-paper-ink/40" /></div>',
      '<div className="bg-paper-chrome text-ink-3" />',
      '<div><div className="bg-paper" /><span className="text-ink-3" /></div>',
      '<div className="bg-paper-ink/[0.03] text-ink-2" />',
    ]
    for (const c of spares) expect(inkOnPaper('x.tsx', c), c).toEqual([])
  })

  /*
   * paper-ink 是纸上的**墨**，不是底：`bg-paper-ink/N` 这种半透明的「纸色」只在它下面恰好是白纸时才是纸——
   * 东西被拖到页面外（由脚本生成的占位框）就透出画布，暗色里画布近黑，paper-ink 的字成了深字压深底。
   * 纸上的记号要坐在**不透明**的纸底上：bg-paper / bg-paper-tint / bg-paper-checker（2026-10-07 owner 拍板方案 A）。
   */
  const PAPER_INK_GROUND = /(?<![\w-])(?:[\w-]+:)*bg-paper-ink(?:-[23])?(?:\/[\w.[\]]+)?(?![\w-])/g
  const paperInkGrounds = (path: string, src: string) => {
    const sf = ts.createSourceFile(path, src, ts.ScriptTarget.Latest, true, ts.ScriptKind.TSX)
    const out: string[] = []
    for (const s of stringsIn(sf)) {
      for (const m of s.text.matchAll(PAPER_INK_GROUND)) {
        out.push(`${sf.getLineAndCharacterOfPosition(s.pos).line + 1}:${m[0]}`)
      }
    }
    return out
  }

  it('paper-ink 不当底：界面代码里没有 bg-paper-ink（半透明的墨当纸会透出画布）；纸上的墨坐在不透明的纸底上', () => {
    const offenders: string[] = []
    for (const [path, raw] of sources()) {
      if (!CHROME.test(path) || !path.endsWith('.tsx')) continue
      for (const h of paperInkGrounds(path, raw)) offenders.push(`${path}:${h}`)
    }
    expect(offenders, '改用不透明的纸底 bg-paper / bg-paper-tint（paper-ink N% 混进纸，定义在 index.css）').toEqual([])
    // 自检
    expect(paperInkGrounds('x.tsx', '<div className="border bg-paper-ink/[0.03]" />')).toHaveLength(1)
    expect(paperInkGrounds('x.tsx', "cn('hover:bg-paper-ink/5')")).toHaveLength(1)
    expect(paperInkGrounds('x.tsx', '<div className="bg-paper-tint text-paper-ink-2 border-paper-ink/25" />')).toEqual([])
  })

  it('由脚本生成的占位框是一张不透明的小纸片：底 bg-paper-tint，里面的字只用 paper-ink 一族、且都在这张纸片里', () => {
    const [, src] = sources().find(([p]) => p === '/src/canvas/PanelView.tsx')!
    const sf = ts.createSourceFile('PanelView.tsx', src, ts.ScriptTarget.Latest, true, ts.ScriptKind.TSX)
    let root: ts.JsxElement | undefined
    const find = (n: ts.Node) => {
      if (ts.isJsxOpeningElement(n) && attr(n, 'data-runtime-placeholder')) root = n.parent
      ts.forEachChild(n, find)
    }
    find(sf)
    expect(root, 'PanelView 里找不到 data-runtime-placeholder').toBeDefined()
    const own = stringsIn(attr(root!.openingElement, 'className')!).map((s) => s.text).join(' ')
    const bgs = own.split(/\s+/).filter((c) => c.startsWith('bg-'))
    expect(bgs, '占位框的底').toEqual(['bg-paper-tint'])
    const texts = stringsIn(root!)
      .flatMap((s) => s.text.split(/\s+/))
      .filter((c) => /^text-(?!xs$|sm$|center$|left$|right$)/.test(c))
    expect(texts.length).toBeGreaterThan(0)
    for (const c of texts) expect(['text-paper-ink', 'text-paper-ink-2', 'text-paper-ink-3'], c).toContain(c)
  })
})

/*
 * ---- 说明条不再用彩底 / 彩框（2026-10-16 UI 2.0「错误与警告」）----
 * 主语：`ui/Notice` 这个原语，以及所有写出 `<Notice className=…>` 的调用处。改版前它是「彩底 + 彩框 + 彩色图标 + 彩色整句」
 * 四件套、warn 与 danger 只差颜色；现在底是中性的 surface-hover、无边框、字永远是 ink，颜色只允许出现在 danger 档的一枚图标上。
 * 正面形式：原语源码里没有任何语义色 token（-surface / -border / -content / 文字或描边的 danger|warn|ok|info），
 * 唯一的例外是图标上那一个 `text-danger`；调用处给 `<Notice>` 的 className 只许是版面类（外边距 / 内边距 / 宽 / 收缩 / 字号 /
 * 换行），不许带颜色、描边、阴影。
 */
const SEMANTIC_COLOR =
  /(?<![\w-])(?:[\w-]+:)*(?:bg|text|border(?:-[trblxy])?|ring|inset-ring|outline|shadow|fill|stroke|from|to|via)-(?:danger|warn|ok|info)(?:-[\w-]+)?(?![\w-])/g
/** 给 `<Notice>` 的 className 允许的版面类 */
const NOTICE_LAYOUT_CLASS =
  /^(?:-?m[trblxy]?-[\w.[\]-]+|p[trblxy]?-[\w.[\]-]+|shrink(?:-0)?|grow|flex-1|min-w-0|w-[\w./[\]-]+|max-w-[\w./[\]-]+|text-(?:xs|sm|base)|break-(?:all|words)|items-\w+|self-\w+|self-stretch)$/

function noticeClassNameOffenders(path: string, src: string): string[] {
  const sf = ts.createSourceFile(path, src, ts.ScriptTarget.Latest, true, ts.ScriptKind.TSX)
  const out: string[] = []
  const visit = (node: ts.Node) => {
    if ((ts.isJsxOpeningElement(node) || ts.isJsxSelfClosingElement(node)) && node.tagName.getText() === 'Notice') {
      const cls = attr(node, 'className')?.initializer
      if (cls) {
        for (const s of stringsIn(cls)) {
          for (const token of s.text.split(/\s+/).filter(Boolean)) {
            if (!NOTICE_LAYOUT_CLASS.test(token)) {
              out.push(`${sf.getLineAndCharacterOfPosition(s.pos).line + 1}:${token}`)
            }
          }
        }
      }
    }
    ts.forEachChild(node, visit)
  }
  visit(sf)
  return out
}

describe('说明条（Notice）不再用彩底 / 彩框', () => {
  it('原语源码里没有语义色 token；唯一的颜色是 danger 档图标上的 text-danger', () => {
    const src = stripComments(SOURCES['/src/components/ui/Notice.tsx'])
    const hits = [...src.matchAll(SEMANTIC_COLOR)].map((m) => m[0])
    expect(hits).toEqual(['text-danger'])
  })

  it('所有调用处给 <Notice> 的 className 只有版面类（不带颜色 / 描边 / 阴影）', () => {
    const offenders: string[] = []
    for (const [path, raw] of sources()) {
      if (!raw.includes('<Notice')) continue
      for (const o of noticeClassNameOffenders(path, raw)) offenders.push(`${path}:${o}`)
    }
    expect(offenders, '彩色只属于 danger 档图标；底 / 框一律由原语给').toEqual([])
  })

  it('StatusPill 同理：源码里唯一的语义色是字前 6px 圆点的 bg-<tone>，底与字都是中性', () => {
    const src = stripComments(SOURCES['/src/components/ui/StatusPill.tsx'])
    const hits = [...src.matchAll(SEMANTIC_COLOR)].map((m) => m[0])
    expect(hits).toEqual(['bg-info', 'bg-ok', 'bg-warn', 'bg-danger'])
  })

  it('自检：抓得住彩底彩框，放得过版面类与 ink 墨', () => {
    const bad = `<Notice tone="warn" className="mx-2 bg-warn-surface inset-ring inset-ring-warn-border text-danger-content" />`
    const good = `<Notice className="mx-2 mb-2 shrink-0 text-xs break-all" />`
    expect(noticeClassNameOffenders('x.tsx', bad).map((s) => s.split(':')[1])).toEqual([
      'bg-warn-surface',
      'inset-ring',
      'inset-ring-warn-border',
      'text-danger-content',
    ])
    expect(noticeClassNameOffenders('x.tsx', good)).toEqual([])
    expect([...'bg-danger-surface text-ink-3 text-danger'.matchAll(SEMANTIC_COLOR)].map((m) => m[0])).toEqual([
      'bg-danger-surface',
      'text-danger',
    ])
  })
})
