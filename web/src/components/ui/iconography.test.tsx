/**
 * 图标体系的门禁（用户反馈第 7 条：「图标非常不统一」；2026-09-15 换成自绘图标集，ADR 0052）。
 *
 * 统一过一次之后如果没有门禁，下一次「顺手画个 svg」「随手 size={13}」「顺手装个
 * 图标库」几分钟就能把它散回去——这和 `nativeSelect.test.ts` 守原生 `<select>` 是
 * 同一件事。规则的正文在 `Icon.tsx` 与 `docs/ux/ICONOGRAPHY.md`，这里只钉几条能用
 * 源码结构判出来的：
 *
 *   1. 不许手写内联 `<svg>` 当图标。例外只有「画的是用户数据 / 样式样本 / 品牌标」
 *      的那几个文件，加上图标集本体（`icons/createIcon.tsx`），而且**按个数**豁免——
 *      给某个文件豁免一个样本图，不等于允许它再添第二个手绘图标（豁免粒度见文末
 *      SVG_ALLOWLIST）。
 *   2. 图标的 `size` 必须写成 `ICON_SIZE.<档>`，`strokeWidth` 必须写成
 *      `ICON_STROKE.<档>`。任何大写标签上的数字字面量 `size={13}` 都算（通过
 *      `icon: Icon` 间接渲染的也逃不掉），只放过几个「size 不是图标尺寸」的组件
 *      （品牌标、Agent 头像框、AI 面板的生成式加载器）。
 *   3. 图标只从 `components/ui/icons` 引入，名字必须是图标集里有的那个（同一张图
 *      只有一个名字，grep 得出「警告图标一共用在哪」）；**任何第三方图标库都不许
 *      引入**——lucide-react 已经拆掉，别再装回来。
 *   4. 不许拿 Unicode 字符 / emoji 当图标（JSX 文本里单独一个 ✕ ▸ ▾ …）。
 *      快捷键提示里的 ⌘ ⇧ ⏎ 是按键名不是图标，那些在字符串里，不在这条规则内。
 *   6. 图标不靠 margin-top 凑对齐：`mt-px / mt-0.5 / mt-1 / mt-[3px]` 之类的微调写在图标（或
      Spinner）自己的 className 上就是红——单行时恰好对上，换字号 / 图标档 / 折成两行就歪。
      图标 + 文字行用 `IconSlot`（槽高 = 该行行高 `1lh`，图标居中）。
   5. 折叠块不用原生 `<summary>`：浏览器自带的实心三角每家长得都不一样，也对不上
 *      树 / 检查器里的折叠箭头。统一走 `ui/Details` 的 `Summary`（ChevronRight）。
 *
 * 判源码结构用 TypeScript 的 AST 而不是正则：注释、docstring、`onClick={() =>`
 * 里的 `>` 都会咬正则（根 AGENTS.md「判据的主语」一节）。
 *
 * 读文件走 `import.meta.glob('?raw')` 而不是 node:fs——src 归 tsconfig.app.json
 * 管，理由同 `nativeSelect.test.ts`。
 */
import { act } from 'react'
import { createRoot } from 'react-dom/client'
import ts from 'typescript'
import { beforeAll, describe, expect, it } from 'vitest'

import { ICON_SIZE, ICON_STROKE, IconProvider } from './Icon'
import { Circle, ChevronRight, ICON_DEFS, SMALL_DEFS, TriangleAlert, Type, X, type IconDef } from './icons'
import { snapPathToPixelGrid } from './icons/defs'

const SOURCES = import.meta.glob('/src/**/*.{ts,tsx}', {
  eager: true,
  query: '?raw',
  import: 'default',
}) as Record<string, string>

const isTest = (path: string) => /\.test\.tsx?$/.test(path)

/**
 * 内联 svg 的豁免表：路径 → 允许的个数。每一条都得是「画的不是图标」：
 * 画布上的形状 / 箭头 / 选框本体、检查器里跟着用户当前样式变的样本图、
 * 品牌标——加上图标集本体那一个 `<svg>`。加一条之前先问：这张图换成图标集里的
 * 哪个会失去信息？答不上来就不该加。
 */
