import { sourceOverridesOf } from '@/lib/overrideCounts'
import { chartSourceFields } from './chartSource'
import { userRerunCount } from './figureExecutionEvents'
import { currentProjectId } from './session'
import { figureOriginFields, figureOriginFor, figureSnapshotFor } from './figureSnapshot'
import { artifactRequestFields, artifactValidationIssue, isAdoptedPanel, originalArtifactOverrides } from './artifactValidation'
/**
 * 统一导出请求的构造 —— **全产品只有这一份**（ADR 0031）。
 *
 * 改造前，「这次导出要什么」在四个地方各说一遍：对话框拼一份载荷、后端从
 * `spec` 里逐个取自己的默认值、`codex-plugin` 的 bridge 又一份、打包端点再
 * 一份。四份的默认值并不一样，于是同一张图在两条入口下能出来两个不同的文件。
 *
 * 这个模块只做**构造与判定**，不发请求、不改文档、不碰 store 以外的东西：
 *
 * ```text
 * defaultScope(mode)          这次默认按原图还是按画布（工作流说了算，用户可切）
 * originalAvailability(id)    原图能不能导 —— 不能导时**说出原因**，不静默改画布
 * buildExportRequest(input)   UI 状态 → 线上的那个结构（唯一一处）
 * snapshotRevision(request)   这一份快照的指纹（导出完回来一比，说"期间又被编辑"）
 * ```
 *
 * ### `scope=original` 里没有布局
 *
 * `original` 段里**根本没有** x/y/w/h、页面尺寸、裁切字段——不是"记得别填"，
 * 是这个类型里没有那几个键。例外只有两类，都是导出页面本身的定义、不是画布变换的漏网：用户在单图画布上显式加的
 * 留白 `pad_mm`（ADR 0161）；这张图在画布上的**呈现**——裁剪 / 旋转 / 翻转 / 透明度（所见即所得，ADR 0028 §6）。
 * 缩放仍不进：图幅是图自己的。想让画布缩放漏进原图导出，得先改这个结构，
 * 而改它会当场撞上 `exportRequest.test.ts` 与 `tests/test_export_original.py`。
 * 被忽略的变换逐项进 `ignored`：**忽略而不说等于骗人**（ADR 0028）。
 */
import { t as translate } from '@/i18n'
import type { ExportClipPath, ExportObject, ExportOriginalSource, ExportRequest } from './api'
import { checkFilename, stripOutputExtension, type FilenameReason } from './exportName'
import { epsFromOffers, epsFromRoute, scriptFromRoute, type ExportOffers, type ExportRoute } from './exportRoute'
import { getOriginalOutputSpec, type OriginalOutputSpec } from './originalSpec'
import { isZeroPad, roundedFramePad } from './framePad'
import { originalSourceFacts, useAssetStore } from '@/store/assetStore'
import { useRuntimeAssetStore } from '@/store/runtimeAssetStore'
import { newerObjectCount, toExportObjects } from './exportPayload'
import type { CanvasObject, FigureDocument, FramePad, PanelObject } from '@/types/document'
import { mmToPt } from './units'
import { pyRound } from './interference'
import { originalExportCrop, panelRotation, rotationSwaps } from '@/types/document'
import type { WorkspaceMode } from '@/store/workspace'

export type ExportScope = 'original' | 'canvas'
export type ExportFormat = 'pdf' | 'png' | 'eps' | 'tiff' | 'svg'
export type OverwritePolicy = 'ask' | 'replace' | 'rename'
export type ExportBackground = 'white' | 'transparent'

/**
 * 画布这条入口认的格式，**顺序与 `engine/exportreq.FORMATS` 同源**：结果里的
 * `outputs[]` 按它排，界面上的清单也按它排。新格式追加在后面（ADR 0046）。
 */
export const FORMATS: readonly ExportFormat[] = ['pdf', 'png', 'eps', 'tiff', 'svg']

/** 位图格式的判据。「PPI 有没有意义」全产品只问这一句（与 `RASTER_FORMATS` 同源） */
export const RASTER_FORMATS: readonly ExportFormat[] = ['png', 'tiff']
export const VECTOR_FORMATS: readonly ExportFormat[] = ['pdf', 'eps', 'svg']

/** 与 `engine/exportreq.py` 的 `PPI_MIN/PPI_MAX/PPI_DEFAULT` 同源 */
export const PPI_MIN = 36
export const PPI_MAX = 1200
export const PPI_DEFAULT = 600

export function hasRaster(formats: readonly string[]): boolean {
  return formats.some((f) => RASTER_FORMATS.includes(f as ExportFormat))
}

