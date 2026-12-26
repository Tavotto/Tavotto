/**
 * 统一检查服务（ADR 0030）。**全产品只有这一处回答「这份项目有什么问题」。**
 *
 * ```text
 * Style   图长什么样      Spec  图要满足什么      Export  文件怎么生成
 *                          └── Validation 只读 Spec 求值，不改图
 * ```
 *
 * 与 `lib/preflight.ts` 的分工是**求值 vs. 导航**：
 *
 * * `preflight.ts` 是**规则求值器**（两份，Python 侧那份服务 MCP，
 *   靠 `tests/golden/preflight_vectors.json` 对齐）。它回答「过没过」。
 * * 本文件把求值结果接成**能定位的问题**：补上画布维度、把聚合项摊成逐条
 *   命中、认出该跳到哪个对象/哪个字段、算出稳定指纹。它回答「谁没过、
 *   点一下去哪」。
 *
 * **阈值一个字都不在这里。** 规范来自 `lib/specBinding.resolveCheckSpec()`（检查依据）；样式默认走 `resolveStyleSpec()`
 * ——「这个项目按哪套规范检查」的唯一判据（ADR 0029）。
 *
 * ### 三类规则（不混在一起）
 *
 * | 类 | 什么时候能判 | 谁产生 |
 * | --- | --- | --- |
 * | Document / Object | 编辑时实时可见 | `preflight.runSpec()` |
 * | Export context | 选了格式与 PPI 之后 | 本文件的 `exportContextIssues()` |
 * | Readiness | 项目接入事实 | `engine/readiness.py`（**不进这里**，面板上另给一条出口） |
 *
 * Readiness 刻意不产生 issue：「这张图还没连上脚本」与「这张图字号偏小」是
 * 两件不同的事，混进同一个清单之后用户既分不清轻重，也找不到各自的下一步。
 */
import type { ExportRoute } from './exportRoute'
import { formatMessage, msg, type UiMessage } from '@/i18n'
import type { Manifest, PanelInfo } from './api'
import { exactPanelRender, type PanelRender } from '@/store/renderStore'
import { singleFigureOf } from './figuresOf'
import { frameCanvasOf } from './framePad'
import { fixOptions, fixRoute, LEGEND_FOLLOW_RULE, planFix } from './issueFix'
import { legendFollowTarget } from './legendModel'
import { severityOf, type PublicationProfile, type Severity } from './profile'
import {
  buildOriginalSpec,
  buildSpec,
  runSpec,
  type PreflightIssue,
  type PreflightOccurrence,
  type PreflightSpec,
} from './preflight'
import type { CanvasData, CanvasObject, FigureDocument, FramePad } from '@/types/document'
import { subplotLookup, type SubplotPart } from './subplotParts'
import { displayText } from './richText'
import type { PanelSourceEvidence } from './panelSourceEvidence'

/* ------------------------------ Issue 模型 -------------------------------- */

/**
 * 稳定对象引用。**四个维度缺一不可**——`canvasId` 正是改造前缺的那一维：
 * 多画布项目里「那个对象」必须说得出在哪张画布上，否则定位只能在当前画布
 * 里瞎找，找不到就静默什么都不做。
 */
export interface ObjectRef {
  documentId: string
  canvasId: string
  /** 画布对象 id（页面级问题为 null） */
  objectId: string | null
  /** 图内元素 gid（面板级 / 页面级问题为 null）。**绝不进用户可见文案** */
  gid: string | null
}

/** 问题指向的东西是什么——界面据此说人话，不读 gid。 */
export interface IssueSubject {
  kind: 'page' | 'object' | 'element'
  objectType?: CanvasObject['type']
  /** 用户看得懂的对象名（面板名 / 文字前几个字）；没有就 null */
  objectName?: string
  /** 引擎给的元素标签（中文散文），渲染时过 `engineLabel()` 换成界面语言 */
  elementLabel?: string
  elementRole?: string
  /**
   * 元素所在的子图簇（`lib/subplotParts.ts`）：问题面板「按图」看时据此把一张组图
   * 拆成 (a)(b)(c)。图里只有一个子图、或元素不在任何 axes 里（suptitle）时缺席
   */
  part?: SubplotPart
}

export type FixKind = 'none' | 'safe_auto' | 'user_choice'

/** 规则属于哪一类上下文。 */
export type IssueContext = 'document' | 'export'

export interface ValidationIssue {
  /** = `fingerprint`。无变化时逐字稳定，UI 拿它当 key，值变了也不闪 */
  issueId: string
  ruleCode: string
  severity: Severity
  context: IssueContext
  objectRef: ObjectRef
  subject: IssueSubject
  /** 命中的属性（`fontsize` / `sizePt` / `page.w`…）；说不出来时 null */
  propertyPath: string | null
  /** 完整成文的描述符（**不是翻好的字符串**：切语言要跟着换） */
  message: UiMessage
  /** 量化细节（结构化、可安全展示）；技术详情默认折叠 */
  technicalDetails: Record<string, unknown>
  fixKind: FixKind
}