const SVG_ALLOWLIST: Record<string, number> = {
  '/src/components/ui/icons/createIcon.tsx': 1, // 图标集本体：142 个图标都从这一个 <svg> 出来
  '/src/canvas/ShapeView.tsx': 1, // 画布形状本体
  '/src/components/inspector/ElementSample.tsx': 1, // 元素小样张：按用户图里这个元素此刻的字体 / 颜色 / 线型 / 标记画出来，演的是用户的样式，不是图标
  '/src/components/changePlan/PlotSketch.tsx': 2, // 修改方案生成中的坐标纸与「正在作图」小画（坐标轴 + 测量点 + 衰减振荡曲线，演的是「一张科研图正在被画」）
  '/src/components/datastudio/DataSelectionPanel.tsx': 1, // 多选数据右栏的合并示意小图（几组各一色叠进同一副坐标轴，演的是「合并 = 画进同一张图」，不是图标）
  '/src/components/changePlan/AnswerRelations.tsx': 2, // 对应关系核对（ADR 0245）：对不上的两端按用户图里的实际颜色 / 线型 / 标记画出来（外框一个、标记图形一个），不是图标
  '/src/components/changePlan/answerSketches.tsx': 3, // 改图助手回答里的示意图（ADR 0245）：SD 与 SEM 的误差棒对照、线性轴与对数轴的曲线对照、方案行左侧的小示意（显著性 / 图例位置 / 误差表示，第三期）；预画模板，不是图标
  '/src/components/hints/scenes.tsx': 2, // 提示动画里的迷你样本图（坐标轴 + 曲线，演的是「一张 matplotlib 图」被拖 / 被裁；另一张两条曲线的，演图内多选，ADR 0177）
  '/src/vendor/stageshow/cursor.tsx': 1, // 提示动画里的光标（圆点 / 箭头样式；vendored，ADR 0177）
  '/src/vendor/stageshow/cursors.tsx': 8, // 提示动画里的 macOS 光标图形（箭头 / 手 / 抓 / 四向缩放等 8 种；演的是鼠标本身，vendored）
  '/src/canvas/ArrowView.tsx': 1, // 画布箭头本体
  '/src/canvas/PathView.tsx': 1, // 画布自由路径本体（ADR 0185）
  '/src/canvas/PathTextView.tsx': 1, // 画布路径文字本体（ADR 0190）：后端给的字形轮廓
  '/src/canvas/OverlaySvg.tsx': 1, // 选框 / 手柄 / 参考线覆盖层
  '/src/components/changePlan/CompareStage.tsx': 1, // 修改方案批注 / 对比里悬停元素的描示：沿这条曲线 / 多边形的真实路径描一圈（引擎给的几何，与画布 OverlaySvg 同一做法；不是图标）
  '/src/canvas/PageEdgeResize.tsx': 1, // 拖页面边的尺寸标注（引出线 + 双箭头，画布叠加层）
  '/src/canvas/QuickLayoutGutters.tsx': 1, // 一键排版分隔线把手里的两枚细箭头（画布叠加层；两段路径各自张开，不走图标集的比例缩放，ADR 0199）
  '/src/canvas/IssueSpotlight.tsx': 1, // 定位舞台灯的暗幕与受光遮罩（画布叠加层）
  '/src/components/license/ProRailMark.tsx': 1, // Pro 已激活时左轨入口的钛色切面星（与铭牌同色的两阶切面，几何取自图标集的 FacetStar；没激活时就是那枚单色图标）
  '/src/canvas/CvdPreviewFilter.tsx': 1, // 色觉预览的 <filter> 容器（零尺寸、不画任何东西，只给画布挂 feColorMatrix，ADR 0210）
  '/src/components/license/FoundingPlate.tsx': 1, // 创始会员铭牌上蚀刻的镜面银标志（品牌标的实物画法，正反面共用这一个组件，官网同款；不是图标）
  '/src/components/ui/Sketch.tsx': 1, // 空状态手帐线稿（54×42 的插图，不是图标；一个 <svg> 出 11 幅）
  '/src/components/ui/EdgeProgress.tsx': 1, // 沿对话框外框走的进度描边（画的是卡片外框本身，ADR 0187 §八）
  '/src/components/ai/ElasticComposerEdge.tsx': 1, // 改图助手输入框拖文件时会变形的外框（画的是输入框本身，ADR 0175 修订 2026-11-30）
  '/src/components/ui/Spinner.tsx': 1, // 全产品唯一的加载图形（底环 + 短弧，描边下限属于它，不走图标集的比例缩放）
  '/src/components/ui/BrandMark.tsx': 1, // 品牌标（唯一出处 lib/brand.ts 的图形侧）
  '/src/components/settings/BrandLogo.tsx': 2, // 厂商标志（多色 / 渐变，图形数据在 brandLogoData.ts）+ 没有彩色版的厂商的单色图形
  '/src/components/inspector/controls/TickAndSpineDiagram.tsx': 1, // 四边刻度示意图（网格开关那枚小 svg 已随 Toggle 回收）
  '/src/components/inspector/controls/TickTaskCard.tsx': 1, // 刻度朝向示意（in/out/both）
  '/src/components/inspector/controls/HatchPicker.tsx': 1, // 填充纹样样本
  '/src/components/inspector/StrokeSection.tsx': 2, // 画布标注的线型样本 + 箭头端型样本（跟着当前值画）
  '/src/components/inspector/controls/SpineFrameCard.tsx': 1, // 边框四边示意：点亮的是当前在改的那一条边
  '/src/components/inspector/controls/ArrowPickers.tsx': 1, // 箭头头尾样本
  '/src/components/inspector/controls/LineStylePicker.tsx': 1, // 线型样本
  '/src/components/inspector/controls/MarkerPicker.tsx': 1, // 标记形状样本
  '/src/components/left/LayerGlyph.tsx': 1, // 图层树行首的对象图标：按对象自己的填充 / 描边色画（实心 + 同色系细外框、隐藏去饱和），图标集的单色 currentColor 字形表达不了这份用户数据
  '/src/components/inspector/LegendCard.tsx': 1, // 图例句柄样本（跟着 handle_* 走）
  // 画布缩略图：页面比例里按对象落位画这份文档的真实内容（审计 T04 之后
  // 画布列表与版本列表共用这一份，原来那条豁免在 left/CanvasList.tsx 上）
  '/src/components/CanvasThumb.tsx': 1,
  // 执行轨迹 waterfall 的交接连线：父智能体泳道到子智能体泳道的肘形曲线，两端按 span 起止时刻现算，不是图标
  '/src/components/ai/traceWaterfall/Handoffs.tsx': 1,
  '/src/components/inspector/controls/ErrorBarDiagram.tsx': 1, // 误差棒的线 / 端帽示意
  '/src/components/inspector/controls/ProjectionPicker.tsx': 1, // 三维投影小立方体
  '/src/components/inspector/controls/AlignRefGlyph.tsx': 1, // 「对齐到」三档示意（虚线选区 / 页面 / 实心关键对象）
  '/src/components/inspector/SeriesSwatch.tsx': 1, // 元素树行首的系列小样：按图里真实的颜色 / 线型 / 标记画
  '/src/components/datastudio/ConfirmPicker.tsx': 1, // 误差棒 / 配对 / 重复测量的示意小图（固定示意，不是用户数据）
  '/src/components/inspector/controls/ViewAngleDiagram.tsx': 1, // 三维三轴方向示意（按当前角度重画）
  '/src/components/settings/AgentIcon.tsx': 2, // Claude / OpenAI 两个品牌标
  '/src/components/onboarding/story/StoryIcons.tsx': 5, // 故事线引导的插图（ADR 0229）：选项卡上 64×48 的「数据表 + 观测点」「脚本 + 图」微缩器物、图例位置示意（画的是坐标区里的空白处）、收尾回顾逐条画合的勾圈；助手站 48×36 的小器物（连接区各行、「四件事」各格，一个 <svg> 按 kind 出 8 幅，同 Sketch）；不是图标集里的字形
  '/src/components/settings/VendorIcon.tsx': 1, // 厂商标（lobe-icons 的 path 数据，单色 currentColor）
  '/src/components/telemetry/ConsentArt.tsx': 3, // 首启询问框顶部的三幅插画（桌面 / 点阵 / 纸飞机），不是图标
  '/src/components/settings/StyleSamplePreview.tsx': 1, // 样式示例图（viewBox 单位就是 pt）
  // 图例位置：子图容器边界 + 图例此刻落在哪（跟着 loc / bbox_to_anchor 走）+ 六个
  // 外侧预设的缩略示意，全在同一张 svg 里。画的是这张图自己的几何，不是图标
  '/src/components/inspector/controls/LegendPositionPicker.tsx': 1,
  // 标注里的公式（ADR 0152 PR 4）：用户写的 LaTeX 由后端 matplotlib 排出的轮廓，与导出同一份，不是图标
  '/src/components/ui/MathFormula.tsx': 1,
  // LaTeX 源码模式下方的公式预览条：同一份排版结果，不是图标
  '/src/components/ui/MathPreviewStrip.tsx': 1,
}