/**
 * 这次默认按哪个范围。
 *
 * 快速编辑在编一张图 → 默认按原图；画布排版在编版面 → 默认按画布。
 * **默认不是强制**：两个按钮都在，用户随时切（§五）。
 */
export function defaultScope(mode: WorkspaceMode): ExportScope {
  return mode === 'fast_edit' ? 'original' : 'canvas'
}

/**
 * 原图导出为什么不可用。**闭集**——界面按它说一句人话，不接受自由文本。
 *
 * `none` 是可用。其余每一条都对应一个用户能理解、而且**能动手解决**的情形。
 */
export type OriginalBlockReason =
  | 'none'
  /**
   * 这次没有"当前这张图"（没在快速编辑里、画布上也没选中面板），但项目里
   * **有**图可挑——对话框里的列表让用户点一张（用户反馈 06）
   */
  | 'no_figure'
  /** 项目里根本没有可按原图导的图：列表是空的，点无可点 */
  | 'no_figures'
  /** 文档与素材清单都不认识它：不发明一张不存在的图 */
  | 'unknown_figure'
  /** 源文件此刻不可用（掉线 / 被删）。规格还在（上一次已知的那份），但导不出来 */
  | 'source_stale'

export interface OriginalAvailability {
  ok: boolean
  reason: OriginalBlockReason
  spec: OriginalOutputSpec | null
}

/**
 * 「按原图导出」现在能不能用。
 *
 * **不可用时不隐藏这个选项，也不静默改成画布**（§五 必须调整的最后一条）：
 * 一个消失的按钮无法解释自己，而一次悄悄换掉的范围会让用户拿到一张
 * 他没要的图。
 */
export function originalAvailability(
  figureId: string | null,
  opts: { anyFigures?: boolean; panel?: PanelObject | null } = {},
): OriginalAvailability {
  // 「没选」与「没得选」是两句不同的话：前者让用户去点一张，后者点无可点
  if (!figureId) {
    return { ok: false, reason: opts.anyFigures === false ? 'no_figures' : 'no_figure', spec: null }
  }
  const spec = getOriginalOutputSpec(figureId, opts.panel)
  if (!spec) return { ok: false, reason: 'unknown_figure', spec: null }
  /*
   * 未带 guard 的源文件够不够得着，仍看素材清单而不是 `spec.stale`。
   *
   * 后端解析面板源的第一步就是 `safe_resolve()`，文件不在就 404 —— 它排在
   * "去注册表找脚本重渲染"之前，所以"引擎能重新画一张"这个指望在这条路上
   * 兑现不了（`app._resolve_panel_source`）。
   *
   * `spec.stale` 答的是另一个问题（"这份规格是不是上一次已知的"）：一张刚
   * 渲染过、manifest 还在手上的图，`stale` 是 **false**，而它的磁盘文件可能
   * 早就没了。拿它当"能不能导"的判据，那张图会得到一个按下去必然失败的按钮。
   * **能不能做与做了会怎样，判据必须是同一个**（PR #214 评审）。
   *
   * runtime 素材（ADR 0013）从来不在 `/api/panels` 里，它走 worker 那条路，
   * 不需要磁盘原件——所以单独放行。
   * 合法 guard 的 PNG 可能只是被同 stem PDF 从清单里遮住；让它进入既有
   * 导出预检，发布前仍须校验策略和磁盘字节，不把旧 guard 当成当前文件在场。
   */
  if (!canValidateOriginalSource(figureId, opts.panel)) return { ok: false, reason: 'source_stale', spec }
  return { ok: true, reason: 'none', spec }
}

/** runtime 图的注册状态：`true` / `false` 是后端的回答（逐面板问来的先于清单），`null` = 未知（清单里有它也算已知为真） */
export function runtimeRegistration(figureId: string): boolean | null {
  const rt = useRuntimeAssetStore.getState()
  // 逐面板问来的结果（打开对话框时刚问过的）优先于缓存的素材清单：清单可能还留着旧条目，而注册表已经变了
  const asked = rt.byId[figureId]?.registered
  if (asked === true || asked === false) return asked
  if ((rt.assets ?? []).some((a) => a.id === figureId)) return true
  return null
}