/**
 * 指纹 = 规则 + 对象 + 元素 + 属性。**刻意不含当前值**：7.5pt 改成 7.6pt
 * 仍然是同一条问题，指纹跟着值走的话每敲一个数字整行都会被 React 当成新
 * 节点重建——焦点掉、动效重播、展开状态丢。
 */
export function fingerprintOf(
  ruleCode: string,
  ref: ObjectRef,
  propertyPath: string | null,
): string {
  return [ruleCode, ref.canvasId, ref.objectId ?? '', ref.gid ?? '', propertyPath ?? ''].join('|')
}

/* ------------------------------ 规则目录 ---------------------------------- */

/**
 * 问题面板「按类别」看时这条规则归哪一类（2026-09-28 问题面板卡片化）。
 * 类别是**导航属性**，与 `fix` 一样写在目录里：每条登记的规则都必须带一个，
 * 漏写是编译错误；目录里没有的 code 落 `other`，绝不按名字猜。
 */
export type ProblemCategory = 'text' | 'lines' | 'layout' | 'color' | 'file' | 'other'

/**
 * 问题的性质：`science` = 科学表达（图本身表达得对不对），`spec` = 图片规范（期刊 / 版式 / 文件要求）。
 * 只用于「建议」档行尾的灰字标注；每条登记的规则都必须带一个（漏写是编译错误）。
 */
export type ProblemDomain = 'science' | 'spec'

/**
 * 每条规则的**导航属性**：属于哪类上下文、有没有确定安全的修复、在问题面板里归哪一类。
 *
 * `fix` 是**规则的意图**，不是这一条命中的结论——真正能不能修由
 * `issueFix.planFix()` 用当前值与当前规范算，算不出来就降回 `none`。
 * 两层都要有：只有目录的话会给出一颗按了没反应的「修复」按钮，只有
 * planFix 的话每次渲染都要为每条问题算一遍计划。
 */
const RULES: Record<
  string,
  { category: ProblemCategory; domain: ProblemDomain; context: IssueContext; fix: FixKind; placement?: true }