/**
 * 图标 margin-top 微调的豁免表：路径 → 允许的个数。每一条都得说清「为什么 IconSlot 不够」
 * （例如图标本来就不在文字行里，而是对着一个非文字的块）。目前没有。
 */
const NUDGE_ALLOWLIST: Record<string, number> = {
  '/src/components/ui/RichTextField.tsx': 1, // 富文本框里的行内代号片（20px 高的等宽文字片，不是图标也不是记号）：它自己就是行内内容，没有可对的首行槽
}

/** 图标（或图标式加载器）身上不许出现的 margin-top 微调：mt-px / mt-0.5 / mt-1 / mt-1.5 / mt-[Npx] */
const ICON_NUDGE = /(^|\s)-?mt-(px|0\.5|1|1\.5|\[-?[\d.]+px\])(?=\s|$)/
/** 图标之外、同样对着首行文字摆的记号：复选框 / 单选 / 待办与批注记号（以及投稿检查的状态图标） */
const ICON_LIKE_TAGS = new Set(['Icon', 'Spinner', 'Checkbox', 'Radio', 'TodoMark', 'ReviewMark', 'StateMark', 'Mark'])
/** 手搓的图标槽（定尺寸的居中盒子）：不管里面是什么，都不许靠 margin-top 往下挪 */
const isIconBox = (classes: string) => /(^|\s)shrink-0(\s|$)/.test(classes) && /(^|\s)justify-center(\s|$)/.test(classes)

function stringsIn(n: ts.Node, out: string[] = []): string[] {
  if (ts.isStringLiteral(n) || ts.isNoSubstitutionTemplateLiteral(n)) out.push(n.text)
  else if (ts.isTemplateHead(n) || ts.isTemplateMiddle(n) || ts.isTemplateTail(n)) out.push(n.text)
  // 回调不能返回值：forEachChild 遇到真值就停
  ts.forEachChild(n, (c) => {
    stringsIn(c, out)
  })
  return out
}

/** `size` 是别的意思（外框边长 / 加载器尺寸）的组件，数字字面量放行 */
const NON_ICON_SIZED = new Set(['BrandMark', 'AgentIcon', 'VendorIcon', 'BrandLogo'])

/** 图标集里不是图标、但允许引入的名字 */
const NON_ICON_EXPORTS = new Set(['ICON_DEFS', 'SMALL_DEFS', 'IconComponent', 'IconProps', 'IconDef', 'IconName'])

/** 第三方图标库：一个都不许出现在 import 里 */
const FOREIGN_ICON_LIBS = new Set([
  'lucide-react',
  'lucide',
  '@heroicons/react',
  'react-icons',
  '@tabler/icons-react',
  '@radix-ui/react-icons',
  '@phosphor-icons/react',
])