/** Guarded hidden PNGs still require the exact-source export preflight before publication. */
function canValidateOriginalSource(figureId: string, panel?: PanelObject | null): boolean {
  // 引用只是允许进入后端预检；附件的存在、字节与场景资格仍由后端证明。
  if (panel?.fileId === figureId && figureOriginFor(panel) !== undefined) return true
  if (panel?.fileId === figureId && panel.chart && panel.chartSource !== undefined) return true
  if (figureId.startsWith('runtime:')) {
    // 素材清单（`/api/runtime/assets`）会把「磁盘上已有同名原件」的 runtime 图让给 FileAsset，清单也可能还没取到；
    // 但后端解析 runtime id 只看注册表（`runtimeasset.resolve`）。面板渲染时 `ensure()` 问来的 `registered` 就是同一判据，
    // 认它，否则脚本跑出来的图被静默按画布导（EPS 灰、SVG 走画布合成）。
    // **未知（还没问 / 失效后）不判假**：只有后端明确回「不认」才是不可用；未知期间由对话框 `ensure()` 去问并显示「正在确认」。
    return runtimeRegistration(figureId) !== false
  }
  // /panels prefers a same-stem PDF; absence is not proof that this PNG is missing.
  // This permits validation, not a source-existence or fresh-metadata claim.
  if (panel?.fileId === figureId && isAdoptedPanel(panel) && !artifactValidationIssue(panel)) return true
  const assets = useAssetStore.getState()
  return assets.byId[figureId] != null || originalSourceFacts(figureId) != null
}

/**
 * EPS 为什么不可用。**闭集**，界面按它说一句人话（ADR 0046）。
 *
 * 后端 route.offers.eps 是可用性的权威。计算图表的完整声明式场景可转换为 EPS，
 * 不需要用户脚本；paint/透明度与来源引用资格仍由实际 producer 逐项核验。
 * 缺 route 时保持旧脚本/runtime 退路，不从前端 chart 状态猜 EPS 表达能力：
 *
 * * `canvas_scope`：画布合成走 RenderCore（PDF / PNG / TIFF），给不出 EPS；
 * * `no_script`：这张图在注册表里没有脚本（runtime 素材天生有），引擎没法重画；
 * * `no_figure`：没有选中任何一张图，谈不上有没有脚本；
 * * `unavailable`：后端说给不出但原因码不是上面两种（不替它编一个「没有脚本」）；
 * * `figure_not_ready`：单图档（没有范围选择）里这张图此刻按原图导不出（还没运行过 / 源文件不在），
 *   于是静默按画布导，而画布没有 EPS——此时再说「选每张图单独导出」是指向一个不存在的选项，改说「先运行这张图」。
 *
 * 旧脚本退路只判「有没有脚本」。磁盘原件另需后端核验图幅与像素，SVG 素材另核字节绑定（#1185）。
 * 前端拿不到这个事实，**不预先禁用**——后端逐项失败并给真实原因（`eps_source_unverified` /
 * `eps_needs_live_figure`），界面显示逐项失败。
 *
 * 与后端 `_serialize_figure()` 的前提逐条对应：runtime id 放行，磁盘面板看
 * 素材清单里的 `script`（那正是「注册表声明了映射没有」）。**不可用时不隐藏
 * 选项、不静默丢掉它**：禁用并说原因，发出去的请求里也不带它。
 */
export type ScriptBlockReason = 'none' | 'canvas_scope' | 'no_script' | 'native'

/**
 * 修改后的 .py 这次给不给得出（ADR 0171）：只有单张图、且它有脚本。事实读后端的 `offers.script`；
 * 缺 route 时才看素材清单里有没有 `script`（与 `epsAvailability` 同一条退路）。
 * 脚本在 savefig 之外怎么画图这类事实前端不知道，后端逐项失败并说原因。
 */
export function scriptAvailability(
  scope: ExportScope,
  figureId: string | null,
  route?: ExportRoute | null,
): { ok: boolean; reason: ScriptBlockReason; suffix?: string } {
  if (scope !== 'original') return { ok: false, reason: 'canvas_scope' }
  if (!figureId) return { ok: false, reason: 'no_script' }
  const fromRoute = scriptFromRoute(route, scope, figureId)
  if (fromRoute) return fromRoute
  if (figureId.startsWith('runtime:') || useAssetStore.getState().byId[figureId]?.script) {
    return { ok: true, reason: 'none' }
  }
  return { ok: false, reason: 'no_script' }
}

export type EpsBlockReason = 'none' | 'canvas_scope' | 'no_script' | 'figure_not_ready' | 'no_figure' | 'unavailable'