> = {
  'page-width': { category: 'layout', domain: 'spec', context: 'document', fix: 'user_choice' },
  'page-width-min': { category: 'layout', domain: 'spec', context: 'document', fix: 'none' },
  'panel-label-style': { category: 'text', domain: 'spec', context: 'document', fix: 'safe_auto' },
  'page-height': { category: 'layout', domain: 'spec', context: 'document', fix: 'none' },
  'page-aspect': { category: 'layout', domain: 'spec', context: 'document', fix: 'none' },
  'missing-asset': { category: 'file', domain: 'spec', context: 'document', fix: 'none' },
  'render-error': { category: 'file', domain: 'spec', context: 'document', fix: 'none' },
  'stale-render': { category: 'file', domain: 'spec', context: 'document', fix: 'none' },
  'unapplied-override': { category: 'file', domain: 'spec', context: 'document', fix: 'none' },
  'raster-dpi': { category: 'file', domain: 'spec', context: 'document', fix: 'none' },
  // 自动识别「看起来是线条图」且低于线条图下限：只是提示（用户在面板上把图的种类改成「照片」即消失），不是判据
  'raster-dpi-kind-hint': { category: 'file', domain: 'spec', context: 'document', fix: 'none' },
  'raster-text-not-verifiable': { category: 'file', domain: 'spec', context: 'document', fix: 'none' },
  'panel-text-not-verifiable': { category: 'file', domain: 'spec', context: 'document', fix: 'none' },
  'font-below-absolute-floor': { category: 'text', domain: 'spec', context: 'document', fix: 'safe_auto' },
  'font-too-small': { category: 'text', domain: 'spec', context: 'document', fix: 'safe_auto' },
  'font-too-large': { category: 'text', domain: 'spec', context: 'document', fix: 'safe_auto' },
  // 期刊「说明」的建议字号（suggestion 级，不是判据）：改不改是用户的判断，所以不给自动修复
  'font-size-recommended': { category: 'text', domain: 'spec', context: 'document', fix: 'none' },
  // 期刊要求无衬线而图里用了衬线（suggestion 级，不是判据）：换哪个无衬线字体是作者的选择，不给自动修复
  'font-family-serif': { category: 'text', domain: 'spec', context: 'document', fix: 'none' },
  // 改成规范的拉丁字体是确定的；「装没装」由后端对真实渲染里画字的那张脸核验
  // （没装就如实退出，ADR 0080），所以它进了 safe_auto
  'font-family-substituted': { category: 'text', domain: 'spec', context: 'document', fix: 'safe_auto' },
  'cjk-fallback-missing': { category: 'text', domain: 'spec', context: 'document', fix: 'none' },
  // 两条都 `fix: 'none'`：能修的动作是「换一个画得出这些字的字体」，
  // 而换哪一个只有用户说得出（自动挑一个会让同一份文档在两台机器上不一样）。
  'glyph-missing': { category: 'text', domain: 'spec', context: 'document', fix: 'none' },
  'glyph-substituted': { category: 'text', domain: 'spec', context: 'document', fix: 'none' },
  // 公式排不出来：能修的动作是改公式本身（只有用户说得出写什么），所以 `fix: 'none'`；点击定位到那条文字
  'math-unrenderable': { category: 'text', domain: 'spec', context: 'document', fix: 'none' },
  // 原图字体在这台电脑上用不了（ADR 0164）：名字保留、导出按回退族画；修法是装回字体或自己改族，没有安全的自动修
  'source-font-unavailable': { category: 'text', domain: 'spec', context: 'document', fix: 'none' },
  // 修法是外边距重排（ADR 0051 的 `adapt_margins`）：挪子图、不挪那条文字，有位移预算，
  // 改完真实渲染裁决；放不下就如实说「放不下」、一个字不改（ADR 0080）
  'element-outside-figure': { category: 'layout', domain: 'spec', context: 'document', fix: 'safe_auto' },
  'text-weight-policy': { category: 'text', domain: 'spec', context: 'document', fix: 'safe_auto' },
  'legend-frame': { category: 'layout', domain: 'spec', context: 'document', fix: 'safe_auto' },
  'legend-font-size': { category: 'text', domain: 'spec', context: 'document', fix: 'safe_auto' },
  'tick-direction': { category: 'lines', domain: 'spec', context: 'document', fix: 'safe_auto' },
  'spines-not-enclosed': { category: 'lines', domain: 'spec', context: 'document', fix: 'safe_auto' },
  'line-width-off-preset': { category: 'lines', domain: 'spec', context: 'document', fix: 'safe_auto' },
  // 数据线比期刊要求的下限细：线宽是脚本里的数，没有安全的自动加粗（会改变图的外观与重叠），回脚本 / 属性里改
  'line-width-below-min': { category: 'lines', domain: 'spec', context: 'document', fix: 'none' },
  // V-001 对数轴上有 ≤ 0 的值画不出来：绝不自动修（改 symlog / 线性轴、删点都是科学决策，归用户）
  'log-axis-nonpositive': { category: 'lines', domain: 'science', context: 'document', fix: 'none' },
  // V-002 线性轴上柱的基线被截掉：绝不自动修（从 0 起还是改成点图是作者的决定）
  'bar-baseline-truncated': { category: 'lines', domain: 'science', context: 'document', fix: 'none' },
  // 图例示意与它代表的曲线 / 柱样式不一致：没有对所有情形都成立的安全目标值，所以不进 safe_auto（不进「全部修复」）。
  // 给一颗用户逐条点的单项按钮「让图例跟随曲线」（`user_choice`，ADR 0219 §四）：删图例项上的 handle_* 并写 binding = follow_source
  // （只写 binding 修不好），与检查器「恢复跟随」共用 `legendModel.followSourcePlan`；只在写入后绑定指向这次核实的同一条曲线时
  // 才有（`buildIssue` 校验，不满足回 none，点击仍定位到那一项）
  'legend-style-mismatch': { category: 'color', domain: 'science', context: 'document', fix: 'user_choice' },
  // 代理句柄（脚本自己画的示意线）与按文字唯一对上的曲线不一致：改的是脚本，没有一键修复（ADR 0219 修订 2026-12-14）
  'legend-handle-style-mismatch': { category: 'color', domain: 'spec', context: 'document', fix: 'none' },
  // ADR 0219 关系层（结论在 worker，预检只折叠）：「以哪边为准」由作者定，不给一键修复
  'errorbar-color-mismatch': { category: 'color', domain: 'science', context: 'document', fix: 'none' },
  'condition-style-mismatch': { category: 'color', domain: 'science', context: 'document', fix: 'none' },
  'colorbar-range-clipped': { category: 'color', domain: 'science', context: 'document', fix: 'none' },
  'twin-axis-color-mismatch': { category: 'color', domain: 'science', context: 'document', fix: 'none' },
  'annotation-target-outside': { category: 'layout', domain: 'science', context: 'document', fix: 'none' },
  // V-011 干涉（真实渲染几何上撞上了）：修法是挪图例 / 重排外边距，要真实渲染裁决、可能放不下
  // （ADR 0051 的保留式规范化），目标值不唯一，不进 safe_auto；`specfix.FIXABLE_RULES` 也不含它们
  // ux31 第 8 条：画布文字（含序号）压住图内文字——挪文字或调图间距，目标位置不唯一；判不了的另给一条「无法核验」
  'canvas-text-over-figure-text': { category: 'layout', domain: 'spec', context: 'document', fix: 'none' },
  'figure-font-inconsistent': { category: 'text', domain: 'spec', context: 'document', fix: 'none' },
  'canvas-text-not-verifiable': { category: 'file', domain: 'spec', context: 'document', fix: 'none' },
  'text-overlap': { category: 'layout', domain: 'spec', context: 'document', fix: 'none' },
  'text-over-axes': { category: 'layout', domain: 'spec', context: 'document', fix: 'none' },
  'legend-over-data': { category: 'layout', domain: 'spec', context: 'document', fix: 'none' },
  'axis-label-format': { category: 'text', domain: 'science', context: 'document', fix: 'none' },
  'axis-label-missing': { category: 'text', domain: 'science', context: 'document', fix: 'none' },
  'discouraged-colormap': { category: 'color', domain: 'science', context: 'document', fix: 'none' },
  'palette-semantic': { category: 'color', domain: 'science', context: 'document', fix: 'none' },
  'tick-label-count': { category: 'lines', domain: 'science', context: 'document', fix: 'none' },
  'bar-without-errorbar': { category: 'color', domain: 'science', context: 'document', fix: 'none' },
  'fit-without-ci': { category: 'color', domain: 'science', context: 'document', fix: 'none' },
  'palette-line-markers': { category: 'color', domain: 'science', context: 'document', fix: 'none' },
  /*
   * `placement`：判的是**这个对象在画布页面上怎么摆**（`preflight._check_geometry`
   * 只读画布 rect_mm 与页面）。按原图导出时产物的页面盒 = 图幅、画布的 x/y/w/h
   * 不进产物（ADR 0031 §original），这几条的主语不在这次导出里——按原图裁范围时
   * （`summaryFor({ objectId })` / `rawIssuesForObject()`）不算（QA FLAG-B1：
   * 177.8 mm 的图摆在 150 mm 画布上，「仅此图」的原图导出被「超出页面范围」阻断）。
   * `hidden` 刻意不在里面：隐藏的图不做图内检查，那条 warn 是原图范围下唯一提示。
   */
  'out-of-page': { category: 'layout', domain: 'spec', context: 'document', fix: 'none', placement: true },
  'outside-margin': { category: 'layout', domain: 'spec', context: 'document', fix: 'none', placement: true },
  'overlap': { category: 'layout', domain: 'spec', context: 'document', fix: 'none', placement: true },
  'hidden': { category: 'layout', domain: 'spec', context: 'document', fix: 'none' },
}