/** 图标集的 import 路径：别名、相对（ui/ 内部 `./icons`、隔壁 `../ui/icons`） */
const isIconModule = (specifier: string) =>
  specifier === '@/components/ui/icons' || /(^|\/)icons$/.test(specifier)

const GLYPH_ICONS = /^[✕×✓✔✗▸▾▴▶▼◀▲►◄•●○◦⋯»«‹›]$/u
const EMOJI = /[\u{1F300}-\u{1FAFF}\u{2600}-\u{27BF}\u{2B00}-\u{2BFF}]/u

export interface Finding {
  kind:
    | 'inline-svg'
    | 'raw-size'
    | 'raw-stroke'
    | 'absolute-stroke'
    | 'alias-import'
    | 'foreign-icon-lib'
    | 'glyph'
    | 'native-summary'
    | 'icon-nudge'
    | 'xs-no-small'
  line: number
  detail: string
}

function parse(path: string, src: string) {
  return ts.createSourceFile(
    path,
    src,
    ts.ScriptTarget.Latest,
    true,
    path.endsWith('.tsx') ? ts.ScriptKind.TSX : ts.ScriptKind.TS,
  )
}

/** 一个文件的全部发现（豁免在调用方判，这里只如实报） */
export function audit(path: string, src: string): Finding[] {
  const sf = parse(path, src)
  const out: Finding[] = []
  const lineOf = (n: ts.Node) => sf.getLineAndCharacterOfPosition(n.getStart(sf)).line + 1
  const iconLocals = new Set<string>()
  const importedName = new Map<string, string>()

  const visit = (n: ts.Node) => {
    if (ts.isImportDeclaration(n) && ts.isStringLiteral(n.moduleSpecifier)) {
      const specifier = n.moduleSpecifier.text
      if (FOREIGN_ICON_LIBS.has(specifier) || specifier.startsWith('lucide-react/')) {
        out.push({ kind: 'foreign-icon-lib', line: lineOf(n), detail: specifier })
      }
      if (isIconModule(specifier)) {
        const nb = n.importClause?.namedBindings
        if (nb && ts.isNamedImports(nb)) {
          for (const el of nb.elements) {
            const imported = (el.propertyName ?? el.name).text
            iconLocals.add(el.name.text)
            importedName.set(el.name.text, imported)
            if (!(imported in ICON_DEFS) && !NON_ICON_EXPORTS.has(imported)) {
              out.push({ kind: 'alias-import', line: lineOf(el), detail: imported })
            }
          }
        }
      }
    }
    if (ts.isJsxOpeningElement(n) || ts.isJsxSelfClosingElement(n)) {
      const tag = n.tagName.getText(sf)
      // Provider 本身就是配置点，它身上的 size / strokeWidth 不算「用点手写」
      if (tag === 'IconProvider') {
        ts.forEachChild(n, visit)
        return
      }
      if (tag === 'svg') out.push({ kind: 'inline-svg', line: lineOf(n), detail: '<svg>' })
      if (tag === 'summary') out.push({ kind: 'native-summary', line: lineOf(n), detail: '<summary>' })
      const capitalized = /^[A-Z]/.test(tag)
      for (const attr of n.attributes.properties) {
        if (!ts.isJsxAttribute(attr)) continue
        const name = attr.name.getText(sf)
        if (
          name === 'className' &&
          attr.initializer &&
          stringsIn(attr.initializer).some((x) => ICON_NUDGE.test(x)) &&
          (iconLocals.has(tag) ||
            ICON_LIKE_TAGS.has(tag) ||
            /\.Icon$/.test(tag) ||
            isIconBox(stringsIn(attr.initializer).join(' ')))
        ) {
          out.push({ kind: 'icon-nudge', line: lineOf(attr), detail: `<${tag} className=…mt-*>` })
        }
        if (name === 'absoluteStrokeWidth' && iconLocals.has(tag)) {
          out.push({ kind: 'absolute-stroke', line: lineOf(attr), detail: `<${tag}>` })
        }
        if (!attr.initializer) continue
        const init = attr.initializer
        const expr = ts.isJsxExpression(init) ? init.expression : init
        const text = expr?.getText(sf) ?? ''
        if (name === 'size' && capitalized && !NON_ICON_SIZED.has(tag)) {
          const numeric =
            (expr && ts.isNumericLiteral(expr)) || (ts.isStringLiteral(init) && /^\d+$/.test(init.text))
          const isIcon = iconLocals.has(tag) || tag === 'Spinner'
          if (numeric || (isIcon && !/^ICON_SIZE(\.(xs|sm|md|lg)|\[.+\])$/.test(text))) {
            out.push({ kind: 'raw-size', line: lineOf(attr), detail: `<${tag} size=${text}>` })
          }
          // 12px 只给画了小号字形的图标（ADR 0158）：24 网格的图缩到 12px 线只剩 0.75px、落不到像素上
          const imported = importedName.get(tag)
          if (text === 'ICON_SIZE.xs' && imported && imported in ICON_DEFS && !(imported in SMALL_DEFS)) {
            out.push({ kind: 'xs-no-small', line: lineOf(attr), detail: `<${tag} size=${text}>` })
          }
        }
        // 间接渲染（`icon: Icon`）的描边也不许手写数字：加粗只有 emphasis 一档
        const numericStroke = capitalized && !!expr && ts.isNumericLiteral(expr)
        if (name === 'strokeWidth' && (iconLocals.has(tag) || numericStroke)) {
          if (!/^ICON_STROKE\.(regular|emphasis)$/.test(text)) {
            out.push({ kind: 'raw-stroke', line: lineOf(attr), detail: `<${tag} strokeWidth=${text}>` })
          }
        }
      }
    }
    if (ts.isJsxText(n)) {
      const t = n.text.trim()
      // 单独撑起一个元素的 ✕ / ▸ 才是「拿字符当图标」；`×{used}`、`{w} × {h}`
      // 里的 × 是乘号，有旁边的兄弟节点作证
      const siblings = ts.isJsxElement(n.parent)
        ? n.parent.children.filter((c) => !(ts.isJsxText(c) && c.containsOnlyTriviaWhiteSpaces))
        : []
      const alone = siblings.length === 1 && siblings[0] === n
      if (alone && GLYPH_ICONS.test(t)) out.push({ kind: 'glyph', line: lineOf(n), detail: t })
      if (EMOJI.test(t)) out.push({ kind: 'glyph', line: lineOf(n), detail: t })
    }
    if ((ts.isStringLiteral(n) || ts.isNoSubstitutionTemplateLiteral(n)) && EMOJI.test(n.text)) {
      out.push({ kind: 'glyph', line: lineOf(n), detail: n.text })
    }
    ts.forEachChild(n, visit)
  }
  visit(sf)
  return out
}