export function epsAvailability(
  scope: ExportScope,
  figureId: string | null,
  /** 后端 validate 发布的 route；有就只读它（`offers.eps`），没有退回下面的旧判据 */
  route?: ExportRoute | null,
  /** 单图档（没有范围选择）：画布范围只可能是「原图口径不可用」的静默退路 */
  single = false,
  /** 仅同scope/完整来源事实下可复用的后端offer；由exportRouteStore按独立事实key提供。 */
  offers?: ExportOffers | null,
  /** 这一格对应的画布面板；历史来源自带执行身份，不借当前同名文件的脚本。 */
  panel?: PanelObject | null,
): { ok: boolean; reason: EpsBlockReason } {
  if (panel && panel.fileId === figureId && figureOriginFor(panel) !== undefined) {
    // The backend produces EPS from the origin's live execution; neither the
    // current same-name script nor the origin-unaware route may deny it.
    if (scope === 'original') return { ok: true, reason: 'none' }
    if (single) return { ok: false, reason: 'figure_not_ready' }
  }
  if (scope !== 'original') {
    if (!single) return { ok: false, reason: 'canvas_scope' }
    // 单图档静默退到画布：先说「这张图没有脚本」（静态文件 / 原文件已删），只有 runtime 图才说「先运行它」
    if (!figureId) return { ok: false, reason: 'no_figure' }
    if (!figureId.startsWith('runtime:') && !useAssetStore.getState().byId[figureId]?.script) {
      return { ok: false, reason: 'no_script' }
    }
    return { ok: false, reason: 'figure_not_ready' }
  }
  if (!figureId) return { ok: false, reason: 'no_figure' }
  const fromRoute = epsFromRoute(route, scope, figureId) ?? epsFromOffers(offers, scope, figureId)
  if (fromRoute) return fromRoute
  if (figureId.startsWith('runtime:')) return { ok: true, reason: 'none' }
  const asset = useAssetStore.getState().byId[figureId]
  if (!asset?.script) return { ok: false, reason: 'no_script' }
  return { ok: true, reason: 'none' }
}

export interface ExportRequestInput {
  scope: ExportScope
  formats: readonly string[]
  /** 用户输入的原文（可能带扩展名、可能带首尾空白） */
  filename: string
  ppi: number
  background?: ExportBackground
  overwrite?: OverwritePolicy
  includeReport?: boolean
  /** 同时导出修改后的 .py（ADR 0171）。只对单张图有意义；调用方已按 `scriptAvailability` 收窄 */
  includeScript?: boolean
  scriptSuffix?: string
  /**
   * 「EPS 按不透明导出」（导出前提醒的第二个选择，`lib/epsOpacity`）：只在这次真会发 EPS、且单图带标注时才进请求
   * （`eps_opaque: true`），否则请求与从前逐字节相同。
   */
  epsOpaque?: boolean
  /**
   * 「文字转为轮廓」（ADR 0144 修订 2026-12-21）：这次的 SVG 把文字画成字形轮廓。只在格式里有 SVG 时进请求
   * （`svg_outline_text: true`），否则请求与从前逐字节相同。
   */
  svgOutlineText?: boolean
  acknowledged?: readonly string[]
  documentId: string | null
  doc: FigureDocument
  /** `scope=original` 时是哪一张图 */
  figureId?: string | null
  /**
   * 合成一个多页 PDF（#1370）：按页序的每一页来源。给了它请求就是 `merge_pdf: {pages}`、没有 `original`；
   * `figureId` / `panel` / `spec` 仍是第一页的（检查与预览按它读）。格式必须恰为 `pdf`。
   */
  mergePages?: readonly {
    figureId: string
    panel: PanelObject | null
    spec: OriginalOutputSpec | null
    figureClip?: readonly ExportClipPath[]
  }[]
  panel?: PanelObject | null
  spec?: OriginalOutputSpec | null
  /** 单图带标注（QA-WIN-20）：已换算到原图图幅的标注对象（`lib/singleExportDoc.annotationsOf`）；进 `original.objects` */
  annotations?: readonly CanvasObject[]
  /** `annotations` 里前几个在图的下面（保留图层次序） */
  annotationsBelow?: number
  /** 裁这张图的剪切蒙版轮廓（ADR 0191，`lib/singleExportDoc.figureClipOf`）；进 `original.clip`，空 = 不发 */
  figureClip?: readonly ExportClipPath[]
  /** 单图画布留白（ADR 0161，导出 mm）；非零时进 `original.pad_mm`，全 0 / 缺省时载荷与从前逐字节相同 */
  framePad?: FramePad | null
  /** 后端 validate 发布的 route（`lib/exportRoute`）；缺省走前端退路 */
  route?: ExportRoute | null
  /** 已确认的同来源offer；不作为格式计划、不进入wire。 */
  offers?: ExportOffers | null
  /**
   * 此刻生效的导出目录（`project.export_dir`）。**不进载荷**（后端自己读项目设置），只参与 `exportTargetKey`：
   * 撞名确认问的是「这个目录里的这几个文件」，目录换了确认就不再成立（QA-WIN-18）。
   */
  exportDir?: string | null
  /** 样式检查报告的前半份（检查结果）；服务端补上版本、时间与产物事实 */
  report?: Record<string, unknown>
  /**
   * 严格核验产物（ADR 0068，D08 `strict`）：按 `profileId` 那套出版规范取阈值，必需项
   * 失败或无法核验的那一项**不发布**。不勾 = 请求里不带 `inspection`（老形状，服务端按
   * standard）。
   */
  strictInspection?: boolean
  /** 严格核验按哪套规范；对话框里选中的那一套 */
  profileId?: string | null
}