/** 规则目录里没登记的 code：按 document / 不可自动修复处理，绝不猜。 */
const UNKNOWN_RULE = {
  category: 'other' as ProblemCategory,
  context: 'document' as IssueContext,
  fix: 'none' as FixKind,
}

/** 规则的性质；目录里没有的 code 返回 null（不猜、不标）。 */
export const ruleDomain = (code: string): ProblemDomain | null => RULES[code]?.domain ?? null

export const ruleEntry = (code: string) => RULES[code] ?? UNKNOWN_RULE

/**
 * 这条规则在「按原图导出」时还算不算。画布摆放类（`placement`）不算；
 * 目录里没登记的 code 照算（绝不猜——宁可多报一条也不静默放行）。
 */
export const appliesToOriginal = (code: string): boolean => !ruleEntry(code).placement

/** 目录里登记过的全部 rule code（看护用例拿它与求值器对拍）。 */
export const knownRuleCodes = (): string[] => Object.keys(RULES).sort()

/* ---------------------------- 求值 → 可定位问题 ---------------------------- */

export interface CanvasInput {
  canvasId: string
  canvasName: string
  doc: FigureDocument
  profile: PublicationProfile
}

export interface ValidateInput {
  documentId: string
  canvases: CanvasInput[]
  assets: Record<string, PanelInfo>
  render: { byKey: Record<string, PanelRender>; latest: Record<string, string> }
  sources?: PanelSourceEvidence
}

/** 一次检查的结果。**按画布分片存**，改一张画布只重算那一片。 */
export interface CanvasResult {
  canvasId: string
  canvasName: string
  issues: ValidationIssue[]
  /**
   * 求值器的**聚合投影**（`PreflightIssue`），原样留着。
   *
   * proof report 与 MCP 那条入口认的是这个形状（id / severity / object_ids /
   * gids / detail），而它是**同一次求值**的产物——导出对话框据此不必再跑第二
   * 遍求值器（ADR 0030 §导出）。两份投影，一次计算。
   */
  raw: PreflightIssue[]
}