/**
 * 审计的主语始终是这次构建的完整 SOURCES 快照。
 * 原实现按 8 类规则对一千余个文件重复 ts.createSourceFile/遍历；在
 * merge_group 的满负载 Runner 上偶发超过每例 5 秒预算（issue #616）。
 * 缓存的是全部发现而非某一种 kind 的通过名单，不能跳过任何后续规则。
 */
let sourceAuditCache: Map<string, Finding[]> | null = null

function sourceAudits(): Map<string, Finding[]> {
  if (sourceAuditCache) return sourceAuditCache
  const next = new Map<string, Finding[]>()
  for (const [path, src] of Object.entries(SOURCES)) {
    if (isTest(path)) continue
    next.set(path, audit(path, src))
  }
  sourceAuditCache = next
  return next
}

function offenders(kind: Finding['kind']): string[] {
  const rows: string[] = []
  for (const [path, allFindings] of sourceAudits()) {
    const hits = allFindings.filter((f) => f.kind === kind)
    if (kind === 'inline-svg') {
      const allowed = SVG_ALLOWLIST[path] ?? 0
      if (hits.length > allowed) rows.push(`${path}（${hits.length} 处，豁免 ${allowed}）`)
      continue
    }
    if (kind === 'icon-nudge') {
      const allowed = NUDGE_ALLOWLIST[path] ?? 0
      if (hits.length > allowed) rows.push(...hits.map((h) => `${path}:${h.line} ${h.detail}（豁免 ${allowed}）`))
      continue
    }
    if (kind === 'native-summary' && path === '/src/components/ui/Details.tsx') continue
    for (const h of hits) rows.push(`${path}:${h.line} ${h.detail}`)
  }
  return rows
}