export interface BuiltRequest {
  request: ExportRequest
  /** 这次会写出哪几个文件名（不含样式检查报告），供界面预览 */
  names: string[]
  revision: string
  /** 这次导出范围里本构建画不出来的对象个数（`newerObjectCount`）；非 0 时界面不许开始 */
  newerObjects: number
}

/** 文件名不合法的原因；合法回 `null`。输入时就地调它（§六） */
export function filenameProblem(raw: string, formats: readonly string[]): FilenameReason | null {
  return checkFilename(stripOutputExtension(raw, formats))
}

/**
 * 一份排版文档的 `canvas` 段（`scope: 'canvas'` 导出请求 / 修改方案的整版预览共用这一处投影）：
 * 页面尺寸 + 按 z 序（底 → 顶）的对象，隐藏对象不发，与画布预览同一条投影。
 */
export function canvasSegmentOf(
  doc: Pick<FigureDocument, 'page' | 'objects'>,
  includePanelTitles = false,
): NonNullable<ExportRequest['canvas']> {
  return {
    page_w_mm: doc.page.w,
    page_h_mm: doc.page.h,
    objects: toExportObjects(doc.objects, doc.objects, includePanelTitles).map((object): ExportObject =>
      // chart_render_profile 已由 toExportObjects 投影（单一出处）；
      // 这里只把 overrides 从文档对象上摘下来
      object.type === 'panel' && object.chart
        ? { ...object, overrides: structuredClone(object.overrides) }
        : object,
    ),
  }
}

/**
 * UI 状态 → 线上的 `ExportRequest`。**唯一一处**。
 *
 * 多格式共享**同一次调用**的输出，所以 PDF 与 PNG 必然出自同一份对象快照
 * ——不是"我们记得要一致"，是它们物理上来自同一个数组。
 */