/**
 * 找出这条命中指向的对象，给出人话主语。
 *
 * 元素名取 manifest 里引擎给的 `label`（「X 轴标题」「图例」这类），
 * **不是 gid**；取不到就退到角色名，再取不到就只说面板名。
 */
function subjectOf(
  doc: FigureDocument,
  occ: PreflightOccurrence,
  manifestOf: (objectId: string) => Manifest | null,
): IssueSubject {
  if (!occ.objectId) return { kind: 'page' }
  const obj = doc.objects.find((o) => o.id === occ.objectId)
  const objectName =
    obj?.type === 'panel'
      ? (obj.name ?? obj.fileId)
      : obj?.type === 'text'
        ? displayText(obj.text, obj.textFormat).trim().slice(0, 24) || undefined
        : undefined
  if (!occ.gid) {
    return { kind: 'object', objectType: obj?.type, objectName }
  }
  const manifest = manifestOf(occ.objectId)
  const el = manifest?.elements?.find((e) => e.gid === occ.gid)
  const part = manifest ? subplotLookup(manifest)(occ.gid) : null
  return {
    kind: 'element',
    objectType: obj?.type,
    objectName,
    elementLabel: el?.label,
    elementRole: el?.role,
    ...(part ? { part } : {}),
  }
}

/**
 * 一张画布 → 可定位问题清单。
 *
 * 聚合项摊成逐条命中：一行一个真实对象，各带自己那句话与自己那份细节。
 * 摊开而不是照搬聚合项，是因为聚合项的 `detail` 属于**最糟的那一次**——
 * 拿它去描述另外两个元素，说出来的数字对其中两个是假的。
 */
export function validateCanvas(
  input: CanvasInput,
  documentId: string,
  assets: Record<string, PanelInfo>,
  render: { byKey: Record<string, PanelRender>; latest: Record<string, string> },
  sources?: PanelSourceEvidence,
): CanvasResult {
  const spec = buildSpec(input.doc, assets, render, sources)
  const single = singleFigureOf(input.doc)
  if (single) {
    // 单图画布导出的是图本身：最大图高按它的导出尺寸判，不拿文档里留着的页面高
    const manifest = spec.panels.find((p) => p.id === single.id)?.manifest ?? null
    const { sizeMm, pad } = frameCanvasOf(input.doc, single, manifest)
    spec.page.figure = { id: single.id, w_mm: sizeMm[0] + pad.l + pad.r, h_mm: sizeMm[1] + pad.t + pad.b }
  }
  const result = resultOf(input, documentId, spec, render)
  // 单图编辑（画布上恰好一张图，隐藏的也计，且没有标记按页面显示）没有页面：舞台不画页面纸、导出是图本身（ADR 0028 / 0031 §original），
  // 文档里留着的页面尺寸（默认 150 × 100…）与这张图比没有意义——画布摆放类规则（越界 / 页边距 / 重叠）不判，
  // 否则一张没动过的大图一打开就被「超出页面范围」阻断。第二张图进来就是排版，规则原样回来。
  if (!single) return result
  const keep = (code: string) => appliesToOriginal(code)
  return {
    ...result,
    issues: result.issues.filter((i) => keep(i.ruleCode)),
    raw: result.raw.filter((r) => keep(r.id)),
  }
}

/** 原图范围的目标：那张图（画布对象 id）与它按原图导出时的图幅（mm） */
export interface OriginalTarget {
  objectId: string
  widthMm: number
  heightMm: number
  /** 本次所选格式：影响原图范围里面板嵌入的是位图还是重画的矢量 */
  formats: readonly string[]
  /** 后端 validate 发布的 route（`lib/exportRoute`）；缺省走前端退路 */
  route?: ExportRoute | null
  /** 单图画布留白（ADR 0161）：页面规则按「图幅 + 留白」判 */
  pad?: FramePad | null
}

/**
 * **按原图导出**那份产物的检查（同一个求值器，换成原图口径的输入，`buildOriginalSpec`）。
 *
 * 画布那一份（`validateCanvas`）量的是「这张图摆在这页上」：字号乘了画布缩放、PPI 按摆放
 * 宽度算。原图导出的文件里没有那次缩放，拿那一份去裁原图范围，缩小摆放的图会被假阻断、
 * 放大摆放的图会被假放行。结果仍要经 `summaryFor({ objectId })` / `rawIssuesForObject()`
 * 裁那一刀（页面级、画布摆放类不算），与从前同一把尺子。图不在这张画布上回 `null`。
 */