describe('图标只有一套：components/ui/icons + Icon.tsx 的阶梯', () => {
  // 每类规则依然检查整仓；只在一次 beforeAll 中解析 AST，避免每个 it 重扫。
  // 独立钉住 30s 初始化预算，错误仍让整组红，而非调高所有测试的默认超时。
  beforeAll(() => {
    sourceAudits()
  }, 30_000)

  it('完整源码扫描在全部规则之间只解析一次，保留原始问题类别', () => {
    const first = sourceAudits()
    expect(first).toBe(sourceAudits())
    expect(first.size).toBe(Object.keys(SOURCES).filter((path) => !isTest(path)).length)
    expect(first.size).toBeGreaterThan(100)
    expect([...first.values()].every((findings) => Array.isArray(findings))).toBe(true)
    // 不允许把缓存缩成“没有违规”的结果：与独立的 audit() 对比同一份源码。
    const target = '/src/components/ui/Details.tsx'
    expect(first.get(target)).toEqual(audit(target, SOURCES[target]))
  })

  it('没有手写的内联 svg 图标（样本图 / 画布本体 / 品牌标 / 图标集本体按个数豁免）', () => {
    expect(
      offenders('inline-svg'),
      '这些文件里有超出豁免个数的内联 <svg>；图标从 ui/icons 取，样本图要加豁免就写清它画的是什么用户数据',
    ).toEqual([])
  })

  it('豁免表里的每个文件都还存在、个数没有虚高', () => {
    for (const [path, allowed] of Object.entries(SVG_ALLOWLIST)) {
      const src = SOURCES[path]
      expect(src, `${path} 已不存在，把它从豁免表里删掉`).toBeDefined()
      const n = audit(path, src!).filter((f) => f.kind === 'inline-svg').length
      expect(n, `${path} 实际 ${n} 处内联 svg，豁免却给了 ${allowed}——把数字收紧`).toBe(allowed)
    }
  })

  it('图标的尺寸都来自 ICON_SIZE，没有数字字面量', () => {
    expect(offenders('raw-size'), '尺寸只有 xs/sm/md/lg 四档，写成 size={ICON_SIZE.sm}').toEqual([])
  })

  it('描边粗细由 IconProvider 统一给，不在用点手写', () => {
    expect(offenders('raw-stroke'), '要加粗只有 ICON_STROKE.emphasis 一档（填色方块里的对勾）').toEqual([])
    expect(offenders('absolute-stroke'), '描边按比例缩放，没有 absoluteStrokeWidth 这回事').toEqual([])
  })

  it('12px 只用画了小号字形的图标（SMALL_DEFS），其余用 16px', () => {
    expect(
      offenders('xs-no-small'),
      '这些图标没有 12px 小号字形：改用 ICON_SIZE.sm，或者在 defs.ts 的 SMALL_DEFS 里给它画一份',
    ).toEqual([])
  })

  it('从图标集引入的都是图标集里有的名字（别名会让同一张图有两个名字）', () => {
    expect(offenders('alias-import')).toEqual([])
  })

  it('没有任何第三方图标库（lucide-react 已拆掉，别装回来）', () => {
    expect(offenders('foreign-icon-lib')).toEqual([])
  })

  it('没有拿 Unicode 字符或 emoji 当图标', () => {
    expect(offenders('glyph')).toEqual([])
  })

  it('折叠块都走 ui/Details，没有裸的原生 <summary>', () => {
    expect(offenders('native-summary'), '用 Details / Summary（折叠箭头是图标集的，不是浏览器的三角）').toEqual(
      [],
    )
  })

  it('图标不靠 margin-top 凑对齐（图标 + 文字行用 IconSlot）', () => {
    expect(
      offenders('icon-nudge'),
      '图标 + 文字行：行容器 items-start，图标包进 <IconSlot>，不要给图标写 mt-*',
    ).toEqual([])
  })

  it('图标 margin-top 豁免表里的每个文件都还存在、个数没有虚高', () => {
    for (const [path, allowed] of Object.entries(NUDGE_ALLOWLIST)) {
      expect(SOURCES[path], `${path} 已不存在，把它从豁免表里删掉`).toBeDefined()
      const n = audit(path, SOURCES[path]!).filter((f) => f.kind === 'icon-nudge').length
      expect(n, `${path} 实际 ${n} 处，豁免却给了 ${allowed}`).toBe(allowed)
    }
  })

  it('图标集里每个名字都渲染得出来（几何定义不缺项）', () => {
    for (const [name, def] of Object.entries(ICON_DEFS as Record<string, IconDef>)) {
      const parts = [...(def.s ?? []), ...(def.f ?? [])]
      expect(parts.length, `${name} 一条路径都没有`).toBeGreaterThan(0)
      for (const p of [...parts, ...(def.k ?? []), ...(def.o ?? [])]) {
        const d = typeof p === 'string' ? p : p.d
        expect(d, `${name} 的路径不是以 M 开头`).toMatch(/^M[-\d.]/)
        expect(d, `${name} 的路径里有 NaN`).not.toMatch(/NaN|undefined/)
      }
    }
  })
})