export function buildExportRequest(input: ExportRequestInput): BuiltRequest {
  // EPS 在这次范围 / 这张图上给不出时**不发**它：后端会逐项报 `eps_*` 失败，
  // 但界面上那个选项已经禁用并说了原因，再发一次等于让用户为同一件事看两遍
  const epsOk = (input.offers
    ? epsAvailability(input.scope, input.figureId ?? null, input.route, false, input.offers, input.panel ?? null)
    : epsAvailability(input.scope, input.figureId ?? null, input.route, false, undefined, input.panel ?? null)).ok
  const formats = FORMATS.filter((f) => input.formats.includes(f) && (f !== 'eps' || epsOk))
  const filename = stripOutputExtension(input.filename, formats)
  const raster = hasRaster(formats)
  const request: ExportRequest = {
    scope: input.scope,
    formats,
    filename,
    // **只在有位图格式时是数字**。压成一个默认值的话，界面就会去显示一个
    // 不影响任何东西的设置，而用户会以为改它有用（T-49 同一个形状）
    ppi: raster ? clampPpi(input.ppi) : null,
    background: input.background ?? 'white',
    overwrite: input.overwrite ?? 'ask',
    validation: {
      policy: input.acknowledged?.length ? 'acknowledged' : 'block_on_error',
      acknowledged: [...(input.acknowledged ?? [])],
    },
    include_style_check_report: input.includeReport === true,
    document_id: input.documentId,
    ...(input.includeScript && input.scope === 'original' && !input.mergePages
      ? { include_edited_script: true }
      : {}),
  }
  if (input.scope === 'canvas') {
    // 画布 PDF 的书签、面板图层、标注图层、文字附件一律开启（12-05 维护者：全部默认启用，不加开关）；
    // 没有对应对象时后端照常给出空结果，不需要在这里再判一遍
    const canvasPdf = formats.includes('pdf')
    if (canvasPdf) {
      request.pdf_panel_bookmarks = true
      request.pdf_panel_layers = true
      request.pdf_annotation_layer = true
      request.pdf_text_attachment = true
    }
    request.canvas = canvasSegmentOf(input.doc, canvasPdf)
  } else {
    const sourceOf = (
      figureId: string,
      panel: PanelObject | null,
      spec: OriginalOutputSpec | null,
      figureClip?: readonly ExportClipPath[],
      framePad: FramePad | null = null,
    ): ExportOriginalSource => {
      const chart = panel?.fileId === figureId && panel.chart ? panel.chart : null
      const patches = panel && (chart || figureOriginFor(panel) !== undefined) ? structuredClone(panel.overrides) : panel ? originalArtifactOverrides(panel) : []
      // 图自带的样式随可编辑 SVG 带走，再导入时不算用户改的
      const styles = chart && panel ? sourceOverridesOf(panel) : undefined
      return {
        figure_id: figureId,
        ...(chart ? { chart: structuredClone(chart), chart_render_profile: panel?.chartFrame?.renderProfile ?? 'native-manifest/1' } : {}),
        ...(styles?.length ? { source_overrides: structuredClone(styles) } : {}),
        ...(panel?.fileId === figureId ? chartSourceFields(panel.chartSource) : {}),
        ...(panel?.fileId === figureId ? figureOriginFields(panel) : {}),
        ...(panel && panel.fileId === figureId &&
            JSON.stringify(patches) === JSON.stringify(panel.overrides) && figureSnapshotFor(panel)
          ? { figure_snapshot: figureSnapshotFor(panel) } : {}),
        ...(panel && figureOriginFor(panel) === undefined ? artifactRequestFields(panel) : {}),
        overrides: patches.length ? patches : undefined,
        w_mm: spec?.widthMm ?? null,
        h_mm: spec?.heightMm ?? null,
        px_w: spec?.pixelWidth ?? null,
        px_h: spec?.pixelHeight ?? null,
        source_kind: spec?.sourceKind ?? 'unknown',
        ignored: spec?.ignored ? [...spec.ignored] : [],
        // 画布上的裁剪 / 旋转 / 翻转 / 透明度原样交给 RenderCore（所见即所得，ADR 0028 §6）；多页 PDF 的每一页同样带
        // （每页各自走单页原图导出）。都没有时不带这些键（请求与从前逐字节相同）
        ...lookFields(panel?.fileId === figureId ? panel : null, spec),
        // 单图留白（ADR 0161）：页面 = 图在页面上的框 + 留白；全 0 时不带这个键
        ...padField(framePad),
        ...(figureClip?.length ? { clip: structuredClone([...figureClip]) } : {}),
      }
    }
    if (input.mergePages?.length) {
      request.merge_pdf = { pages: input.mergePages.map((p) => sourceOf(p.figureId, p.panel, p.spec, p.figureClip)) }
    } else {
      request.original = sourceOf(input.figureId ?? '', input.panel ?? null, input.spec ?? null, input.figureClip, input.framePad ?? null)
      const objects = input.annotations?.length ? toExportObjects([...input.annotations]) : []
      if (objects.length) {
        request.original.objects = objects
        const below = Math.min(Math.max(input.annotationsBelow ?? 0, 0), objects.length)
        if (below > 0) request.original.objects_below = below
      }
    }
  }
  // 「EPS 按不透明导出」：这次真会发 EPS 且单图带标注才带；不带时请求与从前逐字节相同
  if (input.epsOpaque && formats.includes('eps') && (request.original?.objects?.length || (request.original?.opacity ?? 1) < 1)) {
    request.eps_opaque = true
  }
  // 「文字转为轮廓」：这次真会发 SVG 才带；不带时请求与从前逐字节相同
  if (input.svgOutlineText && formats.includes('svg')) {
    request.svg_outline_text = true
  }
  if (input.report) request.style_check_report = input.report
  // 只在勾了严格时才带 `inspection`：不勾时载荷与从前逐字节相同（老服务端不认这个键也无妨）
  if (input.strictInspection) {
    request.inspection = { mode: 'strict', profile_id: input.profileId ?? null }
  }
  const revision = snapshotRevision(request, rerunMarks(input, request))
  request.document_revision = revision
  const names = formats.map((f) => `${filename}.${f}`)
  if (request.include_edited_script) names.push(`${filename}${input.scriptSuffix ?? '_edited.py'}`)
  const newerObjects = input.scope === 'canvas'
    ? newerObjectCount(input.doc.objects)
    : input.mergePages?.length ? 0 : newerObjectCount(input.annotations ?? [])
  return { request, names, revision, newerObjects }
}

/**
 * 这次导出会写到哪些文件的身份（范围 / 对象 / 文件名主干 / 格式 / 导出目录），QA-WIN-18。
 * 撞名确认问的是「这几个文件已存在，覆盖吗」——之后表单里任何一项变了，那句确认就不再是在问现在这次导出，
 * 「覆盖」也就不许发。只量会改变输出目标的字段，不量画布内容 / 报告（那些随「覆盖」取最新）。
 */