export function validateOriginal(
  input: CanvasInput,
  documentId: string,
  assets: Record<string, PanelInfo>,
  render: { byKey: Record<string, PanelRender>; latest: Record<string, string> },
  target: OriginalTarget,
  sources?: PanelSourceEvidence,
): CanvasResult | null {
  const panel = input.doc.objects.find((o) => o.id === target.objectId)
  if (panel?.type !== 'panel') return null
  return resultOf(
    input,
    documentId,
    buildOriginalSpec(panel, assets, render, { widthMm: target.widthMm, heightMm: target.heightMm }, target.formats, target.route, target.pad, sources),
    render,
  )
}

/** 一份 spec 的求值结果 → 可定位问题。画布范围与原图范围共用，接法只有这一份 */
function resultOf(
  input: CanvasInput,
  documentId: string,
  spec: PreflightSpec,
  render: { byKey: Record<string, PanelRender>; latest: Record<string, string> },
): CanvasResult {
  const { doc, canvasId, canvasName, profile } = input
  const raw = runSpec(spec, profile)
  const manifests = new Map(spec.panels.map((p) => [p.id, p.manifest]))
  const manifestOf = (objectId: string) => manifests.get(objectId) ?? null
  // 修复按钮的目标校验只认**这张面板自己那份渲染**（与文档此刻的 override 对得上）：显示回退借来的别的变体的
  // manifest 说的是另一张图，据它判「写入后跟随谁」没有意义（ADR 0017）
  const ownManifestOf = (objectId: string) => {
    const panel = doc.objects.find((o) => o.id === objectId)
    const exact = panel?.type === 'panel' ? exactPanelRender(render, panel) : null
    const m = manifestOf(objectId)
    return exact && m && exact.manifest === m ? m : null
  }
  const issues: ValidationIssue[] = []
  for (const item of raw) {
    for (const occ of item.occurrences) {
      issues.push(
        buildIssue(
          item,
          occ,
          { documentId, canvasId, objectId: occ.objectId, gid: occ.gid },
          subjectOf(doc, occ, manifestOf),
          profile,
          doc,
          occ.objectId ? ownManifestOf(occ.objectId) : null,
        ),
      )
    }
  }
  return { canvasId, canvasName, issues: dedupe(issues), raw }
}

function buildIssue(
  item: PreflightIssue,
  occ: PreflightOccurrence,
  objectRef: ObjectRef,
  subject: IssueSubject,
  profile: PublicationProfile,
  doc: FigureDocument,
  manifest: Manifest | null = null,
): ValidationIssue {
  const entry = ruleEntry(item.id)
  const base: ValidationIssue = {
    issueId: fingerprintOf(item.id, objectRef, occ.prop),
    ruleCode: item.id,
    severity: item.severity,
    context: entry.context,
    objectRef,
    subject,
    propertyPath: occ.prop,
    message: occ.message,
    technicalDetails: occ.detail,
    fixKind: 'none',
  }
  if (item.id === LEGEND_FOLLOW_RULE) {
    // 「让图例跟随曲线」只在写入后图例项跟随的曲线就是这次核实的那一条时才有（ADR 0219 §四）：
    // 0034 的编辑绑定可能是猜的，不能代替目标校验。通过了才把脚本原样的绑定带进详情，计划据此写
    const target = legendFollowTarget(manifest, occ.gid ?? '', occ.detail.source_gid)
    if (target) base.technicalDetails = { ...occ.detail, binding_default: target.bindingDefault }
  }
  // 目录说这条**可能**能修时才去算计划；算不出来就老实回 none——
  // 一颗按了没反应的「修复」按钮比没有按钮更坏
  // `user_choice` 的计划要等用户挑完才算得出来（`planFix` 拿不到 choice 会
  // 回 null），所以那一档只看目录有没有给出选项
  // 面板内部那一路（`fixRoute === 'engine'`）的计划在后端，这里算不出也不该算：
  // 能不能真的修好由后端对真实渲染裁决，修不好会如实说原因、图一个字不改
  if (entry.fix === 'safe_auto') {
    const route = fixRoute(base, doc)
    const ok = route === 'engine' || (route === 'canvas' && planFix(base, profile, doc) != null)
    base.fixKind = ok ? 'safe_auto' : 'none'
  }
  else if (entry.fix === 'user_choice') {
    base.fixKind = fixOptions(base, profile).length ? 'user_choice' : 'none'
  }
  return base
}

/** 同一指纹只留第一条（同规则同对象同字段 = 同一件事）。 */
function dedupe(issues: ValidationIssue[]): ValidationIssue[] {
  const seen = new Set<string>()
  const out: ValidationIssue[] = []
  for (const i of issues) {
    if (seen.has(i.issueId)) continue
    seen.add(i.issueId)
    out.push(i)
  }
  return out
}