describe('自检：判据认得出每一种违规（不是空门禁）', () => {
  const kinds = (src: string) => audit('/x/a.tsx', src).map((f) => f.kind)
  const head = "import { Check } from '@/components/ui/icons'\n"

  it('内联 svg', () => {
    expect(kinds('const a = <svg width="11"><path d="M0 0" /></svg>')).toContain('inline-svg')
    expect(kinds('// 注释里提 <svg> 不算\nconst a = <span />')).not.toContain('inline-svg')
  })

  it('数字尺寸：直接用的与间接渲染的都抓', () => {
    expect(kinds(head + 'const a = <Check size={13} />')).toContain('raw-size')
    expect(kinds(head + 'const a = <Check size="13" />')).toContain('raw-size')
    expect(kinds(head + 'const a = <Check size={someVar} />')).toContain('raw-size')
    expect(kinds('const a = <Icon size={12} />')).toContain('raw-size')
    expect(kinds(head + 'const a = <Check size={ICON_SIZE.sm} />')).not.toContain('raw-size')
    expect(kinds(head + 'const a = <Check />')).not.toContain('raw-size')
    expect(kinds('const a = <BrandMark size={20} />')).not.toContain('raw-size')
    expect(kinds('const a = <Icon size={size} />')).not.toContain('raw-size')
    expect(kinds('const a = <Button size="sm" />')).not.toContain('raw-size')
    // ui/ 内部的相对路径也算图标集
    expect(kinds("import { Check } from './icons'\nconst a = <Check size={13} />")).toContain('raw-size')
  })

  it('12px 没有小号字形', () => {
    expect(kinds("import { Trash2 } from '@/components/ui/icons'\nconst a = <Trash2 size={ICON_SIZE.xs} />")).toContain(
      'xs-no-small',
    )
    expect(kinds(head + 'const a = <Check size={ICON_SIZE.xs} />')).not.toContain('xs-no-small')
    expect(kinds("import { Trash2 } from '@/components/ui/icons'\nconst a = <Trash2 size={ICON_SIZE.sm} />")).not.toContain(
      'xs-no-small',
    )
  })

  it('描边', () => {
    expect(kinds(head + 'const a = <Check strokeWidth={3} />')).toContain('raw-stroke')
    expect(kinds(head + 'const a = <Check strokeWidth={ICON_STROKE.emphasis} />')).not.toContain('raw-stroke')
    expect(kinds(head + 'const a = <Check absoluteStrokeWidth />')).toContain('absolute-stroke')
    expect(kinds('const a = <path strokeWidth={1} />')).not.toContain('raw-stroke')
  })

  it('别名引入与第三方图标库', () => {
    expect(kinds("import { AlertTriangle } from '@/components/ui/icons'")).toContain('alias-import')
    expect(kinds("import { TriangleAlert, type IconComponent } from '@/components/ui/icons'")).not.toContain(
      'alias-import',
    )
    expect(kinds("import { AlertTriangle } from 'somewhere-else'")).not.toContain('alias-import')
    expect(kinds("import { X } from 'lucide-react'")).toContain('foreign-icon-lib')
    expect(kinds("import { X } from 'lucide-react/icons/x'")).toContain('foreign-icon-lib')
    expect(kinds("import { X } from '@/components/ui/icons'")).not.toContain('foreign-icon-lib')
  })

  it('图标 margin-top 微调：直接写、cn() 里写、模板串里写都抓；IconSlot 与别的元素不抓', () => {
    expect(kinds(head + 'const a = <Check className="mt-0.5 shrink-0" />')).toContain('icon-nudge')
    expect(kinds(head + 'const a = <Check className="shrink-0 mt-[3px]" />')).toContain('icon-nudge')
    expect(kinds(head + "const a = <Check className={cn('shrink-0', on && 'mt-px')} />")).toContain('icon-nudge')
    expect(kinds(head + 'const a = <Check className={`mt-1 ${tone}`} />')).toContain('icon-nudge')
    expect(kinds('const a = <Icon size={s} className="mt-0.5" />')).toContain('icon-nudge')
    expect(kinds('const a = <Spinner className="mt-px" />')).toContain('icon-nudge')
    expect(kinds(head + 'const a = <Check className="mt-4" />')).not.toContain('icon-nudge')
    expect(kinds(head + 'const a = <Check className="shrink-0 text-ink-3" />')).not.toContain('icon-nudge')
    expect(kinds('const a = <p className="mt-0.5" />')).not.toContain('icon-nudge')
    expect(kinds('const a = <IconSlot><Check /></IconSlot>')).not.toContain('icon-nudge')
    // 首行记号与手搓的图标槽同样抓：复选框 / 单选 / 待办记号、`st.Icon` 这类间接图标
    for (const tag of ['Checkbox', 'Radio', 'TodoMark', 'ReviewMark', 'StateMark']) {
      expect(kinds(`const a = <${tag} className="mt-0.5" />`), tag).toContain('icon-nudge')
    }
    expect(kinds("const a = <st.Icon className={cn('mt-[2px] shrink-0', c)} />")).toContain('icon-nudge')
    expect(kinds('const a = <span className="mt-0.5 flex h-4 w-4 shrink-0 items-center justify-center" />')).toContain(
      'icon-nudge',
    )
    expect(kinds('const a = <label className="mt-0.5 flex items-start gap-2" />')).not.toContain('icon-nudge')
  })

  it('原生 summary', () => {
    expect(kinds('const a = <details><summary>x</summary></details>')).toContain('native-summary')
    expect(kinds('const a = <Details><Summary>x</Summary></Details>')).not.toContain('native-summary')
  })

  it('字符图标与 emoji', () => {
    expect(kinds('const a = <button>✕</button>')).toContain('glyph')
    expect(kinds('const a = <span>▸</span>')).toContain('glyph')
    // 单独一个 × 是「删除」图标；夹在尺寸里的 × 是乘号，下面那条负例守着它
    expect(kinds('const a = <span aria-hidden>×</span>')).toContain('glyph')
    expect(kinds("const a = t('x', { hint: '🎉 done' })")).toContain('glyph')
    expect(kinds('const a = <span>{`⇧${MOD}S`}</span>')).not.toContain('glyph')
    expect(kinds('const a = <span>80 × 57 mm</span>')).not.toContain('glyph')
    expect(kinds('const a = <span>×{used}</span>')).not.toContain('glyph')
    expect(kinds('const a = <span>{w} × {h}</span>')).not.toContain('glyph')
  })
})