export function exportTargetKey(input: ExportRequestInput): string {
  const epsOk = (input.offers
    ? epsAvailability(input.scope, input.figureId ?? null, input.route, false, input.offers, input.panel ?? null)
    : epsAvailability(input.scope, input.figureId ?? null, input.route, false, undefined, input.panel ?? null)).ok
  const formats = FORMATS.filter((f) => input.formats.includes(f) && (f !== 'eps' || epsOk))
  return JSON.stringify([
    input.documentId,
    input.scope,
    input.scope === 'original' ? (input.mergePages?.map((p) => p.figureId) ?? input.figureId ?? null) : null,
    stripOutputExtension(input.filename, formats),
    formats,
    input.includeScript === true,
    input.exportDir ?? null,
  ])
}

function clampPpi(ppi: number): number {
  if (!Number.isFinite(ppi)) return PPI_DEFAULT
  return Math.min(PPI_MAX, Math.max(PPI_MIN, Math.round(ppi)))
}

/**
 * 剥离 `figure_snapshot` 执行凭据（不改原请求载荷）。
 * 导出期间后端重拉被 LRU 淘汰的 worker 会广播 `figure.snapshot_invalidated`，前端随之摘掉或
 * 轮换面板上的 `figureSnapshot`；这是缓存凭据刷新而不是用户改了画布，不该在导出完成时误报
 * 「导出期间文档被编辑过」（#3621）。
 */
function withoutFigureSnapshot<T extends object>(item: T): T {
  if (!('figure_snapshot' in item)) return item
  const copy = { ...item }
  delete (copy as { figure_snapshot?: unknown }).figure_snapshot
  return copy
}

/** 这次导出涉及的源各自的主动重跑次数；没重跑过的不进表 */
function rerunMarks(input: ExportRequestInput, request: ExportRequest): [string, number][] {
  const sources = request.scope === 'canvas'
    ? input.doc.objects.flatMap((o) => (o.type === 'panel' && !o.hidden ? [o.fileId] : []))
    : (request.merge_pdf?.pages ?? (request.original ? [request.original] : [])).map((p) => p.figure_id)
  const pj = currentProjectId()
  return [...new Set(sources)].sort().flatMap((id): [string, number][] => {
    const count = userRerunCount(pj, id)
    return count ? [[id, count]] : []
  })
}

/**
 * 这一份快照的指纹。
 *
 * 量的是**「现在再导一次会不会出来另一个文件」**，不是"文档有没有被动过"：
 * 改个画布名、折叠个侧栏、撤销又重做一次，导出结果一模一样，那就不该在完成
 * 时冒一句"导出期间文档被编辑过"。所以指纹取自**将要送去合成的那份载荷**，
 * 而不是某个自增计数器。
 *
 * `userReruns` 是这次导出涉及的源里、被用户主动重跑过的那些（`rerunMarks`）：数据可能变了，而载荷看不出来。
 * 空表时指纹与不带它逐字节相同。
 *
 * 只是个指纹，不是密码学摘要：这里要的是"变了没有"，碰撞的代价是一次漏报
 * 提示，不是数据错误。
 */
export function snapshotRevision(request: ExportRequest, userReruns: readonly [string, number][] = []): string {
  const canvas = request.canvas
    ? { ...request.canvas, objects: request.canvas.objects.map((o) => (o.type === 'panel' ? withoutFigureSnapshot(o) : o)) }
    : null
  const original = request.original ? withoutFigureSnapshot(request.original) : null
  const merge_pdf = request.merge_pdf
    ? { ...request.merge_pdf, pages: request.merge_pdf.pages.map(withoutFigureSnapshot) }
    : undefined
  const material = JSON.stringify({
    scope: request.scope,
    canvas,
    original,
    ...(merge_pdf ? { merge_pdf } : {}),
    ...(request.pdf_panel_bookmarks ? { pdf_panel_bookmarks: true } : {}),
    ...(request.pdf_panel_layers ? { pdf_panel_layers: true } : {}),
    ...(request.pdf_annotation_layer ? { pdf_annotation_layer: true } : {}),
    ...(request.pdf_text_attachment ? { pdf_text_attachment: true } : {}),
    ...(userReruns.length ? { userReruns } : {}),
  })
  // FNV-1a 32 位，两轮不同种子拼成 64 位：短、稳定、跨平台逐字节一致
  return `${fnv1a(material, 0x811c9dc5)}${fnv1a(material, 0x01000193)}`
}

function fnv1a(text: string, seed: number): string {
  let h = seed >>> 0
  for (let i = 0; i < text.length; i++) {
    h ^= text.charCodeAt(i)
    h = Math.imul(h, 0x01000193) >>> 0
  }
  return h.toString(16).padStart(8, '0')
}

/** 与 RenderCore 及原图网格的 Python round 一致，恰好半像素取偶数，最小一像素。 */
const rasterCount = (value: number) => Math.max(1, pyRound(value, 0))