/** 整个项目跑一遍（每张画布一片）。 */
export function validateProject(input: ValidateInput): CanvasResult[] {
  return input.canvases.map((c) =>
    validateCanvas(c, input.documentId, input.assets, input.render, input.sources),
  )
}

/* ---------------------------- 导出上下文规则 ------------------------------- */

export interface ExportContext {
  formats: string[]
  dpi: number
}

/**
 * 「现在就按这些格式与这个 PPI 出一张图」带来的问题。
 *
 * **与 `codex-plugin/mcp/tavotto_mcp/bridge.py` 的 `export_raster_issues()`
 * 严格同源**：同一个 rule code（`raster-dpi`）、同一个 message key
 * （`errors:preflight.exportRasterDpi`）、同一份 severity 表。另起一个 code
 * 的话，期刊覆盖里把 `raster-dpi` 调成 warn 对导出这条路就不生效了——同一份
 * 规范在两条入口上说不同的话。
 *
 * 主语是**这次导出请求**，不是某个对象：`objectId` / `gid` 都是 null，
 * 于是它与面板那条 `raster-dpi`（主语是某张位图素材）指纹不同、不会互相
 * 顶掉，也不会重复报同一件事。
 */
export function exportContextRaw(
  ctx: ExportContext,
  profile: PublicationProfile,
): PreflightIssue[] {
  const raster = new Set(
    (profile.preferred_formats.raster ?? []).map((f) => String(f).toLowerCase()),
  )
  const hit = ctx.formats.filter((f) => raster.has(String(f).toLowerCase()))
  const min = Number(profile.min_raster_dpi)
  const got = Number(ctx.dpi)
  if (!hit.length || !Number.isFinite(min) || !min || !Number.isFinite(got) || got >= min) return []
  const message = msg(
    'preflight.exportRasterDpi',
    { formats: hit.join('/'), dpi: String(got), min: String(min) },
    'errors',
  )
  const detail = { dpi: got, min_dpi: min, formats: hit }
  return [
    {
      id: 'raster-dpi',
      severity: severityOf(profile, 'raster-dpi'),
      message,
      objectIds: [],
      gids: [],
      detail,
      occurrences: [{ objectId: null, gid: null, prop: 'export.dpi', message, detail }],
    },
  ]
}

/** 同一条规则的可定位投影（问题面板与导出摘要用）。 */
export function exportContextIssues(
  ctx: ExportContext,
  profile: PublicationProfile,
  ref: { documentId: string; canvasId: string },
): ValidationIssue[] {
  return exportContextRaw(ctx, profile).flatMap((item) =>
    item.occurrences.map((occ) => {
      const objectRef: ObjectRef = { ...ref, objectId: null, gid: null }
      return {
        issueId: fingerprintOf(item.id, objectRef, occ.prop),
        ruleCode: item.id,
        severity: item.severity,
        context: 'export' as const,
        objectRef,
        subject: { kind: 'page' as const },
        propertyPath: occ.prop,
        message: occ.message,
        technicalDetails: occ.detail,
        fixKind: 'none' as const,
      }
    }),
  )
}

/* -------------------------------- 汇总 ------------------------------------ */

export type ValidationScope = 'project' | 'activeCanvas'

export interface ValidationSummary {
  counts: Record<Severity, number>
  total: number
  /** error 非空 = 默认阻止导出（用户可显式确认后强制导出） */
  blocking: boolean
  issues: ValidationIssue[]
  /**
   * 算完过至少一次。**`total === 0` 单独看不足以说"通过"**——还没查过与查过
   * 没问题是两个答案，压成一个的话导出对话框会在检查跑起来之前先说一句
   * 「检查通过」，那是这套服务能犯的最坏的错。
   */
  ready: boolean
  /** 上一次检查没查成（清单可能是更早那一次留下的） */
  failed: boolean
}

const EMPTY_COUNTS = (): Record<Severity, number> => ({
  error: 0,
  warn: 0,
  not_verifiable: 0,
  suggestion: 0,
})

/**
 * `state` 必须由调用方明说。**不给默认值**：默认成 `ready: true` 的话，
 * "还没查"会静默变成"查过了、没问题"。
 */
export function summarizeIssues(
  issues: ValidationIssue[],
  state: { ready: boolean; failed: boolean },
): ValidationSummary {
  const counts = EMPTY_COUNTS()
  for (const i of issues) counts[i.severity] += 1
  return {
    counts,
    total: issues.length,
    blocking: counts.error > 0,
    issues,
    ready: state.ready,
    failed: state.failed,
  }
}

/**
 * 文档问题 + 导出上下文问题。**按指纹去重**：两边都报同一件事时文档那条
 * 说了算（它在没打开导出对话框时也看得见）。
 */