describe('图标组件：默认档、选中态、无障碍', () => {
  async function mount(node: React.ReactNode) {
    const host = document.createElement('div')
    document.body.appendChild(host)
    const root = createRoot(host)
    globalThis.IS_REACT_ACT_ENVIRONMENT = true
    await act(async () => root.render(node))
    return {
      svg: (id: string) => host.querySelector<SVGSVGElement>(`[data-testid="${id}"]`)!,
      unmount: async () => {
        await act(async () => root.unmount())
        host.remove()
      },
    }
  }

  it('默认 sm 档 + regular 描边 + 不被压扁 + 按名字的类名', async () => {
    const m = await mount(
      <IconProvider>
        <X data-testid="plain" />
        <ChevronRight data-testid="md" size={ICON_SIZE.md} />
      </IconProvider>,
    )
    const plain = m.svg('plain')
    expect(plain.getAttribute('width')).toBe(String(ICON_SIZE.sm))
    expect(plain.getAttribute('height')).toBe(String(ICON_SIZE.sm))
    expect(plain.getAttribute('stroke-width')).toBe(String(ICON_STROKE.regular))
    expect(plain.getAttribute('class')).toContain('shrink-0')
    expect(plain.getAttribute('class')).toContain('icon-x')
    // 描边按比例：改了尺寸，属性值不变（viewBox 24 里的 1.5，画到 16px 上正好 1px）
    const md = m.svg('md')
    expect(md.getAttribute('width')).toBe(String(ICON_SIZE.md))
    expect(md.getAttribute('stroke-width')).toBe(String(ICON_STROKE.regular))
    expect(md.getAttribute('class')).toContain('icon-chevron-right')
    await m.unmount()
  })

  it('清晰度（ADR 0157）：描边 1.5、默认档 16，几何都落在 0.75 网格上（吸附后再吸一次不变）', () => {
    expect(ICON_STROKE.regular).toBe(1.5)
    expect(ICON_SIZE.sm).toBe(16)
    const off: string[] = []
    for (const [name, def] of Object.entries(ICON_DEFS) as [string, IconDef][]) {
      for (const v of [def, def.sel].filter(Boolean) as IconDef[]) {
        for (const list of ['s', 'f', 'k', 'o'] as const) {
          for (const p of v[list] ?? []) {
            const d = typeof p === 'string' ? p : p.d
            if (snapPathToPixelGrid(d) !== d) off.push(`${name}.${list}: ${d.slice(0, 40)}`)
          }
        }
      }
    }
    expect(off).toEqual([])
    // 反证：没吸附的原值会被抓出来
    expect(snapPathToPixelGrid('M3.5 7.5h8.75')).not.toBe('M3.5 7.5h8.75')
  })

  it('没套 Provider 也是同一套默认档（图标集自己的默认就是阶梯）；Provider 只是根上改默认的地方', async () => {
    const m = await mount(
      <>
        <X data-testid="bare" />
        <IconProvider size={ICON_SIZE.lg}>
          <X data-testid="lg" />
        </IconProvider>
      </>,
    )
    expect(m.svg('bare').getAttribute('width')).toBe(String(ICON_SIZE.sm))
    expect(m.svg('bare').getAttribute('stroke-width')).toBe(String(ICON_STROKE.regular))
    expect(m.svg('lg').getAttribute('width')).toBe(String(ICON_SIZE.lg))
    await m.unmount()
  })

  it('filled 渲染实心孪生；没有孪生的图标忽略它', async () => {
    const m = await mount(
      <>
        <Circle data-testid="outline" />
        <Circle data-testid="filled" filled />
        <Type data-testid="type-filled" filled />
      </>,
    )
    expect(m.svg('outline').querySelectorAll('path[fill="currentColor"]').length, '描边态没有填色').toBe(0)
    expect(m.svg('filled').querySelectorAll('path[fill="currentColor"]').length).toBe(1)
    // Type 没有孪生：filled 与否渲染一样
    expect(m.svg('type-filled').querySelector('mask')).toBeNull()
    expect(m.svg('type-filled').querySelectorAll('path').length).toBe(2)
    await m.unmount()
  })

  it('状态记号默认就是实心底 + 蒙版挖空符号（ADR 0158），同页两个蒙版 id 不串', async () => {
    const m = await mount(
      <>
        <TriangleAlert data-testid="a" />
        <TriangleAlert data-testid="b" />
      </>,
    )
    const a = m.svg('a')
    expect(a.querySelector('mask'), '用蒙版挖出叹号').not.toBeNull()
    expect(a.querySelectorAll('g[mask] path[fill="currentColor"]').length).toBeGreaterThan(0)
    expect(a.querySelector('mask')!.id).not.toBe(m.svg('b').querySelector('mask')!.id)
    await m.unmount()
  })

  it('12px 换画小号字形、线按 1px 画；16px 仍是 24 网格的大图', async () => {
    const m = await mount(
      <>
        <X data-testid="xs" size={ICON_SIZE.xs} />
        <X data-testid="sm" size={ICON_SIZE.sm} />
        <Type data-testid="no-small" size={ICON_SIZE.xs} />
      </>,
    )
    const ds = (id: string) => [...m.svg(id).querySelectorAll('path')].map((p) => p.getAttribute('d'))
    expect(ds('xs')).toEqual(SMALL_DEFS.X!.s)
    expect(m.svg('xs').getAttribute('stroke-width')).toBe('2')
    expect(ds('sm')).toEqual(ICON_DEFS.X.s)
    expect(m.svg('sm').getAttribute('stroke-width')).toBe(String(ICON_STROKE.regular))
    // 没有小号的照旧画大图（门禁另外拦着不让这么用）
    expect(ds('no-small')).toEqual(ICON_DEFS.Type.s)
    await m.unmount()
  })

  it('无障碍：默认 aria-hidden，给了 aria-label 就是一张有名字的图', async () => {
    const m = await mount(
      <>
        <X data-testid="deco" />
        <X data-testid="named" aria-label="关闭" />
      </>,
    )
    expect(m.svg('deco').getAttribute('aria-hidden')).toBe('true')
    expect(m.svg('named').getAttribute('aria-hidden')).toBeNull()
    expect(m.svg('named').getAttribute('aria-label')).toBe('关闭')
    await m.unmount()
  })
})

declare global {
  // eslint-disable-next-line no-var
  var IS_REACT_ACT_ENVIRONMENT: boolean
}