/** 位图原件合成后的两轴像素数。与 raster.original_grid 一样按源图密度算，90° 对调。 */
export function originalRasterGrid(
  box: { w: number; h: number },
  spec: Pick<OriginalOutputSpec, 'sourceKind' | 'widthMm' | 'heightMm' | 'pixelWidth' | 'pixelHeight'>,
  panel: Pick<PanelObject, 'rotation'> | null,
) {
  if (spec.sourceKind !== 'raster' || !spec.pixelWidth || !spec.pixelHeight) return undefined
  const dx = spec.pixelWidth * 25.4 / spec.widthMm
  const dy = spec.pixelHeight * 25.4 / spec.heightMm
  const swaps = panel && rotationSwaps(panelRotation(panel))
  return {
    w: rasterCount(box.w * (swaps ? dy : dx) / 25.4),
    h: rasterCount(box.h * (swaps ? dx : dy) / 25.4),
  }
}

/**
 * 「出来多少像素」——**按这次的范围算**。
 *
 * * 画布范围：页面 mm × ppi；
 * * 原图 + **照抄源位图**：源像素网格（ppi 不出场）；
 * * 原图 + 矢量源，**或位图源但带 override**（引擎会重画一张，拿到的是 PDF）：
 *   图幅 mm × ppi；
 * * 规格还没解析出来：不报一个编出来的数（回空串）。
 *
 * 画布上的呈现（ADR 0028 §6）：原图按「这张图在导出页面上的框」算（`box`，图幅 × 裁剪、转 90° 对调）；
 * 位图源保留源像素网格时报裁剪那块的源像素（`sourcePixels`，同样对调）——与导出的文件同一组数（所见即所得）。
 *
 * `copiesVerbatim` 必须由调用方给：这个模块看不见面板有没有 override，而
 * "是不是照抄"恰恰取决于它——单看 `sourceKind === 'raster'` 的话，一张带
 * override 的位图会被报成源像素网格，而它其实要被重画（PR #214 第四轮评审）。
 */
export function pixelPreview(
  scope: ExportScope,
  ppi: number,
  page: { w: number; h: number },
  spec: OriginalOutputSpec | null,
  copiesVerbatim = false,
  look?: { box?: { w: number; h: number }; sourcePixels?: { w: number; h: number } },
): string {
  // renderchild 按 PDFium 读到的单精度页面 pt 决定像素。半像素附近直接用双精度 mm 会错一列。
  const px = (mm: number) => rasterCount(Math.fround(mmToPt(mm)) * ppi / 72)
  if (scope === 'canvas') {
    return translate('measure.pxSize', { w: px(page.w), h: px(page.h) })
  }
  if (!spec) return ''
  if (copiesVerbatim && spec.pixelWidth && spec.pixelHeight) {
    return translate('measure.pxSize', { w: spec.pixelWidth, h: spec.pixelHeight })
  }
  if (look?.sourcePixels) return translate('measure.pxSize', look.sourcePixels)
  const box = look?.box ?? { w: spec.widthMm, h: spec.heightMm }
  return translate('measure.pxSize', { w: px(box.w), h: px(box.h) })
}

/**
 * 画布上的呈现 → `original.crop / rotation / flip_h / flip_v / opacity`（只带非缺省的）。没有图幅（spec）就不带：
 * 后端要按图幅算裁后 / 转后的页面。位图源的裁剪**吸附到源像素**：页面像素 = 裁剪那块的源像素、一一对应，不重采样。
 */
function lookFields(panel: PanelObject | null, spec: OriginalOutputSpec | null): Pick<
  ExportOriginalSource, 'crop' | 'rotation' | 'flip_h' | 'flip_v' | 'opacity'
> {
  if (!panel || !spec || !(spec.widthMm > 0) || !(spec.heightMm > 0)) return {}
  const out: Pick<ExportOriginalSource, 'crop' | 'rotation' | 'flip_h' | 'flip_v' | 'opacity'> = {}
  const c = originalExportCrop(panel, spec)
  if (c) out.crop = c
  const rot = panelRotation(panel)
  if (rot) out.rotation = rot
  if (panel.flipH) out.flip_h = true
  if (panel.flipV) out.flip_v = true
  if (panel.opacity != null && Number.isFinite(panel.opacity) && panel.opacity < 1) out.opacity = Math.max(0, panel.opacity)
  return out
}

function padField(pad: FramePad | null): { pad_mm?: [number, number, number, number] } {
  if (!pad || isZeroPad(pad)) return {}
  const { l, t, r, b } = roundedFramePad(pad)
  return { pad_mm: [l, t, r, b] }
}