export function mergeExportIssues(
  documentIssues: ValidationIssue[],
  exportIssues: ValidationIssue[],
): ValidationIssue[] {
  const seen = new Set<string>()
  return [...documentIssues, ...exportIssues].filter((i) => {
    if (seen.has(i.issueId)) return false
    seen.add(i.issueId)
    return true
  })
}

/**
 * 摘要的**唯一组装实现**。store 的 `getValidationSummary()` 与 React 组件
 * （订阅了 issues 之后现算）都走它——两份实现迟早分叉，而分叉的表现是
 * 「面板说 3 条、导出对话框说 2 条」。
 */
export function summaryFor(
  issues: ValidationIssue[],
  opts: {
    /** 只看这张画布；不给就是整个项目 */
    canvasId?: string
    /**
     * 只看这一个画布对象（按原图导出时 = 那张图，审计 T33）。页面级问题
     * （`objectId` 为 null）不算——这次导出的不是那张页面；画布摆放类规则
     * （`appliesToOriginal()` 为假）也不算——它们判的是那张页面上的摆法。要配合 `canvasId`
     */
    objectId?: string
    extra?: ValidationIssue[]
    ready: boolean
    failed: boolean
  },
): ValidationSummary {
  const base = issues.filter(
    (i) =>
      (!opts.canvasId || i.objectRef.canvasId === opts.canvasId) &&
      (!opts.objectId ||
        (i.objectRef.objectId === opts.objectId && appliesToOriginal(i.ruleCode))),
  )
  return summarizeIssues(mergeExportIssues(base, opts.extra ?? []), {
    ready: opts.ready,
    failed: opts.failed,
  })
}

/**
 * 聚合投影按对象裁一刀（按原图导出时写进样式检查报告的那份）。命中了这个对象
 * 的条目留下并**投影到它身上**：`objectIds` 只剩它、`gids` / `occurrences` 只剩
 * 它的；页面级条目（没有对象）与画布摆放类规则（`appliesToOriginal()`）不算。
 *
 * **`message` / `detail` 跟着一起重算。** 它们原本是**全画布**最糟那一次的，而
 * `buildProofPayload()` 序列化的正是这两个字段（不是 occurrences）——同一条规则
 * 命中多个面板、别的面板更糟时，按原图导出的样式检查报告会把别人的测量值记到
 * 选中的那张图头上（目标自己 7 pt，报告里写成 4 pt）。裁完重挑一次，报告里的数
 * 就是这张图的数。
 *
 * 重挑的尺子与 `Sink` 完全一样（同一条规则只有一个权威）：带排名的取最糟那次，
 * 不带排名的第一次说了算，并列时先出现的赢。
 */
export function rawIssuesForObject(raw: PreflightIssue[], objectId: string): PreflightIssue[] {
  return raw
    // 与 `summaryFor({ objectId })` 裁同一刀：画布摆放类规则不算
    .filter((i) => i.objectIds.includes(objectId) && appliesToOriginal(i.id))
    .map((i) => {
      const occurrences = i.occurrences.filter((o) => o.objectId === objectId)
      const gids = [...new Set(occurrences.map((o) => o.gid).filter((g): g is string => !!g))]
      let best = occurrences[0]
      for (const occ of occurrences) {
        if (occ.worse != null && (best?.worse == null || occ.worse > best.worse)) best = occ
      }
      return {
        ...i,
        objectIds: [objectId],
        gids,
        occurrences,
        // 一条命中都没留下时（`objectIds` 里有它就不该发生）保守地留着聚合项
        // 那份，绝不编一个空的出来
        message: best?.message ?? i.message,
        detail: best?.detail ?? i.detail,
      }
    })
}

/* ------------------------------- 筛选 ------------------------------------- */

export interface IssueFilter {
  severities?: Severity[]
  canvasId?: string
  ruleCode?: string
}

export function filterIssues(issues: ValidationIssue[], filter?: IssueFilter): ValidationIssue[] {
  if (!filter) return issues
  return issues.filter(
    (i) =>
      (!filter.severities?.length || filter.severities.includes(i.severity)) &&
      (!filter.canvasId || i.objectRef.canvasId === filter.canvasId) &&
      (!filter.ruleCode || i.ruleCode === filter.ruleCode),
  )
}

/** 显示用成文（组件里配合 useTranslation 订阅语言变化）。 */
export const issueMessageText = (issue: ValidationIssue): string => formatMessage(issue.message)

/** 画布数据 → 检查输入的一片（激活画布由调用方用 `doc` 覆盖）。 */
export function canvasInput(
  canvas: CanvasData,
  doc: FigureDocument,
  profile: PublicationProfile,
): CanvasInput {
  return { canvasId: canvas.id, canvasName: canvas.name, doc, profile }
}
