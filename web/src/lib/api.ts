import { PRODUCT_NAME } from './brand'
import type { OriginNotSaved } from '@/lib/originNotSaved'
import { unknownMathSymbol } from './mathError'
import { effectiveOverride } from './effectiveOverride'
import type { ChartSourceReceipt } from './chartSourceReceipts'
import { figureSnapshotPreviewIdentity, sameFigureSnapshotReference } from './figureSnapshotPreview'
import { figureOriginIdentity, sameFigureOrigin, validFigureOrigin, validFigureSnapshot } from './figureSnapshot'
import type { ProjectFileAxis, ProjectFileEdit, ProjectFileRead, ProjectFileRecovery, ProjectFileReservation, ProjectFileResult, ProjectFileView } from './projectFileSession'
import type { ReadGradient } from './gradient'
import type { ProjectLayoutResult, ProjectWriteSpec } from './autosaveProject'
import { classifyArtifactFailure } from '@/lib/artifactReason'
import type { RenderPurpose } from '@/lib/renderPurpose'
import { ArtifactValidationError, FIGSIZE_SOURCE_POLICY, verifiedSource, type ArtifactRequestFields } from '@/lib/artifactValidation'
import { captureProjectEpoch } from '@/lib/projectEpoch'
import { BOOT_REQUEST_TIMEOUT_MS, isConnectFailure, readStartup, STARTUP_PROBE_TIMEOUT } from '@/lib/startupProbe'
import { apiUrl, apiUrlFor, currentProjectId, withProject, withProjectFor } from '@/lib/session'
import { formatMessage, i18n, literal, msg, t, type UiMessage } from '@/i18n'
import { currentReviewLine } from '@/lib/reviewLine'
import type { ExportRoute } from '@/lib/exportRoute'
import type { FontCatalog } from '@/lib/fontCatalog'
import type { Remedy } from '@/lib/fixRemedy'
import type { AiDataSignif } from '@/lib/signif'
import type { FigureExecutionProof } from '@/lib/figureExecutionProof'
import type { CanvasObject, ChartSourceRef, ColorKeyOwned, FigureDocument, FigureOrigin, FigureSnapshot, LayoutGroup, PanelChartState, PanelObject, PanelOverride, ProjectDocument, SourceFont, StyleTokens } from '@/types/document'
import { SCHEMA_CURRENT } from '@/types/document'
import { identityBytes, validateChartBinding, validateChartModel, type ChartAxes, type ChartLegendBinding } from '@/types/chartModel'
import type { PublicationProfile } from '@/lib/profile'
import type { ManifestFrame } from '@/lib/figureFrame'
import type { ComputedRenderFrame } from '@/lib/chartFrame'
import type { ChartPresentation } from '@/lib/chartPresentation'
import type { IdentityRename } from '@/lib/overrideIdentity'
import type { PreviewMetadata } from '@/lib/previewBudget'
import type { ScriptArgsSchema } from '@/lib/scriptArgsForm'
import type { ThumbObject, ThumbPage } from '@/types/thumb'

export interface PanelInfo {
  imported_chart?: ImportedChart
  id: string
  name: string
  /**
   * 注册表认的「这个文件是哪张图」（后端 `Registry.artifact_stem`，#1251）。只在与文件名 stem 不同时才发：
   * 同脚本里 `panel.png`（甲）与 `panel.pdf`（乙，登记为 `panel-2`）时，pdf 面板的 `stem` 是 `panel-2`。
   * 交接 `?open=<stem>` 与「runtime 素材 ↔ 磁盘图」的配对都按它；缺省 = 文件名 stem（老项目 / 老后端）。
   */
  stem?: string
  folder: string
  kind: 'pdf' | 'raster' | 'svg'
  native_w_mm: number
  native_h_mm: number
  px_w?: number
  px_h?: number
  /** 位图「看起来」是哪类图（后端自动识别，只读事实，ADR 0227；判据未接，前端其余处不读）。矢量 / PDF 没有；位图缺席 = 后端还没算完，不是 unknown */
  raster_kind?: { status: 'line_art' | 'photo' | 'combination' | 'unknown'; basis: 'auto'; version: number }
  /** 写回会一并覆盖的同名另一后缀文件名（磁盘上确有的；被同名 PDF 让位隐藏的 PNG 只能从这里知道）。没有就不发 */
  write_back_twins?: string[]
  mtime: number
  /** 有值 = 由 matplotlib 脚本产出，可参数化编辑 */
  script?: string
  cost?: string
  /**
   * 「写回原始文件」时一并烙下的 override 基线。
   * 磁盘上的 PDF/PNG 已经包含这些修改，新建面板实例要继承它，
   * 否则进编辑态会看到「脚本原始状态」而不是文件当前的样子。
   */
  baked_overrides?: { gid: string; prop: string; value: unknown }[]
  /**
   * 上面那份基线**此刻仍烙在磁盘文件上**吗（后端按写回时记录的文件身份判，
   * `_baked_matches_file`）。`false` = 文件在写回之后被外部改写过（用户重跑
   * 了自己的构建脚本），「文件已是基线那个样子」不再成立——继承照旧，但
   * `isJustBakedBaseline` 必须回 false，让面板按普通 overrides 走引擎渲染。
   * 老后端不发这个字段：`undefined` 维持旧行为（当作有效），不是 `false`。
   */
  baked_current?: boolean
  /**
   * 这张图的**接入状态**（后端 `engine/readiness.py`，与
   * `GET /api/project/readiness` 同一次计算的投影）。
   *
   * 与上面的 `script` 是两回事，别用它去替换：`script` 只回答"注册表声明了
   * 映射没有"，`capability.status` 才分得出「脚本还在」（`editable`）与
   * 「注册表指着的那个文件已经不在了」（`source_missing`）。
   *
   * 可选：就绪度扫描与素材遍历之间新出现的素材这一轮没有 capability，
   * 后端**不编一个**——`undefined` 的意思是"这一轮还不知道"，不是
   * `layout_only`。
   */
  capability?: PanelCapability
  /**
   * 这张素材文件**自己**说它有多大（后端 `engine/originalspec.py`，ADR 0028）。
   *
   * 与 `native_w_mm` / `native_h_mm` 不是两份数据：那两个老字段就是
   * `logical_w_mm` / `logical_h_mm` 的投影（后端同一次计算）。留着它们是因为
   * 老前端只认它们；新代码一律走 `lib/originalSpec.ts`。
   *
   * 可选：老后端不发这一块，`undefined` 的意思是"这个后端没有这份事实"，
   * **不是**"这张图没有规格"——解析时退到文档里那份，见 originalSpec.ts。
   */
  original_spec?: AssetOriginalSpec
  /**
   * 同一张图的几份文件（ADR 0184 §一，后端 `engine/figuregroup` 是唯一出处）：图键、是不是这张图的主文件
   * （PDF > 最大位图 > SVG）、这张图的全部文件 id。老后端不发：`undefined` = 一份文件一张图（旧行为）。
   */
  figure_key?: string
  primary?: boolean
  formats?: string[]
  /**
   * 画这张图的脚本（项目相对路径）：Python 注册表、R / MATLAB 源码里写死的输出、或同目录同名的 R / MATLAB 脚本
   * （ADR 0184 修订）。只用于「这张图归哪个脚本」（范围、归组）；能不能进图内编辑仍只看 `script` / `capability`。
   */
  source_script?: string
}

/**
 * 素材的原图规格（后端事实层）。**没测量的维度一律 `null`**，不许合并进
 * 相邻取值：`dpi: null` 与 `dpi: 96` 是两个不同的答案。
 */
export interface AssetOriginalSpec {
  source_kind: 'vector' | 'raster'
  logical_w_mm: number
  logical_h_mm: number
  px_w: number | null
  px_h: number | null
  dpi: number | null
  /**
   * 后端发 `metadata`（文件写了）/ `assumed`（位图没写，按格式假定）/
   * `unknown`（矢量源，密度这一维不适用）。`derived`（由已知 mm 与像素反算）
   * 只在**只剩文档那份**时由前端产生，见 `lib/originalSpec.ts`。
   * 闭集与后端 `engine/originalspec.DPI_SOURCES` 同源，
   * `test_frontend_and_backend_agree_on_the_dpi_source_set` 看着。
   */
  dpi_source: 'metadata' | 'assumed' | 'derived' | 'unknown'
  /** 矢量视口（pt）；位图为 null */
  viewport_pt: [number, number] | null
  /** 透明背景；没测量为 null */
  transparent: boolean | null
}

/**
 * 素材与源脚本关系的**闭集**。后端 `engine/readiness.py` 的 `STATUSES` 是
 * 唯一出处；前端不许另起同义状态，也不许自己按 `script` 有没有值再猜一遍
 * （那正是改造前三个界面给出三种答案的成因）。
 */
export type ReadinessStatus =
  /** 已连接源脚本，可进图内编辑 */
  | 'editable'
  /** 静态已能唯一确定脚本，但还没登记成功（只读项目 / 注册表坏了 / 写失败） */
  | 'auto_linkable'
  /** 有产图脚本，但输出文件名要用户主动跑一遍才知道 */
  | 'needs_probe'
  /** 同一个 stem 被多个脚本认领——机器不裁决 */
  | 'conflict'
  /** 注册表声明了映射，脚本文件已不在。图仍可排版，**不是**文件损坏 */
  | 'source_missing'
  /** 没有可靠源脚本；缩放/裁剪/对齐/标注/导出照旧 */
  | 'layout_only'

/**
 * 稳定 reason code，供前端查自己的文案。**后端不返回翻译好的句子**
 * （它不知道用户选了哪门语言，约定见 `src/tavotto/app.py` 顶部）。
 */
export type ReadinessReason =
  | 'registered_source'
  | 'static_unique_candidate'
  | 'runtime_output_unknown'
  | 'multiple_source_candidates'
  | 'registered_script_missing'
  | 'no_source_candidate'
  | 'project_read_only'
  | 'registry_invalid'
  | 'registry_write_failed'
  /** 这一轮**没跑成**静态扫描。与 `no_source_candidate`（量过了、没有候选）
   *  是两件事——合并的话，一次瞬时错误会让整个项目看起来"确实没有可编辑的图"。 */
  | 'source_scan_unavailable'

export interface PanelCapability {
  status: ReadinessStatus
  reason_code: ReadinessReason
  /** 已绑定的源脚本（项目相对路径）；未绑定时为 `null`，**绝不拿候选顶替** */
  script: string | null
  /** 待确认的候选脚本（项目相对路径）。`details.candidate_scope` 说明它是
   *  这张图的候选（`panel`）还是项目级的一份清单（`project`） */
  candidates: string[]
  /** 界面可以提供「试运行确认」——有具体候选才为 true。**不代表后端会去跑** */
  can_probe: boolean
  /** 界面可以提供「手工关联」；只读项目上为 false（登记要落盘） */
  can_manual_link: boolean
  /**
   * 这张图旁边同主干名的 R / MATLAB 脚本（ADR 0143 修订「项目内入口」）。**后端判的**（同目录、`sourcelang.detect`
   * 认得出语言、无歧义），前端只翻译，不自己按后缀配对。老后端没有这个字段（= 没有入口）。
   */
  foreign_source?: ForeignSource | null
}

export interface ForeignSource {
  /** 脚本（项目相对路径） */
  script: string
  language: 'r' | 'matlab'
}

export interface ReadinessPanel extends PanelCapability {
  /** 与 `PanelInfo.id` 逐字相同的项目相对 id */
  id: string
  /**
   * 注册表的键，也是**关联动作真正的对象**。同一个 stem 可能挂着两份素材
   * （`FigA.pdf` 与 `raster/FigA.png`），给其中一份选源脚本，另一份跟着变。
   *
   * 后端给出来是为了让界面**不必**自己从 id 切一次：`sub/Fig.v2.pdf` 的 stem
   * 是 `Fig.v2`，既不是 id，也不是第一个点号之前那一段。
   */
  stem: string
  details: { entry?: string; cost?: string; candidate_scope?: 'panel' | 'project' }
}

/** 逐状态计数 + 总数。`total` 是素材数，不是六个状态的另一种写法 */
export type ReadinessSummary = { total: number } & Record<ReadinessStatus, number>

export interface ReadinessReport {
  project_id: string
  /** 报告内容的哈希：同一份事实下不变，任一被用户看见的事实变了它必变。
   *  **不含** `generated_at`，也不受无关文件 mtime 影响 */
  fingerprint: string
  generated_at: number
  summary: ReadinessSummary
  panels: ReadinessPanel[]
  /** `null` = 这一轮没跑静态扫描。**缺席不是零**——把没测量说成"没有冲突"，
   *  用户会一直等一个永远不来的提示 */
  conflicts: { stem: string; candidates: string[]; resolved_by: string | null }[] | null
  project: {
    writable: boolean
    /** `null` = 项目里根本没有注册表文件（还没起草过），与"有、但坏了"不同 */
    registry_valid: boolean | null
    scan_ok: boolean
    can_rescan: boolean
  }
  issues: { code: ReadinessReason; params: Record<string, string> }[]
}

export interface PanelsResponse {
  figures_dir: string
  panels: PanelInfo[]
  /**
   * 「是素材、但用不了」的文件（目前只有支持范围之外的 TIFF，后端 `tavotto/tiffprobe.py`）。
   * 它们不在 `panels` 里——没有尺寸、画不出来——但也不许静默消失：素材库如实列出来，
   * `code` 按 `errors:backend.<code>` 翻译（params 只有 `file`）。老后端不发这个字段。
   */
  unsupported?: UnsupportedAsset[]
  /** 素材区的显示范围（ADR 0184 §三）；老后端不发 = 整个文件夹 */
  view_scope?: ViewScope
}

export interface UnsupportedAsset {
  id: string
  name: string
  folder: string
  code: string
}

/** 带上服务器错误体的 Error：某些端点会附带可操作的线索（如就近可用路径） */
export class ApiError extends Error {
  status: number
  body: Record<string, unknown>
  /** 响应头 `X-Tavotto-Diagnostic-Ref`：错误体不是对象时后端把诊断引用放在这里（T04）；没有 = null */
  diagnosticRef: string | null
  constructor(message: string, status: number, body: Record<string, unknown>, diagnosticRef: string | null = null) {
    super(message)
    this.status = status
    this.body = body
    this.diagnosticRef = diagnosticRef
  }
}

/**
 * 后端错误 → 当前语言的一句话。
 *
 * 约定见 `src/tavotto/app.py` 顶部：用户会看到的失败带稳定 `code` + `params`，
 * `error` 里的中文原文只是回退。**先查 code**，查不到才用原文——后端不知道
 * 用户选了哪门语言，让它去猜等于把语言偏好搬到服务端。
 *
 * 没 code、或本前端还不认识这个 code 时原样透出后端那句话：一句中文总比
 * 一串 `errors:backend.xxx` 有用，也比「发生了未知错误」有用。
 */
export function backendErrorText(e: unknown): string {
  return formatMessage(backendErrorMsg(e))
}

/**
 * 同 `backendErrorText`，但后端给了 code、本前端却没有这个 code 的文案时，显示调用方给的一句正式说明，
 * 而不是后端原文（原文是英文诊断句，不给用户看）。没有 code 的失败（网络中断等）照旧透出。
 */
export function backendIssueText(code: string, params: Record<string, unknown>, fallback: string): string {
  const m = backendCodeMsg(code, params, '')
  return m.key === 'literal' ? fallback : formatMessage(m)
}

export function backendCodedErrorText(e: unknown, fallback: string): string {
  const m = backendErrorMsg(e)
  const coded = e instanceof ApiError && typeof e.body?.code === 'string' && e.body.code !== ''
  return m.key === 'literal' && coded ? fallback : formatMessage(m)
}

/**
 * 同一条错误的**描述符**版本，给活得比一次渲染长的地方用（常驻错误 toast、
 * 确认框、历史标签）。
 *
 * `backendErrorText` 是当场翻的：错误 toast 会一直挂到用户手动关掉，中途
 * 切语言时 `StatusToasts` 会重渲染，可里面那句话早已被 `literal()` 冻成上
 * 一门语言，**再也换不回来**（code 与 params 都被拼进字符串了）。
 */
/**
 * 引擎（worker）错误的描述符版本（issue #30）。
 *
 * worker 的 `error` 原文是中文（`脚本执行失败: …`），英文界面直接显示等于
 * 泄漏中文系统文案。code 在 `errors:backend.*` 里有文案时按当前语言渲染，
 * `{{error}}` 用 **traceback 的最后一行**（`RuntimeError: …`——那是诊断
 * 原文，按 i18n 纪律不翻，也不依赖后端消息的中文前缀格式）；没有文案的
 * code 照旧原文透出。两条控制面（Python 池 / workerd）走的都是同一形状。
 */
function artifactErrorMsg(err: unknown): UiMessage {
  // reason → 文案 key 的映射只在 `artifactReason.ts` 的那张表里
  return msg(classifyArtifactFailure(err).messageKey, undefined, 'errors')
}

/**
 * `errors:backend.<code>` 的键。`image_format_mismatch` 有文件名时用点名那一句（`_file`），没有（敏感运行里与参数有关的文件名被省掉）
 * 用「这张图片」那一句——同一个码两句话，占位符各自对得上后端给的参数。
 */
export function backendTextKey(code: string, params?: Record<string, unknown>): string {
  if (code === 'module_blocked_by_os_policy') {
    // Windows 的系统安全策略拦下了编译扩展（TVD-4H2M）：组策略与应用程序控制策略各一句，认得出模块名时点名（`_module`）
    // 四个键都写成完整字面量：拼出来的键在源码里搜不到，死键扫描（tests/test_i18n_dead_keys.py）也认不出它有发射点
    const named = typeof params?.module === 'string' && !!params.module
    if (params?.policy === 'group_policy') {
      return named ? 'backend.module_blocked_by_os_policy_group_module' : 'backend.module_blocked_by_os_policy_group'
    }
    return named ? 'backend.module_blocked_by_os_policy_module' : 'backend.module_blocked_by_os_policy'
  }
  return code === 'image_format_mismatch' && typeof params?.file === 'string' && params.file
    ? 'backend.image_format_mismatch_file'
    : `backend.${code}`
}

export function engineErrorMsg(err: unknown): UiMessage {
  // 请求没到本机服务（浏览器各写各的英文原文：Failed to fetch / Load failed / NetworkError…）
  if (err instanceof TypeError && /failed to fetch|load failed|networkerror/i.test(err.message)) {
    return msg('render.unreachable', {}, 'errors')
  }
  // matplotlib 公式解析：末行是 pyparsing 的英文长句，点名那个认不出的命令就够；原文仍在详情里
  const symbol = err instanceof EngineError ? unknownMathSymbol(err.traceback) : undefined
  if (symbol) return msg('render.mathSymbol', { symbol }, 'errors')
  if (err instanceof ArtifactValidationError || (err instanceof EngineError && err.code === 'artifact_source_unavailable')) {
    return artifactErrorMsg(err)
  }
  if (err instanceof EngineError && err.installRoute === 'unsupported_platform') {
    return msg('prep.line.depsPlatform', { module: err.module }, 'workspace')
  }
  if (err instanceof EngineError && err.code && i18n.exists(`backend.${err.code}`, { ns: 'errors' })) {
    const detail = err.traceback.trim().split('\n').at(-1)?.trim() ?? ''
    // 文案要 {{error}} 却拿不到 traceback（老 server / 精简错误体）时退回
    // 原文透出——「The script failed: 」后面空着比中文原文更没用；
    // 不吃占位符的文案（worker_timeout 这类）照常本地化
    const template = String(
      i18n.getResource(i18n.language, 'errors', `backend.${err.code}`) ?? '',
    )
    if (detail || !template.includes('{{error}}')) {
      // 结构化 params（错误转换合同 `pool.recovery_params`，如 TeX 缺的命令 / 文件）一并给文案；
      // `error` 永远是 traceback 末行，不让 params 里的同名键盖掉
      return msg(backendTextKey(err.code, err.params), { ...(err.params ?? {}), error: detail }, 'errors')
    }
  }
  return literal(err instanceof Error ? err.message : String(err))
}

export function backendErrorMsg(e: unknown): UiMessage {
  if (e instanceof ArtifactValidationError) return engineErrorMsg(e)
  if (e instanceof ApiError) {
    const code = typeof e.body?.code === 'string' ? e.body.code : ''
    return backendCodeMsg(code, (e.body?.params ?? {}) as Record<string, unknown>, e.message)
  }
  // 后端没给 code（或本地还没有这条文案）：原文照抄，不翻
  return literal(e instanceof Error ? e.message : String(e))
}

function originResettable(params: Record<string, unknown> | undefined): UiMessage | null {
  if (!Array.isArray(params?.reasons)) return null
  const keys = params.reasons.map((reason) => `backend.${String(reason)}`)
  if (!keys.length || !keys.every((key) => i18n.exists(key, { ns: 'errors' }))) return null
  return keys
    .map((key) => msg(key, undefined, 'errors'))
    .reduce((first, second) => msg('originRefusal.pair', { first, second }, 'errors'))
}

/** 只因自动分箱打不开：指定一次箱宽就能打开，和「恢复为默认」相反，所以单独一句。 */
function originAutomaticBins(params: Record<string, unknown> | undefined): boolean {
  const reasons = params?.reasons
  return Array.isArray(reasons) && reasons.length > 0 && reasons.every((r) => r === 'origin_automatic_bins')
}

/** 图层弹窗里说另几层为什么打不开；没有专句的原因返回空。 */
export function originLayerReason(params: Record<string, unknown> | undefined): UiMessage | undefined {
  if (originAutomaticBins(params)) return msg('originRefusal.automaticBinsLayer', undefined, 'errors')
  const items = originResettable(params)
  return items ? msg('originRefusal.remedy', { items }, 'errors') : undefined
}

/** 打不开的 Origin 工程在提示条第二行放什么：能恢复默认的只放做法（第一行已经说了没放进去），否则放通用句。 */
export function originRefusalHint(params: Record<string, unknown> | undefined): UiMessage {
  if (originAutomaticBins(params)) return msg('originRefusal.automaticBins', undefined, 'errors')
  const items = originResettable(params)
  return items
    ? msg('originRefusal.remedy', { items }, 'errors')
    : msg('backend.origin_import_unsupported', undefined, 'errors')
}

/**
 * 「code + params → 当前语言的一句话」的内核，给不经 ApiError 走的结构化
 * 错误用（试运行探测的 result.error 是 200 响应里的**结果**，不是 HTTP
 * 错误）。规则与 `backendErrorMsg` 完全一致：先查 code，查不到用后端原文。
 */
export function backendCodeMsg(
  code: string | undefined,
  params: Record<string, unknown> | undefined,
  fallback: string,
): UiMessage {
  // 用 exists 而不是 defaultValue 判「有没有这条」：i18n 那边的
  // parseMissingKeyHandler 会把缺失的 key 原样吐回来（界面上看得见是哪条），
  // 那样 defaultValue 永远轮不到，缺文案时用户看到的就是 `backend.xxx`。
  if (code === 'origin_copy_page_failed' && typeof params?.reason === 'string' && params.reason !== code) {
    const detail = backendCodeMsg(params.reason, params.cause as Record<string, unknown> | undefined, params.reason)
    return msg('backend.origin_copy_page_failed', { page: params.page, detail }, 'errors')
  }
  // Only settings that reopen once put back to their default carry a
  // `backend.<reason>` name; anything else keeps the general sentence.
  if (code === 'origin_import_unsupported') {
    if (originAutomaticBins(params)) return msg('originRefusal.automaticBins', undefined, 'errors')
    const items = originResettable(params)
    if (items) return msg('originRefusal.resettable', { items }, 'errors')
  }
  if (code === 'artifact_source_unavailable') return artifactErrorMsg({ params })
  // T03：用户给了参数但脚本仍因参数停下——同一个稳定码，文案不能再说"没带参数"
  if (code === 'script_needs_arguments' && Number(params?.argv_count) > 0) {
    return msg('backend.script_rejected_arguments', params ?? {}, 'errors')
  }
  // 数据表的逐格诊断（`chartdata` 的 `data_*`）并进了 `bind_evidence_invalid`：按诊断自己的码说话（第几行第几列、什么问题）
  if (code === 'bind_evidence_invalid' && typeof params?.issue_code === 'string' && i18n.exists(`backend.${params.issue_code}`, { ns: 'errors' })) {
    return msg(backendTextKey(params.issue_code, params), params, 'errors')
  }
  if (code && i18n.exists(`backend.${code}`, { ns: 'errors' })) {
    return msg(backendTextKey(code, params), params ?? {}, 'errors')
  }
  return literal(fallback)
}

/* --------------------- 项目失效（409 no_project）的统一出口 ------------------- */
/**
 * 后端不认本标签页的项目了：进程重启后 PROJECTS 清空、或项目被别处关掉，而
 * sessionStorage 里还留着旧 pj。此后**每个**请求都是 409 `no_project`
 * （app.py 的 _request_ctx 绝不悄悄落到默认项目），界面却停在原地——点重试
 * 也只是再 409 一次。
 *
 * 所以在请求出口集中认这个码，触发一次「回到项目选择」，然后照常把错误抛给
 * 调用方（语义一点不变，组件层不需要各自认识这个码）。用回调注册而不是直接
 * import projectStore：那边 import 了本模块，反向再引一次就成了循环依赖。
 */
let noProjectHandler: (() => void) | null = null
/** 一次认领只恢复一次。A → B → A 时，同一个项目 id 也已是另一次认领。 */
let recovery: { fired: boolean; startup?: { until: number; started: Set<string> } } = { fired: false }

/** 必须在发送前捕获。等到读取完错误体再问当前项目，会把旧请求的 409 算给新项目。 */
function projectClaim(pj: string | null = currentProjectId(), signal?: AbortSignal | null) {
  return { pj, session: captureProjectEpoch(() => recovery), signal }
}

export function setNoProjectHandler(fn: (() => void) | null): void {
  noProjectHandler = fn
}

/** 重新认领到项目后调用：下一次项目失效时还要能把用户送回选择器 */
export function armNoProjectRecovery(opts?: { startup: true }): void {
  recovery = { fired: false }
  if (opts?.startup) recovery.startup = { until: performance.now() + BOOT_REQUEST_TIMEOUT_MS, started: new Set() }
}

/**
 * 409 + `code=no_project` → 触发一次恢复。**只认这一个码**：同样是 409 的
 * `stale_write`（自动保存的乐观并发）与 `file_locked`（写回撞上独占锁）各有
 * 各的处理，误伤它们等于把用户的改动扔了。
 */
function noteProjectGone(
  status: number,
  body: Record<string, unknown>,
  claim: ReturnType<typeof projectClaim>,
): void {
  if (status !== 409 || body?.code !== 'no_project') return
  // 只有**当前项目**失效才把用户送回选择器：离开时的缩略图 / 别的项目的归档预览
  // 迟到回来报 no_project，不该把已经切过去、活得好好的项目一起甩出画布。
  if (claim.signal?.aborted || !claim.session.still() || claim.pj !== currentProjectId()) return
  if (recovery.fired || !noProjectHandler) return
  recovery.fired = true
  try {
    noProjectHandler()
  } catch {
    /* 恢复动作自己出错，不能连累本次请求的错误往上抛 */
  }
}

/**
 * 引擎兜底 500（`code === 'internal_error'`）的汇聚出口——「意外错误卡」的来源之一（PR A）。
 * **只认这个兜底码**：具体业务码各有各的卡。回调注册制（同上，避免 api ↔ store 成环）；只带方法与路由，
 * 不带 params / 响应体。回调里的异常吞掉，绝不改变本次请求往上抛的错误。
 */
let engine500Handler: ((n: { method: string; url: string }) => void) | null = null
export function setEngine500Handler(fn: ((n: { method: string; url: string }) => void) | null): void {
  engine500Handler = fn
}
function noteEngine500(status: number, body: Record<string, unknown>, method: string | undefined, url: string): void {
  if (status < 500 || body?.code !== 'internal_error' || !engine500Handler) return
  try {
    engine500Handler({ method: (method ?? 'GET').toUpperCase(), url })
  } catch {
    /* 同上 */
  }
}

/** 失败响应的 JSON 错误体（非 JSON 时给空对象）；只在 !res.ok 时调用 */
const errorBody = (res: Response): Promise<Record<string, unknown>> =>
  res
    .json()
    .then((b) => (b ?? {}) as Record<string, unknown>)
    .catch(() => ({}) as Record<string, unknown>)

/**
 * `pj` 显式给出时用它，不用全局当前项目：见 `session.apiUrlFor` 的说明——
 * 排队稍后才发出的写入，属于**排队那一刻**的项目。`undefined` = 用全局的。
 */
async function jsonFetch<T>(url: string, init?: RequestInit, pj?: string | null, recoverProject = true, send: typeof fetch = fetch): Promise<T> {
  const claim = projectClaim(pj, init?.signal)
  const res =
    pj === undefined
      ? await send(apiUrl(url), withProject(init))
      : await send(apiUrlFor(url, pj), withProjectFor(init, pj))
  if (!res.ok) {
    let detail = `HTTP ${res.status}`
    let body: Record<string, unknown> = {}
    try {
      body = (await res.json()) as Record<string, unknown>
      if (typeof body?.error === 'string') detail = body.error
    } catch {
      /* 非 JSON 错误体，保留状态码 */
    }
    if (recoverProject) noteProjectGone(res.status, body, claim)
    if (!claim.signal?.aborted) noteEngine500(res.status, body, init?.method, url)
    throw new ApiError(detail, res.status, body, res.headers?.get('X-Tavotto-Diagnostic-Ref') || null)
  }
  return res.json() as Promise<T>
}

export const fetchPanels = () => projectMetadata<PanelsResponse>('/api/panels')

/** 磁盘素材文件 id → 注册表认的 stem（后端 `Registry.artifact_stem`，#1251）：权威值，清单里没有这个文件也答得出。 */
export const fetchPanelStem = (id: string) =>
  jsonFetch<{ id: string; stem: string }>(`/api/panel-stem?id=${encodeURIComponent(id)}`)

/**
 * PDF 原件的字体事实（后端 `artifactinspect.original_font_facts`，ADR 0139 修订 2026-11-24 补充）：
 * 只读文件、不执行脚本。`readable: false` = 读不出，不能据此说它有问题。
 */
export interface PanelFontFacts {
  id: string
  readable: boolean
  /** 文字画成了 Type 3 字体（matplotlib 的默认 `pdf.fonttype=3`）：在别的软件里常常选不中、换不了字 */
  type3: boolean
  /** 有字形落到了占位字（LastResort / `.notdef`）：原件里那几个字是方框 */
  missing_glyphs: boolean
  /** 用到的字体没嵌进文件（脚本开着 `pdf.use14corefonts` 等）：α、负号可能已存成「?」 */
  not_embedded: boolean
}

export const fetchPanelFontFacts = (id: string, pj?: string | null) =>
  jsonFetch<PanelFontFacts>(`/api/panel-font-facts?id=${encodeURIComponent(id)}`, undefined, pj)

/** 精确磁盘 id 的只读事实；不授予执行、几何编辑或发布资格。 */
export interface PanelSourceFacts {
  id: string
  stem: string
  kind: PanelInfo['kind']
  original_spec: AssetOriginalSpec
}

export const fetchPanelSourceFacts = (id: string, pj: string | null = currentProjectId(), owner?: AbortSignal) =>
  readPreview((signal, send) => jsonFetch<PanelSourceFacts>(
    `/api/panel-stem?id=${encodeURIComponent(id)}&original_spec=1`, { signal }, pj, true, send,
  ), owner)

/**
 * 项目接入就绪度。**只读诊断**：后端不跑用户脚本、不 probe、不写盘、不发事件。
 *
 * Prompt 08 的界面直接翻译这份事实，**不许在前端重新猜状态**——每张图的
 * capability 也可以从 `/api/panels` 拿（同一次计算的投影），两处必然一致。
 */
export const fetchReadiness = () => jsonFetch<ReadinessReport>('/api/project/readiness')

/* ------------------- 导入即扫描（T02，`engine/projscan.py`） ------------------- */

/** 扫描状态；`running` 之外都是终局。 */
export type ProjectScanState = 'running' | 'complete' | 'partial' | 'cancelled' | 'failed'
/** phase 词汇是准备会话 phase 的子集（同一份闭集）。 */
export type ProjectScanPhase =
  | 'scanning'
  | 'awaiting_confirmation'
  | 'awaiting_configuration'
  | 'completed'
  | 'action_required'
  | 'cancelled'
export type ProjectScanOutcome =
  | 'scanning'
  | 'target_found'
  | 'already_connected'
  | 'choose_target'
  | 'static_source'
  | 'nothing_found'
  | 'unchecked'
  | 'cancelled'
  | 'failed'

export interface ProjectScanIssue {
  /** `scanbudget.ISSUE_CODES` 的闭集；前端按 code 查句子 */
  code: string
  /** `partial` = 这里确实有东西没看见；`note` = 设计内的静默剪枝 */
  severity: 'partial' | 'note'
  scope: string
  /** 项目相对路径；可能没有 */
  path?: string
  count: number
}

export interface ProjectScanScript {
  script: string
  reason: string
  registered: boolean
  checked: boolean
  unchecked_reason?: string
  entry_candidates: string[]
  static_stems: string[]
}

export interface ProjectScanTarget {
  script: string
  role: 'plot' | 'auxiliary' | 'unknown'
  evidence: string
  registered: boolean
  entry: string | null
  scope: string | null
  checked: boolean
  /** 创建准备会话（T01 端点）的请求体 */
  session_target: { script: string; entry?: string }
}

export interface ProjectScanAction {
  id: string
  kind: 'rescan' | 'cancel_scan' | 'prepare' | 'choose_target'
  target?: { script: string; entry?: string }
}

export interface ProjectScanCheck {
  id: string
  status: 'ok' | 'unknown' | 'partial' | 'needs_action' | 'blocked'
  code?: string
  detail?: Record<string, number>
}

export interface ProjectScanEnvCandidate {
  id: string
  source: string
  scope: 'project' | 'machine'
  label: string
  python_relative: string | null
  /** 没有任何一条被体检过：`unchecked` / `remembered_unverified` / `missing` */
  status: string
}

/**
 * 后端的扫描快照。**前端只读不判**：phase / outcome / 目标选择 / 检查状态都是后端给的事实，这里没有
 * 第二份「能不能运行」的判据。运行中的快照只有 `found` 计数（没有百分比）；终局快照带完整报告。
 */
export interface ProjectScan {
  scan_version: number
  project_id: string
  scan_id: string
  /** 同一进程内单调；前端靠 (scan_id, epoch) 丢旧响应 */
  epoch: number
  observation_seq: number
  reason: string
  state: ProjectScanState
  phase: ProjectScanPhase
  outcome: { kind: ProjectScanOutcome; code?: string }
  budget: { entries: number; scripts: number; assets: number; elapsed_s: number }
  issues: ProjectScanIssue[]
  found?: { scripts: number; assets: number }
  assets?: { count: number; pdf: number; raster: number; browsable: boolean }
  scripts?: ProjectScanScript[]
  targets?: ProjectScanTarget[]
  default_target?: string | null
  target_choice?: 'single' | 'ambiguous' | 'connected' | 'none' | 'incomplete'
  checks: ProjectScanCheck[]
  environment?: {
    verified: boolean
    remembered: { automatic: boolean; exists: boolean } | null
    candidates: ProjectScanEnvCandidate[]
    truncated: boolean
  }
  dependencies?: {
    script: string | null
    files: string[]
    requirements: number
    unsupported: string[]
    evaluated: boolean
  }
  actions: ProjectScanAction[]
  evidence_revision?: string
}

/** 开始（或复用）扫描。不阻塞：后端在后台线程里扫，轮询 / SSE 提示后用 `fetchProjectScan` 补拉。 */
export const startProjectScan = (opts?: {
  force?: boolean
  reason?: 'claim' | 'restore' | 'manual' | 'refresh'
}) =>
  jsonFetch<ProjectScan>('/api/project/scan', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(opts ?? {}),
  })

/** 读当前快照（404 `project_scan_not_started` = 还没开始 / 后端重启过）。 */
export const fetchProjectScan = () => jsonFetch<ProjectScan>('/api/project/scan')

/** 只取消扫描；不碰执行、安装与 worker。 */
export const cancelProjectScan = () =>
  jsonFetch<ProjectScan>('/api/project/scan/cancel', { method: 'POST' })

/* ----------------------------- 项目（Project） ------------------------------ */
/** 层级见 docs/adr/0001-project-canvas-tab-object.md；未打开项目时后端回 409。 */

export interface ProjectStatus {
  open: boolean
  /** 后端给这个项目的短 id；本标签页据此认领项目（见 lib/session.ts） */
  id?: string
  figures_dir?: string
  name?: string
  exists?: boolean
  writable?: boolean
  scripts?: number
  settings?: {
    export_dir?: string
    backup_dir?: string
    allow_write_back?: boolean
    /** 用户对「没有写入权限的项目要不要另存一份」选了继续只读：按项目路径记住，之后打开不再问 */
    readonly_save_as_declined?: boolean
  }
  export_dir?: string
  backup_dir?: string
  /** 本机真实家目录（后端 `Path.home()`）：界面缩写 `~` 只认它，不按路径形状猜 */
  home_dir?: string
  /**
   * 「另存为」把文档写到哪（审计 T04）。规则的唯一出处是后端
   * `app.project_layout_dir()`——界面自己拼 `<项目>/tavottofile` 抄不到
   * 「旧位置只读兼容」与「未打开项目退回数据目录」这两条分支。
   */
  document_dir?: string
  /** 自动保存是否把工作副本写进项目（后端开关，ADR 0211 第二期）；缺 = 旧后端 / 关着 */
  autosave_into_project?: boolean
  /** 打开动作附带：注册表是静态扫描草稿 / stem 归属冲突列表 */
  drafted?: boolean
  conflicts?: string[]
  /** 这是数据目录里的离线教程副本（ADR 0039）；「重新开始教程」只对它可用 */
  tutorial?: boolean
}

export interface RecentProject {
  path: string
  name: string
  last_opened: number
  exists: boolean
  /** 已在后端打开（其它标签页可能正用着）；有值即为它的项目 id */
  id?: string | null
  opened?: boolean
  current: boolean
  /** 教程副本进最近列表但带标记（T-104）：列表显示「教程」而不是数据目录里的路径 */
  tutorial?: boolean
}

/**
 * 主页最近项目一张卡的缩略图事实（后端 `/api/projects/thumb`，只认最近 / 收藏列表里的路径）：
 * `sketch` = 最近一份排版的草图（画 `CanvasThumb`）；`image` = 没有排版，退到项目里第一张图（`recentThumbImageUrl`）；
 * `none` = 什么都没有（保留斜线占位）。
 */
export type RecentThumb =
  | { kind: 'sketch'; rev: string; sketch: { page: ThumbPage; objects: ThumbObject[] } }
  | { kind: 'image'; mtime: number }
  | { kind: 'none' }

export const fetchRecentThumb = (path: string) =>
  jsonFetch<RecentThumb>(`/api/projects/thumb?path=${encodeURIComponent(path)}`)

export const recentThumbImageUrl = (path: string, mtime: number) =>
  `/api/projects/thumb/image?path=${encodeURIComponent(path)}&m=${mtime}`

/** 一张卡每次最多给几个图面板取真实的图（后端 `RECENT_THUMB_MAX_PANELS` 同值，其余保留空框） */
export const RECENT_THUMB_MAX_PANELS = 6

/** 草图里第 `index` 个图面板的小缩略图；`rev` 是草图响应带的排版修订标识，排版变了后端回 404（保留空框） */
export const recentThumbPanelUrl = (path: string, rev: string, index: number) =>
  `/api/projects/thumb/image?path=${encodeURIComponent(path)}&panel=${index}&rev=${encodeURIComponent(rev)}`

export const fetchProject = (signal?: AbortSignal) => jsonFetch<ProjectStatus>('/api/project', { signal })

/** 切回排版原项目之前，按明确归属核对已打开的项目，沿用项目读取的时限。 */
export const fetchLayoutProject = (pj: string, owner: AbortSignal) =>
  projectFileRequest(signal => jsonFetch<ProjectStatus>('/api/project', { signal }, pj), { owner })

/** 后端进程里打开着的全部项目（多标签页各开各的时用来做快速切换） */
export const fetchOpenProjects = (signal?: AbortSignal) =>
  jsonFetch<{ projects: ProjectStatus[]; default: string | null }>('/api/projects', { signal }).then(
    (r) => r.projects,
  )

/**
 * 怎么进来的（ADR 0184 §三）：带着一个脚本（素材区只看脚本的图）/ 明确打开整个文件夹。
 * 不给 = 沿用上次记的范围（最近 / 收藏重开）。
 */
export type ProjectEntry = { entry: 'folder' } | { entry: 'script'; script: string }

export const openProjectApi = (path: string, create = false, entry?: ProjectEntry) =>
  jsonFetch<ProjectStatus>('/api/projects/open', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ path, create, ...entry }),
  })

/** 素材区的显示范围（后端 `config.view_scope`）。老后端不发 = 整个文件夹 */
export interface ViewScope {
  mode: 'folder' | 'scripts'
  scripts: string[]
}

/** 运行了一个脚本：范围是「只看脚本的图」时把它加进去（后台顺手发，失败不打扰用户） */
export const addViewScopeScript = (script: string) =>
  jsonFetch<{ view_scope: ViewScope }>('/api/project/view_scope', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ add_script: script }),
  })

/**
 * 最近与收藏两份列表（同一个端点、同一种条目）。收藏是左栏「工作区」抽屉的；
 * 老后端没有这个字段——当成「没有收藏」，而不是整份请求失败。
 */
export const fetchProjectLists = (signal?: AbortSignal) =>
  jsonFetch<{ recent: RecentProject[]; pinned?: RecentProject[] }>('/api/projects/recent', { signal }).then(
    (r) => ({ recent: r.recent, pinned: r.pinned ?? [] }),
  )

/**
 * 对收藏列表做**一个操作**，回新列表。按路径认对象、由后端对照最新那份执行
 * （`config.edit_pinned`）——不发整张列表：两个标签页各自从旧列表算出的整张列表
 * 会互相盖掉，按下标排队的挪动也会移错项。
 */
export type PinnedOp =
  | { op: 'add' | 'remove'; path: string }
  | { op: 'move'; path: string; delta: number }
  | { op: 'move'; path: string; to_path: string }

export const postPinnedOp = (op: PinnedOp) =>
  jsonFetch<{ pinned: RecentProject[] }>('/api/projects/pinned', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(op),
  }).then((r) => r.pinned)

export const removeRecentProject = (path: string) =>
  jsonFetch<{ ok: boolean }>('/api/projects/remove', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ path }),
  })

/* ------------------------------ 离线教程（ADR 0039） ------------------------------ */

/** `tutorial_meta.json`（schema 1）里前端要用的那几个字段。**没有路径、没有 gid**。 */
export interface TutorialPanelMeta {
  key: string
  /** 素材 id（`Fig1_kinetics.pdf`）——文档里 `PanelObject.fileId` 认的就是它 */
  file: string
  stem: string
  script: string
  /** manifest 的 role 名；coachmark 按 role 找元素，不按 gid */
  editable_roles: string[]
  /** 故意留在图里的一条规范问题（第二张图的 7 pt 文字）；没有就是 null */
  spec_issue: { code: string; role: string; text_prefix: string } | null
}

export interface TutorialMetadata {
  schema: number
  tutorial_version: number
  project_name: string
  document_name: string
  /** 打开教程画布时**必须**用它做 documentId：重置只清这一格自动保存（T-106） */
  document_id: string
  expected_stems: string[]
  editable_role_preferences: string[]
  panels: TutorialPanelMeta[]
}

export interface TutorialStatus {
  available: boolean
  /** 资源坏了时的静态验证结论（技术描述，界面只说「重新安装」） */
  problems: string[]
  tutorial_version?: number
  metadata?: TutorialMetadata
  copy?: {
    exists: boolean
    complete: boolean
    missing: string[]
    registry_ok: boolean
    /**
     * 副本里用户另存的画布名（不含教程画布本身）；重置会一并删掉。`null` = 清点不全（遍历 / stat 出错），
     * 老后端没有这个字段——两者都是「不知道」，不是「没有」
     */
    layouts?: string[] | null
  }
  project?: { open: boolean; id: string | null }
}

export interface TutorialOpenResult {
  project: ProjectStatus
  tutorial: TutorialMetadata
  reset: boolean
  created?: boolean
  repaired?: string[]
  cleared?: string[]
}

/** 教程资源可不可用、副本在不在。只读；不复制、不打开。 */
export const fetchTutorialStatus = () => jsonFetch<TutorialStatus>('/api/tutorial')

/** 确保可写副本（缺的补上）→ 后端 `open_project()` → 状态 + 元数据。不执行脚本。 */
export const openTutorialApi = (opts: { default?: boolean } = {}) =>
  jsonFetch<TutorialOpenResult>('/api/tutorial/open', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(opts),
  })

/** 「重新开始教程」：原子换成干净副本，只清教程自己的自动保存与写回基线。锁住时 409 `tutorial_locked`。
 * `expected_layouts` = 确认框里列给用户看的另存排版清单（后端原样的 `copy.layouts`）；后端持锁后重核，
 * 确认之后又变了就 409 `tutorial_layouts_changed`、什么都不动。 */
export const resetTutorialApi = (opts: { default?: boolean; expected_layouts?: string[] } = {}) =>
  jsonFetch<TutorialOpenResult>('/api/tutorial/reset', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(opts),
  })

export interface DirEntry {
  /** 后端给的显示名。常用起点（`shortcuts`）里它只是老前端的回退——界面按 `id` 翻译 */
  name: string
  path: string
  /** 常用起点的稳定身份（`_browse_shortcuts` 的闭集）；盘符与子目录没有。老后端不给 */
  id?: ShortcutId
}

/** 与 `app._browse_shortcuts` 严格同源的闭集（`tests/test_ui_terminology.py` 两侧对拍） */
export type ShortcutId = 'home' | 'desktop' | 'documents' | 'downloads'

export interface BrowseResult {
  path: string
  parent: string | null
  dirs: DirEntry[]
  /** Windows 的盘符（此电脑那一层）；POSIX 上只有 `/` */
  roots: DirEntry[]
  /** 主目录 / 桌面 / 文稿 / 下载 等常用起点 */
  shortcuts: DirEntry[]
  /** 当前列的是「驱动器」那一层虚拟根 */
  is_roots: boolean
  writable?: boolean
  /** 请求带了 `has_file` 才有：该叶子名在这个目录里确是一个文件 */
  has_file?: boolean
}

/** 目录列举。`'@roots'` = 列驱动器（Windows 靠它跨到 D 盘）。 */
export const browseDirs = (path?: string, hasFile?: string) => {
  const q = [path ? `path=${encodeURIComponent(path)}` : '', hasFile ? `has_file=${encodeURIComponent(hasFile)}` : '']
    .filter(Boolean)
    .join('&')
  return jsonFetch<BrowseResult>(`/api/projects/browse${q ? `?${q}` : ''}`)
}

export const patchProjectSettings = (
  patch: {
    export_dir?: string
    backup_dir?: string
    allow_write_back?: boolean
    readonly_save_as_declined?: boolean
  },
  /** 显式指定项目（发起时的那个）；不给 = 此刻的项目 */
  pj?: string | null,
) =>
  jsonFetch<{ settings: ProjectStatus['settings']; export_dir: string; backup_dir: string }>(
    '/api/project/settings',
    {
      method: 'PATCH',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(patch),
    },
    pj,
  )

/**
 * 把当前项目文件夹另存为 `parent` 下的一份可写副本（后端 `engine/projectcopy`），回副本路径。
 * 打开副本是调用方的事（`useProjectStore.open`）；体量超限等失败是带 code 的 `ApiError`。
 */
export const saveProjectAs = (parent: string, pj?: string | null) =>
  jsonFetch<{
    path: string
    files: number
    bytes: number
    skipped: number
    /** 被跳过的文件（相对项目根），至多 5 个；总数看 `skipped` */
    skipped_paths?: string[]
  }>(
    '/api/project/save-as',
    {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ parent }),
    },
    pj,
  )

/**
 * 图片 URL 一律带 `m=<mtime>`：/api/render 的响应是长缓存，URL 不变浏览器就吃
 * 本地缓存、请求根本到不了服务端。mtime 来自 /api/panels，「写回原始文件」后会变，
 * 跨会话也稳定（比自增计数器语义更准）。
 */
const stamp = (mtime?: number) => (mtime ? `&m=${mtime}` : '')

export const renderUrl = (
  id: string, bucket: number, mtime?: number, pj: string | null = currentProjectId(),
  background: 'white' | 'transparent' = 'white',
) => apiUrlFor(
  `/api/render?id=${encodeURIComponent(id)}&w=${Math.ceil(bucket)}${stamp(mtime)}${background === 'transparent' ? '&transparent=1' : ''}`, pj,
)

export const fileUrl = (id: string, mtime?: number, pj: string | null = currentProjectId()) =>
  apiUrlFor(`/api/file?id=${encodeURIComponent(id)}${stamp(mtime)}`, pj)

/** materialized cache 里的预览 SVG（runtime 面板重开时的首帧占位）。
 * `nonce` 是重跑后的换代计数（runtimeAssetStore.previewNonce）：同一 URL
 * 的 <img> 不会自己重取，重新运行刷新了 cache 之后靠它换 src。 */
export const runtimePreviewUrl = (id: string, nonce?: number, pj: string | null = currentProjectId()) =>
  apiUrlFor(`/api/runtime/preview?id=${encodeURIComponent(id)}${nonce ? `&t=${nonce}` : ''}`, pj)

/**
 * **这个文档状态**的 runtime 预览（QA-WIN-21）。`runtimePreviewUrl` 给的是后端「最近一次渲染」的
 * 预览——撤销回一个前端自己已画过的变体时不会再发渲染请求，「最近一次」停在撤销前，
 * 重开文档 / 导出预览读它就是旧图。这里带着面板此刻的 overrides 去问：
 * `exact` = 后端有按这组 overrides 画的那一份；`false` = 只有别的状态的图，调用方必须标「近似预览」。
 * cache 不存在（404）回 `null`（占位语义，同 GET 版）；别的失败抛出。
 */
export async function fetchRuntimePreviewForState(
  id: string,
  patches: unknown[],
  signal?: AbortSignal,
  pj: string | null = currentProjectId(),
): Promise<{ blob: Blob; exact: boolean } | null> {
  const payload = JSON.stringify({ id, patches })
  return readPreview(async (requestSignal, send) => {
    const res = await send(apiUrlFor('/api/runtime/preview', pj), withProjectFor({
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: payload,
      signal: requestSignal,
    }, pj))
    if (res.status === 404) return null
    if (!res.ok) throw new Error(`runtime preview ${res.status}`)
    return { blob: await res.blob(), exact: res.headers.get('X-Tavotto-Preview-Exact') === '1' }
  }, signal)
}

/**
 * 浏览器 `<img>` 在所有桌面壳里都解得开的位图扩展名（小写、不带点）。**这是浏览器的
 * 能力清单，不是素材清单**：素材边界的唯一出处是后端 `engine/project_refresh.IMG_EXT`，
 * 那里多出来的格式（TIFF：Chromium / WebView2 不认）不在这张表里，就走下面的分档渲染
 * ——判据写成允许清单，新加一种素材格式时默认落在「后端转 PNG」这条安全的路上。
 */
const BROWSER_RASTER_EXTS = new Set(['png', 'jpg', 'jpeg'])

/** 面板 id 的扩展名（小写、不带点；没有就是空串） */
export const extOf = (id: string): string => {
  const name = id.split(/[\\/]/).pop() ?? id
  const dot = name.lastIndexOf('.')
  return dot > 0 ? name.slice(dot + 1).toLowerCase() : ''
}

/**
 * 位图走原文件、矢量走分档渲染、runtime 走 materialized cache 预览，
 * 未知形态**不给地址**（fail closed：绝不把不认识的 id 猜成文件路径）。
 * 浏览器解不开的位图（TIFF）也走分档渲染：`/api/file` 回的是原字节，Chromium
 * 系的 WebView 画不出来（issue #534）。
 * runtime 分支的 `mtime` 参数承载的是预览换代计数（重跑后换 src 用），
 * 不是文件 mtime——runtime 素材没有文件。
 */
export const panelSrc = (
  id: string,
  kind: string,
  bucket: number,
  mtime?: number,
  pj: string | null = currentProjectId(),
): string | null => {
  if (kind === 'raster') {
    const ext = extOf(id)
    if (!BROWSER_RASTER_EXTS.has(ext)) return renderUrl(id, bucket, mtime, pj, 'transparent')
    // 显示时可能要后端解码（`rasterio.needs_color_preview`）：CMYK JPEG 两个画布引擎呈色不同；带 eXIf
    // 方向的 PNG 不是每个 WebKit 都摆正。后端判定不需要时回原字节，下载仍取 `fileUrl` 的原件。
    return fileUrl(id, mtime, pj) + '&display=1'
  }
  if (kind === 'svg') return fileUrl(id, mtime, pj)
  if (kind === 'pdf') return renderUrl(id, bucket, mtime, pj, 'transparent')
  if (kind === 'runtime') return runtimePreviewUrl(id, mtime, pj)
  return null
}

/* ----------------------------- 布局存取 ----------------------------------- */

export const fetchLayoutNames = () =>
  jsonFetch<{ layouts: string[] }>('/api/layouts').then((r) => r.layouts)

/**
 * 同一份清单 + 每份的修改时间（epoch 秒；后端加字段，老后端没有 = 空表、界面不写日期）。
 * 只给「打开」列表的元信息用；顺序仍是 `layouts` 的（新的在前）。
 */
export const fetchLayoutList = () =>
  jsonFetch<{ layouts: string[]; modified?: Record<string, number>; document_dir?: unknown }>('/api/layouts').then((r) => ({
    names: r.layouts,
    modified: r.modified ?? {},
    ...(typeof r.document_dir === 'string' ? { documentDir: r.document_dir } : {}),
  }))

/** 读到的一份画布文件：`revision` 来自响应头，是后续覆盖它的基线 */
export interface FetchedLayout {
  doc: unknown
  revision: string | null
  /**
   * 开着项目时：⌘S 会把这份写回到哪（相对项目根，`tavottofile/<名>.json`，ADR 0096）。
   * 后端按 `project_layout_dir()` 算好交过来，界面不自己拼。没开项目 = null。
   */
  file: string | null
}

export async function fetchLayout(name: string, pj?: string | null): Promise<FetchedLayout> {
  const path = `/api/layouts/${encodeURIComponent(name)}`
  const claim = projectClaim(pj)
  const res = pj === undefined ? await fetch(apiUrl(path), withProject())
    : await fetch(apiUrlFor(path, pj), withProjectFor(undefined, pj))
  if (!res.ok) {
    let body: Record<string, unknown> = {}
    try {
      body = (await res.json()) as Record<string, unknown>
    } catch {
      /* 非 JSON 错误体，保留状态码 */
    }
    noteProjectGone(res.status, body, claim)
    throw new ApiError(typeof body?.error === 'string' ? body.error : `HTTP ${res.status}`, res.status, body)
  }
  const file = res.headers.get('X-Tavotto-Layout-File')
  return {
    doc: await res.json(),
    revision: res.headers.get('X-Tavotto-Revision'),
    file: file ? decodeURIComponent(file) : null,
  }
}

/**
 * 「把 Agent 的改动并进来」（ADR 0208 §五、ADR 0212 第 5 期）：拿这份排版绑定的基线问后端，基线之后是不是**只有** Agent 写过，
 * 写了什么（新加 / 改前改后 / 删前 / 顺序 / 布局组）。后端判据在 `engine/layoutannotate.agent_additions`（全部来自插件写入时
 * 留的撤销副本）。读失败一律当「没有」——照旧走覆盖 / 另存，不因为这一问把保存流程卡住。
 */
export interface AgentCanvasDiff {
  id: string
  added: CanvasObject[]
  changed: { before: CanvasObject; after: CanvasObject }[]
  deleted: CanvasObject[]
  base_order: string[]
  order: string[]
  reordered: boolean
  layout_groups?: { before: LayoutGroup[] | null; after: LayoutGroup[] | null }
  /** 画布级样式变量也被 Agent 改了（`set_tokens`，ADR 0223 §五）：改前 / 改后（没有 = 缺省） */
  style_tokens?: { before: StyleTokens | null | undefined; after: StyleTokens | null | undefined }
  /** 插件配色写色的登记（`colorKeys.owned` / 画布的 `paletteOwned`）改前改后 */
  color_owned?: { before: ColorKeyOwned[]; after: ColorKeyOwned[] }
  palette_owned?: { before: ColorKeyOwned[] | null; after: ColorKeyOwned[] | null }
}

export interface AgentAdditions {
  available: boolean
  revision?: string
  count?: number
  canvases?: AgentCanvasDiff[]
}

export async function fetchAgentAdditions(name: string, baseRevision: string): Promise<AgentAdditions> {
  try {
    const res = await fetch(
      apiUrl(
        `/api/layouts/${encodeURIComponent(name)}/agent-additions?base_revision=${encodeURIComponent(baseRevision)}`,
      ),
      withProject(),
    )
    if (!res.ok) return { available: false }
    const body = (await res.json()) as AgentAdditions
    return body && body.available === true ? body : { available: false }
  } catch {
    return { available: false }
  }
}

export interface SavedLayout {
  project_file?: ProjectFileResult
  chart_sources?: ChartSourceReceipt[]
  /** Complete verified snapshot map for candidate panel object IDs; absent means old backend. */
  figure_snapshots?: Record<string, FigureSnapshot>
  ok: boolean
  revision: string | null
  /** 落盘的文件名（去掉 `.json`，经后端净化）；旧后端不给 */
  name?: string
  /** 开着项目时：相对项目根的路径 `tavottofile/<名>.json` */
  file?: string
}

/**
 * 「另存为」。`baseRevision` = 本窗口最后一次**读到或写成功**的那一份画布
 * 文件的内容 hash；`REVISION_ABSENT` = 「我没读到过这个名字下的任何内容」。
 *
 * 与 `putAutosave` 是同一条判据的同一个哨兵（后端 `_revision_conflict` 只有
 * 一份）。少了它，两个窗口对同名画布各另存一次，后写的整份盖掉先写的，
 * **而两边都收到 200**。
 *
 * `target: 'project'` = ⌘S 写回项目里绑定的那份（ADR 0096）：后端要求此刻开着项目，
 * 不退回数据目录（`no_project`）；另存为不带它，行为不变。
 */
export const saveLayout = (
  name: string,
  doc: FigureDocument | ProjectDocument,
  baseRevision?: string,
  opts?: { target?: 'project'; pj?: string | null; workingDocId?: string; bindingIntent?: number },
) => {
  const params = new URLSearchParams()
  if (baseRevision !== undefined) params.set('base_revision', baseRevision)
  if (opts?.target) params.set('target', opts.target)
  if (opts?.workingDocId !== undefined) params.set('working_doc_id', opts.workingDocId)
  if (opts?.bindingIntent !== undefined) params.set('binding_intent', String(opts.bindingIntent))
  const qs = params.toString()
  return jsonFetch<SavedLayout>(
    `/api/layouts/${encodeURIComponent(name)}` + (qs ? `?${qs}` : ''),
    {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(doc),
    },
    opts?.pj,
  ).then(normalizeProjectFileResult)
}

/* --------------------------- 文档自动保存（磁盘） ---------------------------- */
/** 文档主体的可靠落盘（后端原子写）；localStorage 只留索引与崩溃兜底副本 */

/**
 * 磁盘上那一份文档的结构化摘要（后端 `document_summary`）。
 * 冲突面板拿它回答「磁盘上现在是什么」——**不做文本 diff**，一份布局 JSON
 * 里全是坐标，逐行 diff 对用户没有意义。
 *
 * `updatedAt` 与 `mtime` 是两个维度，都在：前者是文档自报的编辑时刻（外部
 * 工具改完可能一动不动），后者是文件系统记的写入时刻。
 */
export interface DiskDocumentSummary {
  schema: number | null
  canvases: number
  objects: number
  updatedAt: number | null
  mtime: number
  name: string | null
  revision: string | null
}

/** 修订号基线的哨兵：**我认为磁盘上还没有这份文件**。见下面 putAutosave。 */
export const REVISION_ABSENT = 'absent'

/**
 * 正文落盘的回包。`metadata` 是**正文之外**那份「下次自动恢复信息」（归属 / 上次开着的）的结局：
 * `ok` = 已记；`failed` = 正文写成了、元数据没记上（`revision` 仍是正文的真实 revision，不要因此重试正文）；
 * `owner_unknown` = 这次请求的项目身份已失效，归属没记。旧后端不发 = `undefined`（不知道，不当 `ok`）。
 */
export interface PutAutosaveResult {
  /** Source IDs whose edited document was saved without a verified export pair. */
  svg_snapshot_warnings?: string[]
  /** 带了 `project_write` 且后端开着开关时：这次写进项目的结局 */
  project_layout?: ProjectLayoutResult
  project_file?: ProjectFileResult
  chart_sources?: ChartSourceReceipt[]
  /** Complete verified snapshot map for candidate panel object IDs; absent means old backend. */
  figure_snapshots?: Record<string, FigureSnapshot>
  ok: boolean
  saved_at: number
  revision: string | null
  metadata?: 'ok' | 'failed' | 'owner_unknown'
}

/**
 * `base` = 本标签页最后一次成功落盘时的 updatedAt（跨标签页乐观并发基线）。
 * `baseRevision` = 本标签页最后一次**读到或写成功**的那一份的内容 hash
 * （外部修改基线）。两者的区别不是精度而是**能看见什么**：编辑器外的工具
 * 改完 `tavottofile/*.json` 往往一个字节的 updatedAt 都不动，那种改动只有
 * 内容 hash 看得见。后端带了 `base_revision` 就以它为准。
 *
 * `baseRevision` 传 `REVISION_ABSENT` = 「我读过，磁盘上没有这份文件」。
 * 少了这个哨兵，判据就只钉住了一条边：两个标签页同时新建同一份文档时
 * 双方都没有 hash 可带，后写的那个会把先写的那份整份盖掉。
 */
export const putAutosave = (
  docId: string,
  doc: ProjectDocument,
  base?: number,
  baseRevision?: string,
  pj?: string | null,
  opts?: { projectFileEdit: ProjectFileEdit; projectFileRecovery?: ProjectFileRecovery },
  projectWrite?: ProjectWriteSpec,
) => {
  const q = new URLSearchParams()
  if (projectWrite) q.set('project_write', JSON.stringify({ name: projectWrite.name ?? null, base: projectWrite.base ?? null }))
  if (base !== undefined) q.set('base', String(base))
  if (baseRevision !== undefined) q.set('base_revision', baseRevision)
  if (opts) q.set('project_file_edit', JSON.stringify(opts.projectFileEdit))
  if (opts?.projectFileRecovery) q.set('project_file_recovery', JSON.stringify(opts.projectFileRecovery))
  const qs = q.toString()
  return jsonFetch<PutAutosaveResult>(
    `/api/autosave/${encodeURIComponent(docId)}${qs ? `?${qs}` : ''}`,
    {
      method: 'PUT',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(doc),
    },
    pj,
  ).then(value => {
    normalizeProjectFileResult(value)
    if (value.project_file?.state === 'accepted' && value.project_file.edit.autosave_revision !== value.revision) {
      value.project_file = { state: 'unavailable' }
    }
    return value
  })
}

function normalizeProjectFileResult<T extends { project_file?: ProjectFileResult }>(value: T): T {
  if (value.project_file !== undefined) value.project_file = validProjectFileResult(value.project_file)
  return value
}

function validProjectFileResult(value: unknown): ProjectFileResult {
  if (!value || typeof value !== 'object') return { state: 'unavailable' }
  const result = value as ProjectFileResult
  if ((result.state === 'bound' || result.state === 'accepted') && validProjectFileView(result)) return result
  if (result.state === 'superseded' || result.state === 'unconfirmed' || result.state === 'unavailable' || result.state === 'skipped') return result
  return { state: 'unavailable' }
}

/**
 * 元信息等待的上限：与后端文档锁的等锁上限（30 s）同量级。上限只为宿主忽略 abort 时也释放保存链；
 * 不能短到把「还在浏览器连接池里排队」当成失败——每主机 6 条连接被一阵并发请求占满时，
 * 5 s 就中止的读会回到队尾、反复超时，而同一时刻没有上限的正文 PUT 照样能等到（#2450 Windows e2e）。
 */
const PROJECT_FILE_TIMEOUT_MS = 30_000

/** 包括读取响应体在内。宿主忽略 abort 时也要释放等待者，正文写入 API 不走这里。 */
async function projectFileRequest<T>(
  request: (signal: AbortSignal) => Promise<T>,
  { owner, ms = PROJECT_FILE_TIMEOUT_MS, timeout }: { owner?: AbortSignal; ms?: number; timeout?: Error } = {},
): Promise<T> {
  if (owner?.aborted) throw owner.reason ?? new DOMException('Aborted', 'AbortError')
  if (ms <= 0) throw timeout ?? new Error('project_file_timeout')
  const controller = new AbortController()
  let timer: ReturnType<typeof setTimeout> | undefined
  let cancel!: () => void
  const stopped = new Promise<never>((_resolve, reject) => {
    const stop = (reason: unknown) => {
      reject(reason)
      controller.abort()
    }
    cancel = () => stop(owner?.reason ?? new DOMException('Aborted', 'AbortError'))
    owner?.addEventListener('abort', cancel, { once: true })
    timer = setTimeout(() => stop(timeout ?? new Error('project_file_timeout')), ms)
  })
  try {
    return await Promise.race([request(controller.signal), stopped])
  } finally {
    clearTimeout(timer)
    owner?.removeEventListener('abort', cancel)
  }
}

const PREVIEW_READ_TIMEOUT = new Error('preview_read_timeout')

// 限定于读已有图源和缓存。两次尝试共用项目读取的 30 s，不能在此重跑脚本或重发写入。
// HTTP 失败从收到响应头就终止补读资格，即使随后错误正文卡住。
async function readPreview<T>(
  read: (signal: AbortSignal, send: typeof fetch) => Promise<T>,
  owner?: AbortSignal,
): Promise<T> {
  const session = captureProjectEpoch(() => recovery)
  const deadline = performance.now() + PROJECT_FILE_TIMEOUT_MS
  let retryable = false
  const send: typeof fetch = async (url, init) => {
    // 等能力协商等异步前提时，项目可能已换代。过期读取连第一次请求也不发。
    if (init?.signal?.aborted || !session.still()) throw new DOMException('Aborted', 'AbortError')
    retryable = true
    const response = await fetch(url, init)
    retryable = response.ok
    return response
  }
  const attempt = (ms: number) => projectFileRequest(signal => read(signal, send), { owner, ms, timeout: PREVIEW_READ_TIMEOUT })
  try {
    return await attempt(PROJECT_FILE_TIMEOUT_MS / 2)
  } catch (err) {
    if (!retryable || owner?.aborted || !session.still() || recovery.fired
      || (err !== PREVIEW_READ_TIMEOUT && !isConnectFailure(err))) throw err
    return attempt(deadline - performance.now())
  }
}

// 清单和恢复证据同样可能卡在连接池或响应体。只限定这一批只读请求；
// 请求与 JSON 读取共用同一时限，过期回复不能触发 no_project。
async function projectMetadata<T>(url: string, pj = currentProjectId()): Promise<T> {
  const read = (signal: AbortSignal) => jsonFetch<T>(url, { signal }, pj)
  const startup = recovery.startup
  const path = url.split('?')[0]
  if (!startup || !pj || pj !== currentProjectId() || startup.started.has(path) || performance.now() >= startup.until) {
    return projectFileRequest(read)
  }
  // 只在冷启动对每类清单的第一次请求留一次换连接的机会。总时限仍为 30 s。
  // 后续分页、刷新、连接池拥挤时的补问均按正常时限，不能反复退回队尾。
  startup.started.add(path)
  const owner = captureProjectEpoch(() => recovery)
  const deadline = performance.now() + PROJECT_FILE_TIMEOUT_MS
  try {
    return await readStartup(read, 2_000)
  } catch (e) {
    if (e !== STARTUP_PROBE_TIMEOUT || !owner.still() || recovery.fired) throw e
    return readStartup(read, deadline - performance.now())
  }
}

/**
 * 后端工作副本元信息；与可携的 schema 3/4 正文分离。
 * 这四个请求不触发全局项目恢复：保存协调层按文档安装代次处理错误，
 * 已过期的读/取消请求（包括同项目重新打开）没有切换窗口的权限。
 */
export async function fetchProjectFile(documentId: string, pj: string): Promise<ProjectFileRead> {
  try {
    const value = await projectFileRequest(signal => jsonFetch<ProjectFileRead>(
      `/api/layout-session/project-file/${encodeURIComponent(documentId)}`, { signal }, pj, false,
    ))
    if (validProjectFileView(value)) return value
    // A structureless reply (old backend / proxy / catch-all 200) means the
    // endpoint is absent, not that the binding is momentarily unreadable:
    // blocking saves there loses user edits. A body that *claims* the
    // contract (has `status`/`version`) but cannot be understood — a future
    // version or a malformed view — still fails closed.
    const record = value && typeof value === 'object' ? (value as Record<string, unknown>) : null
    if (record?.status === 'unavailable') return { version: 1, status: 'unavailable' }
    if (record?.status !== undefined || record?.version !== undefined) {
      return { version: 1, status: 'unavailable' }
    }
    return { status: 'unsupported' }
  } catch (error) {
    if (error instanceof ApiError && (error.status === 404 || error.status === 405)) return { status: 'unsupported' }
    throw error
  }
}

function validProjectFileView(value: unknown): value is ProjectFileView {
  if (!value || typeof value !== 'object') return false
  const view = value as ProjectFileView
  const axis = (v: unknown): boolean => v === null || !!v && typeof v === 'object'
    && typeof (v as Exclude<ProjectFileAxis, null>).editor_id === 'string'
    && Number.isSafeInteger((v as Exclude<ProjectFileAxis, null>).sequence)
    && (v as Exclude<ProjectFileAxis, null>).sequence > 0
  return view.version === 1 && view.status === 'ok' && Number.isSafeInteger(view.intent_sequence)
    && view.intent_sequence >= 0 && !!view.edit && typeof view.edit.known === 'boolean'
    && (view.edit.autosave_revision === null || typeof view.edit.autosave_revision === 'string') && axis(view.edit.axis)
    && (view.binding === null || !!view.binding && Number.isSafeInteger(view.binding.sequence) && view.binding.sequence > 0
      && typeof view.binding.name === 'string' && typeof view.binding.file === 'string'
      && (view.binding.revision === null || typeof view.binding.revision === 'string') && typeof view.binding.dirty === 'boolean')
}

export async function reserveProjectFile(documentId: string, pj: string, body: {
  name: string; autosave_revision: string | null; axis: ProjectFileAxis; expected_binding_sequence: number | null
}): Promise<ProjectFileReservation> {
  try {
    return await projectFileRequest(signal => jsonFetch<ProjectFileReservation>(`/api/layout-session/project-file/${encodeURIComponent(documentId)}/reserve`, {
      method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body), signal,
    }, pj, false))
  } catch (error) {
    if (error instanceof ApiError && error.status === 404) return { state: 'unsupported' }
    throw error
  }
}

export const confirmProjectFile = (documentId: string, pj: string, body: {
  name: string; intent_sequence: number; revision: string
}) => projectFileRequest(signal => jsonFetch<ProjectFileResult>(
  `/api/layout-session/project-file/${encodeURIComponent(documentId)}/confirm`,
  { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body), signal }, pj, false,
)).then(validProjectFileResult)

export const cancelProjectFile = (documentId: string, pj: string, sequence: number) =>
  projectFileRequest(signal => jsonFetch<{ state: 'cancelled' | 'superseded' }>(
    `/api/layout-session/project-file/${encodeURIComponent(documentId)}/intent/${sequence}`, { method: 'DELETE', signal }, pj, false,
  ))

/** 读到的一份自动保存：`revision` 来自响应头，是后续写入的基线 */
export interface FetchedAutosave {
  doc: unknown
  revision: string | null
}

/** 404（没存过）返回 null；其余错误抛出。`pj` 见 putAutosave。 */
export async function fetchAutosave(
  docId: string,
  pj?: string | null,
): Promise<FetchedAutosave | null> {
  const path = `/api/autosave/${encodeURIComponent(docId)}`
  const claim = projectClaim(pj)
  const res =
    pj === undefined
      ? await fetch(apiUrl(path), withProject())
      : await fetch(apiUrlFor(path, pj), withProjectFor(undefined, pj))
  if (res.status === 404) return null
  if (!res.ok) {
    noteProjectGone(res.status, await errorBody(res), claim)
    throw new Error(`HTTP ${res.status}`)
  }
  return { doc: await res.json(), revision: res.headers.get('X-Tavotto-Revision') }
}

/**
 * `probeAutosave` 的结局。**四种互不相同**，调用方不许折成「有 / 没有」：
 * - `found`：读到了（`revision` 来自响应头，拿不到是 null）；
 * - `missing`：成功查询后后端明确回 404 = 这个槽位没有这份文件；
 * - `unavailable`：网络 / 超时 / 5xx / 401 / 403 / 项目已关——**不知道**有没有，不是 `missing`；
 * - `invalid`：后端读到了文件但认为它不能用（400，如 `non_finite_on_disk`）；`code` 是后端给的稳定码。
 */
export type AutosaveProbe =
  | { kind: 'found'; doc: unknown; revision: string | null }
  | { kind: 'missing' }
  | { kind: 'unavailable'; status: number | null }
  | { kind: 'invalid'; code: string | null }

/**
 * 纯读：问后端这个槽位里有什么，**不抛、不记 revision、不碰任何本机状态**。恢复流程遍历候选时
 * 用它（`fetchAutosave` 把 5xx 与「没有」都折成抛 / null，且 400 的原因丢了）。`pj` 见 putAutosave。
 */
export async function probeAutosave(docId: string, pj?: string | null, owner?: AbortSignal): Promise<AutosaveProbe> {
  const path = `/api/autosave/${encodeURIComponent(docId)}`
  try {
    return await projectFileRequest<AutosaveProbe>(async signal => {
      const claim = projectClaim(pj, signal)
      const res = pj === undefined
        ? await fetch(apiUrl(path), withProject({ signal }))
        : await fetch(apiUrlFor(path, pj), withProjectFor({ signal }, pj))
      if (res.status === 404) return { kind: 'missing' }
      if (!res.ok) {
        const body = await errorBody(res)
        noteProjectGone(res.status, body, claim)
        if (res.status === 400 || res.status === 422) {
          return { kind: 'invalid', code: typeof body.code === 'string' ? body.code : null }
        }
        return { kind: 'unavailable', status: res.status }
      }
      try {
        return { kind: 'found', doc: await res.json(), revision: res.headers.get('X-Tavotto-Revision') }
      } catch {
        // 响应体中途断开也不代表磁盘文件已损坏。真坏的文件由后端返回 400。
        return { kind: 'unavailable', status: res.status }
      }
    }, { owner })
  } catch {
    return { kind: 'unavailable', status: null }
  }
}

/** 磁盘那一份的摘要；没有这份文件返回 null */
export const fetchAutosaveSummary = (docId: string, pj?: string | null) =>
  jsonFetch<DiskDocumentSummary>(
    `/api/autosave/${encodeURIComponent(docId)}/summary`,
    undefined,
    pj,
  ).catch(() => null)

export const deleteAutosave = (docId: string) =>
  jsonFetch<{ ok: boolean }>(`/api/autosave/${encodeURIComponent(docId)}`, {
    method: 'DELETE',
  })

/* --------------------- 会话状态以后端为准（#715 PR-B） --------------------- */
/**
 * 「这个项目上次开着哪份排版」存在数据目录（后端 `engine/layoutsession.py`），不再只存
 * localStorage：桌面版换了端口 = 换了 origin = 一份空的 localStorage。项目按 pj 认，
 * 没开项目是单独一组。
 */
export interface LayoutSessionLast {
  doc_id: string
  name: string
  at: number
}

/**
 * 读回来的指针（last / prev / pending）：多带一个 `revision`——后端记下这条指针时槽位正文的内容 hash。
 * 恢复时拿它对照探测到的正文：对不上说明指针之后正文又被改过（或换成了别的文件），不当成同一份。
 * 三种取值**不许合并**：字符串 = 那一版正文的 hash；`null` = 新后端明说「校验那一刻槽位不存在 / 读不出」；
 * `undefined`（字段缺席）= 旧后端不发，不知道，不拿来比也不当「预期不存在」。
 */
export interface SessionPointer extends LayoutSessionLast {
  revision?: string | null
}

/** 后端会话文件的读取状况：`ok` 正常、`missing` 首次空状态、`degraded` 读不了 / 坏了 / 未来格式、`recovered` 从备份回退 */
export type SessionIndexStatus = 'ok' | 'missing' | 'degraded' | 'recovered'

/**
 * 读后端「上次开着的排版」的结果。**三种结局不许折叠**（任务书 4.1）：
 * - `ok`：后端有这组端点。`last` 是**可恢复**的那条（durable），`prev` 是上一条 durable，`pending` 是
 *   最新的打开意图（槽位还没有有效正文）；`index` 是会话文件自己的读取状况；
 * - `unsupported`：404 = 没有这组端点（旧后端 / playground / 嵌入画布），沿用受约束的兼容分支；
 * - `unavailable`：网络 / 超时 / 5xx / 401 / 403——**不是** 404，不许当旧端点放行。
 */
export type OpenIntent =
  | { version: 1; status: 'ok'; sequence: number; snapshot: string; latest: { doc_id: string; pointer: 'last' | 'pending' } | null }
  | { version: 1; status: 'stale' | 'untracked'; snapshot: string }
  | { version: 1; status: 'unavailable' }

function parseOpenIntent(raw: unknown): OpenIntent | undefined {
  if (raw === undefined) return undefined
  if (!raw || typeof raw !== 'object' || Array.isArray(raw)) return { version: 1, status: 'unavailable' }
  const r = raw as Record<string, unknown>
  const keys = (...names: string[]) => Object.keys(r).length === names.length && names.every((k) => Object.hasOwn(r, k))
  if (r.version !== 1) return { version: 1, status: 'unavailable' }
  if (r.status === 'unavailable' && keys('version', 'status')) return { version: 1, status: 'unavailable' }
  if (typeof r.snapshot !== 'string' || !r.snapshot) return { version: 1, status: 'unavailable' }
  if ((r.status === 'stale' || r.status === 'untracked') && keys('version', 'status', 'snapshot')) return { version: 1, status: r.status, snapshot: r.snapshot }
  if (r.status !== 'ok' || !keys('version', 'status', 'sequence', 'snapshot', 'latest') || !Number.isSafeInteger(r.sequence) || (r.sequence as number) < 0) return { version: 1, status: 'unavailable' }
  if (r.latest !== null) {
    if (!r.latest || typeof r.latest !== 'object' || Array.isArray(r.latest)) return { version: 1, status: 'unavailable' }
    const v = r.latest as Record<string, unknown>
    if (Object.keys(v).length !== 2 || typeof v.doc_id !== 'string' || !v.doc_id || !['last', 'pending'].includes(String(v.pointer))) return { version: 1, status: 'unavailable' }
  }
  return raw as OpenIntent
}

export type SessionFetch =
  | {
      kind: 'ok'
      open_intent?: OpenIntent
      last: SessionPointer | null
      prev: SessionPointer | null
      pending: SessionPointer | null
      index: SessionIndexStatus
    }
  | { kind: 'unsupported' }
  | { kind: 'unavailable'; status: number | null }

function parseSessionRef(v: unknown): SessionPointer | null {
  const r = v as (Partial<LayoutSessionLast> & { revision?: unknown }) | null | undefined
  if (!r || typeof r.doc_id !== 'string' || !r.doc_id) return null
  return {
    doc_id: r.doc_id,
    name: typeof r.name === 'string' ? r.name : '',
    at: Number(r.at) || 0,
    // 键在 = 新后端：字符串是 hash，其它（null / 空 / 非字符串）一律是「没有」；键不在 = 旧后端，保持缺席
    ...('revision' in r ? { revision: typeof r.revision === 'string' && r.revision ? r.revision : null } : {}),
  }
}

const INDEX_STATUSES: readonly SessionIndexStatus[] = ['ok', 'missing', 'degraded', 'recovered']

export async function fetchLayoutSessionResult(pj?: string | null, opts?: { includeOpenIntent: true }): Promise<SessionFetch> {
  try {
    const body = await projectMetadata<Record<string, unknown>>(`/api/layout-session${opts?.includeOpenIntent ? '?include_open_intent=1' : ''}`, pj)
    const index = INDEX_STATUSES.find((s) => s === body?.index) ?? 'ok'
    return {
      kind: 'ok',
      ...(opts?.includeOpenIntent && body?.open_intent !== undefined ? { open_intent: parseOpenIntent(body.open_intent) } : {}),
      last: parseSessionRef(body?.last),
      prev: parseSessionRef(body?.prev),
      pending: parseSessionRef(body?.pending),
      index,
    }
  } catch (e) {
    if (e instanceof ApiError) {
      // A backend that does not implement this namespace answers 404/405. That is
      // "unsupported", never a transient outage.
      if (e.status === 404 || e.status === 405) return { kind: 'unsupported' }
      return { kind: 'unavailable', status: e.status }
    }
    return { kind: 'unavailable', status: null }
  }
}

/**
 * 旧形状的薄适配：`{ last }` = 后端有这组端点；`undefined` = 没有 / 不可达。
 * **新代码不用**——它把「不可用」与「旧后端」折成了一个值（`fetchLayoutSessionResult` 分开）。
 */
export async function fetchLayoutSession(
  pj?: string | null,
): Promise<{ last: LayoutSessionLast | null } | undefined> {
  const r = await fetchLayoutSessionResult(pj)
  return r.kind === 'ok' ? { last: r.last } : undefined
}

/**
 * 回包的 `state`：`durable` = 这条已是可恢复的「上次开着的」；`pending` = 后端只记下了打开意图
 * （槽位还没有有效正文），`last` 仍是原来那条 durable（可能是 null）。旧后端不发 = `undefined`。
 */
export interface PutLayoutSessionLastResult {
  ok: boolean
  last: LayoutSessionLast | null
  state?: 'durable' | 'pending' | 'superseded' | 'unconfirmed'
  pending?: LayoutSessionLast | null
}

export const putLayoutSessionLast = (ref: { doc_id: string; name: string; repair?: true }, pj?: string | null) =>
  jsonFetch<PutLayoutSessionLastResult>(
    '/api/layout-session/last',
    { method: 'PUT', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(ref) },
    pj,
  )

/**
 * 后端对「这份排版是不是当前项目的」的证据（#715 验收 P1 / #773）。
 * - `owner`：`this` / `other` / `unknown`；
 * - `evidence`：`owners` = 槽位归属记录（定论）；`versions` = 当前项目有它的时间线节点；`assets` = 它的面板
 *   素材全在当前项目里（**同名相对路径，不是归属转移的证明**）；`null` = 没有证据；
 * - `verified`：`owners` 证据且归属记录与槽位正文的 revision 一致（或旧记录）。**只有它为真，
 *   本机索引的「确知属于别的项目」才可以被纠正**；旧后端不发 = false；
 * - `revision`：后端下这个结论时槽位正文的内容 hash。字符串 = 那一版；`null` = 新后端明说「下结论时没有槽位 / 读不出」；
 *   `undefined`（键缺席）= 旧后端不发，不知道。结论只对**那一版**正文成立：别的项目随后可能用同一个 doc id
 *   存了新的一版，所以接受它的人要把 `revision` 与自己读到的正文对上；键缺席时没有东西可绑。
 */
export interface OwnerEvidence {
  owner: 'this' | 'other' | 'unknown'
  evidence: 'owners' | 'versions' | 'assets' | null
  verified: boolean
  revision?: string | null
}

/**
 * 读归属证据。`'unsupported'` = 后端没有这个端点（404：旧后端 / playground）；`'unavailable'` = 此刻问不到
 * （网络 / 超时 / 5xx / 401 / 403）。两者不许互相折叠。
 */
export async function fetchLayoutOwnerEvidence(
  docId: string,
  pj?: string | null,
): Promise<OwnerEvidence | 'unsupported' | 'unavailable'> {
  try {
    const body = await projectMetadata<{ owner?: unknown; evidence?: unknown; verified?: unknown; revision?: unknown }>(
      `/api/layout-session/owner?doc_id=${encodeURIComponent(docId)}`,
      pj,
    )
    const owner = body?.owner === 'this' || body?.owner === 'other' ? body.owner : 'unknown'
    const evidence =
      body?.evidence === 'owners' || body?.evidence === 'versions' || body?.evidence === 'assets'
        ? body.evidence
        : null
    return {
      owner,
      evidence,
      verified: body?.verified === true && evidence === 'owners',
      ...(body && 'revision' in body
        ? { revision: typeof body.revision === 'string' && body.revision ? body.revision : null }
        : {}),
    }
  } catch (e) {
    return e instanceof ApiError && (e.status === 404 || e.status === 405) ? 'unsupported' : 'unavailable'
  }
}

/**
 * 旧形状的薄适配：`'this' | 'other' | 'unknown'`；`undefined` = 没有这个端点；`null` = 此刻问不到。
 * **新代码不用**——它丢了证据等级（owners / versions / assets 不能当同一个布尔值）。
 */
export async function fetchLayoutOwner(
  docId: string,
  pj?: string | null,
): Promise<'this' | 'other' | 'unknown' | null | undefined> {
  const r = await fetchLayoutOwnerEvidence(docId, pj)
  if (r === 'unsupported') return undefined
  if (r === 'unavailable') return null
  return r.owner
}

/**
 * 找回候选（`GET /api/layout-session/candidates`，只读）：一行 = 一份真实存在的自动保存槽位。
 * 后端不回路径，也不为它运行任何脚本；`sketch` 是结构化草图（页面 + 最多 40 个对象，不带 overrides / 脚本），
 * 拿不到就没有——前端不编缩略图。
 */
export interface RecoveryCandidateItem {
  doc_id: string
  name: string
  updatedAt: number | null
  mtime: number
  /** 正文的内容 hash；确认恢复时用它核对「预览之后有没有被改过」 */
  revision: string | null
  schema: number | null
  /** `ok` 可恢复；`invalid` 读不了 / 校验不过；`too_new` 来自更新的 Tavotto；`too_large` 太大没读；`chart_source_mismatch` 图表附件缺损 */
  status: 'ok' | 'invalid' | 'too_new' | 'too_large' | 'chart_source_mismatch'
  canvases: number
  objects: number
  owner: 'this' | 'unknown'
  evidence: 'owners' | 'versions' | 'assets' | null
  sketch?: { page: ThumbPage; objects: ThumbObject[] }
  /** `runtime:<脚本>#<figure>` 面板拆出来的脚本相对名与 figure 名（最多 5 个）：只用来解释这是哪份 */
  runtime?: { script: string; figure: string }[]
  /** 面板素材的相对名（最多 5 个） */
  panels?: string[]
}

export interface RecoveryCandidatePage {
  items: RecoveryCandidateItem[]
  next_cursor: string | null
  /** 后端这次扫描碰到了自己的上限：`next_cursor` 为 null **不代表**已经列全。旧后端不发 = false */
  truncated: boolean
  index: SessionIndexStatus
}

const CANDIDATE_STATUSES = ['ok', 'invalid', 'too_new', 'too_large', 'chart_source_mismatch'] as const

function parseCandidate(v: unknown): RecoveryCandidateItem | null {
  const r = v as Record<string, unknown> | null
  if (!r || typeof r.doc_id !== 'string' || !r.doc_id) return null
  const num = (x: unknown): number => (typeof x === 'number' && Number.isFinite(x) ? x : 0)
  const status = CANDIDATE_STATUSES.find((s) => s === r.status) ?? 'invalid'
  const sketch = r.sketch as { page?: ThumbPage; objects?: unknown } | undefined
  const runtime = Array.isArray(r.runtime)
    ? r.runtime
        .map((x) => x as { script?: unknown; figure?: unknown })
        .filter((x) => typeof x?.script === 'string' && typeof x?.figure === 'string')
        .map((x) => ({ script: x.script as string, figure: x.figure as string }))
    : undefined
  return {
    doc_id: r.doc_id,
    name: typeof r.name === 'string' ? r.name : '',
    updatedAt: typeof r.updatedAt === 'number' && Number.isFinite(r.updatedAt) ? r.updatedAt : null,
    mtime: num(r.mtime),
    revision: typeof r.revision === 'string' ? r.revision : null,
    schema: typeof r.schema === 'number' ? r.schema : null,
    status,
    canvases: num(r.canvases),
    objects: num(r.objects),
    owner: r.owner === 'this' ? 'this' : 'unknown',
    evidence:
      r.evidence === 'owners' || r.evidence === 'versions' || r.evidence === 'assets' ? r.evidence : null,
    ...(sketch && sketch.page && Array.isArray(sketch.objects)
      ? { sketch: { page: sketch.page, objects: sketch.objects as ThumbObject[] } }
      : {}),
    ...(runtime?.length ? { runtime } : {}),
    ...(Array.isArray(r.panels)
      ? { panels: r.panels.filter((x): x is string => typeof x === 'string') }
      : {}),
  }
}

/**
 * 读一页找回候选。`scope='project'` = 明确属于当前项目的；`'unknown'` = 归属待确认的。
 * `'unsupported'` = 旧后端没有这个端点；`'unavailable'` = 此刻问不到。分页 `cursor` 不透明，原样回传。
 */
export async function fetchRecoveryCandidates(
  scope: 'project' | 'unknown',
  pj: string | null,
  cursor?: string,
  limit = 50,
): Promise<RecoveryCandidatePage | 'unsupported' | 'unavailable'> {
  const q = new URLSearchParams({ scope, limit: String(limit) })
  if (cursor) q.set('cursor', cursor)
  try {
    const body = await projectMetadata<Record<string, unknown>>(
      `/api/layout-session/candidates?${q.toString()}`,
      pj,
    )
    const items = Array.isArray(body?.items)
      ? body.items.map(parseCandidate).filter((x): x is RecoveryCandidateItem => x !== null)
      : []
    return {
      items,
      next_cursor: typeof body?.next_cursor === 'string' && body.next_cursor ? body.next_cursor : null,
      truncated: body?.truncated === true,
      index: INDEX_STATUSES.find((s) => s === body?.index) ?? 'ok',
    }
  } catch (e) {
    return e instanceof ApiError && (e.status === 404 || e.status === 405) ? 'unsupported' : 'unavailable'
  }
}

/**
 * 项目自己的时间线里有内容的排版（ADR 0211 第一期）：`<项目>/tavottofile/versions/*.vx`。
 * 挪走 / 复制 / 换电脑 / 换 origin 之后，本机按路径记的会话状态与 `tavotto.docIndex` 都认不出它，
 * 这里是唯一跟着文件夹走的证据。`mode` 由后端判（它看得到旧项目路径在不在，前端看不到）：
 *  - `slot`：本机槽位就是这份（`owner` 为 `moved` / `none` 时先 `claimProjectHistory` 把归属改到本项目）；
 *  - `node`：没有本机槽位，用最近一个非空节点恢复成同一个 docId；
 *  - `copy`：复制 / 归属待核对 / 槽位坏了——用节点恢复成一份**新 docId**，旧项目一个字节不动。
 */
export interface ProjectHistoryItem {
  doc_id: string
  name: string
  /** 最近一个有对象的节点 */
  vid: string
  ts: number
  canvasId: string | null
  schema: number | null
  canvases: number
  objects: number
  mode: (typeof HISTORY_MODES)[number]
  owner: (typeof HISTORY_OWNERS)[number]
  /** `mode=slot` 时槽位正文的 revision（认领与探测都对着它） */
  revision: string | null
  /** `mode=slot` 且节点比槽位新、内容不同（只算单画布节点） */
  node_newer: boolean
  /**
   * 项目里这份排版的**工作副本**（目录形态，清单记着这个 docId；ADR 0211 第二期）：比最近的时间线节点新。
   * 没有本机槽位（`mode` 是 `node` / `copy`）时按它装，不按节点；`vid` 为空 = 还没有任何时间线节点。
   */
  work?: { name: string; revision: string; ts: number }
}

/**
 * 候选 `mode` / `owner` 的取值闭集：**镜像**后端唯一出处 `engine/projecthistory.HISTORY_MODES` / `HISTORY_OWNERS`
 * （同源对，`tests/test_project_history_restore.py::test_vocabulary_mirrors_are_literal` 逐字对拍）。
 */
export const HISTORY_MODES = ['slot', 'node', 'copy'] as const
export const HISTORY_OWNERS = ['this', 'none', 'moved', 'other', 'unknown'] as const

function parseHistoryItem(raw: unknown): ProjectHistoryItem | null {
  const r = raw as Record<string, unknown> | null
  if (!r || typeof r !== 'object' || typeof r.doc_id !== 'string' || typeof r.vid !== 'string') return null // `vid` 可为空串（只有工作副本）
  const mode = HISTORY_MODES.find((m) => m === r.mode)
  const owner = HISTORY_OWNERS.find((o) => o === r.owner)
  if (!mode || !owner) return null
  const num = (v: unknown) => (typeof v === 'number' && Number.isFinite(v) ? v : 0)
  return {
    doc_id: r.doc_id,
    name: typeof r.name === 'string' ? r.name : '',
    vid: r.vid,
    ts: num(r.ts),
    canvasId: typeof r.canvasId === 'string' ? r.canvasId : null,
    schema: typeof r.schema === 'number' ? r.schema : null,
    canvases: num(r.canvases),
    objects: num(r.objects),
    mode,
    owner,
    revision: typeof r.revision === 'string' ? r.revision : null,
    node_newer: r.node_newer === true,
    ...(parseHistoryWork(r.work) ? { work: parseHistoryWork(r.work) as NonNullable<ProjectHistoryItem['work']> } : {}),
  }
}

function parseHistoryWork(raw: unknown): ProjectHistoryItem['work'] | null {
  const w = raw as Record<string, unknown> | null
  if (!w || typeof w !== 'object' || typeof w.name !== 'string' || typeof w.revision !== 'string') return null
  return { name: w.name, revision: w.revision, ts: typeof w.ts === 'number' && Number.isFinite(w.ts) ? w.ts : 0 }
}

/** 列项目内时间线候选。`'unsupported'` = 旧后端没有这个端点；`'unavailable'` = 此刻问不到。 */
export async function fetchProjectHistory(
  pj: string | null,
): Promise<{ items: ProjectHistoryItem[]; index: SessionIndexStatus; truncated: boolean } | 'unsupported' | 'unavailable'> {
  try {
    const body = await projectMetadata<Record<string, unknown>>('/api/layout-session/project-history', pj)
    const items = Array.isArray(body?.items)
      ? body.items.map(parseHistoryItem).filter((x): x is ProjectHistoryItem => x !== null)
      : []
    return { items, index: INDEX_STATUSES.find((s) => s === body?.index) ?? 'ok', truncated: body?.truncated === true }
  } catch (e) {
    return e instanceof ApiError && (e.status === 404 || e.status === 405) ? 'unsupported' : 'unavailable'
  }
}

/**
 * 把挪走的项目留下的槽位归属改到当前项目（后端在槽位文档锁里重判；复制场景永远拒）。
 * `ok` = 后端此刻记的就是本项目、且对着的是 `revision` 那一版正文；`refused` = 后端明确拒（409，此刻不满足挪走的
 * 条件或槽位刚被存过——调用方重列一次再定）；`unavailable` = 问不到（网络 / 503 / 旧后端），**不是**拒绝。
 */
/**
 * 复制品从项目内节点另开了一份排版：请后端把复制源（归属里记的、仍然存在的旧项目路径）的改指表拷一份到当前项目
 * （ADR 0211 第一期 5，维护者 2026-11-26 拍板）。后端在锁里重判「确实是复制」才拷；只拷改指表；幂等。失败不打扰——
 * 回 0，最坏是复制品里重跑时再弹一次缺数据卡。
 */
export async function inheritRemapForCopy(docId: string, pj: string | null): Promise<number> {
  try {
    const body = await jsonFetch<{ copied?: unknown }>(
      '/api/layout-session/project-history/copied',
      { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ doc_id: docId }) },
      pj,
    )
    return typeof body?.copied === 'number' ? body.copied : 0
  } catch {
    return 0
  }
}

export async function claimProjectHistory(
  docId: string,
  revision: string,
  pj: string | null,
): Promise<'ok' | 'refused' | 'unavailable'> {
  try {
    const body = await jsonFetch<{ ok?: boolean }>(
      '/api/layout-session/project-history/claim',
      { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ doc_id: docId, revision }) },
      pj,
    )
    return body?.ok === true ? 'ok' : 'unavailable'
  } catch (e) {
    return e instanceof ApiError && e.status === 409 && e.body?.code === 'claim_refused' ? 'refused' : 'unavailable'
  }
}

/**
 * 注册表指着的脚本不在了（ADR 0211 第一期 6）：项目里哪一份可以接回去。`matches` = 与登记时内容指纹字节完全相同的
 * 脚本（恰好一个 → 一键接回）；`scripts` = 项目里全部 .py（手选用）。`missing=false`（脚本其实在 / 没登记）时其余为空。
 */
export interface RelinkCandidates {
  script: string
  missing: boolean
  fingerprint: boolean
  matches: string[]
  scripts: string[]
}

export async function fetchRelinkCandidates(script: string, pj?: string | null): Promise<RelinkCandidates | null> {
  try {
    const q = new URLSearchParams({ script })
    const body = await jsonFetch<Record<string, unknown>>(`/api/registry/relink-candidates?${q.toString()}`, undefined, pj)
    const strings = (v: unknown) => (Array.isArray(v) ? v.filter((x): x is string => typeof x === 'string') : [])
    return {
      script: typeof body?.script === 'string' ? body.script : script,
      missing: body?.missing === true,
      fingerprint: body?.fingerprint === true,
      matches: strings(body?.matches),
      scripts: strings(body?.scripts),
    }
  } catch {
    return null // 旧后端 / 此刻问不到：界面退回原来的「重试渲染」
  }
}

/**
 * 接回挪走的脚本之前：后端把旧脚本键下的运行配置 / 答案 / 输入转录复制到新脚本键下（待办），验证试跑用它们
 * （ADR 0211 第一期 6）。回新的默认配置引用（没有 = 无参数试跑）；问不到回 null，照常无参数试跑。
 */
export async function relinkPrepare(from: string, to: string, pj?: string | null): Promise<{ runConfig: string | null } | null> {
  try {
    const body = await jsonFetch<{ run_config?: unknown }>(
      '/api/registry/relink/prepare',
      { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ from, to }) },
      pj,
    )
    return { runConfig: typeof body?.run_config === 'string' ? body.run_config : null }
  } catch {
    return null
  }
}

/** 接回的终局：`ok` 且新脚本确实认领了图 → 带过来的状态留下；否则后端原样撤销。失败不打扰（下次接回时后端再收尾）。 */
export async function relinkFinish(from: string, to: string, ok: boolean, pj?: string | null): Promise<void> {
  try {
    await jsonFetch(
      '/api/registry/relink/finish',
      { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ from, to, ok }) },
      pj,
    )
  } catch {
    /* 待办留着：后端在下一次接回 / 列候选时按注册表的事实收尾 */
  }
}

/** 导出默认值（按用户一份，数据目录）。`undefined` = 后端没有这组端点 / 不可达。 */
export async function fetchExportDefaultsRemote(): Promise<{ defaults: unknown } | undefined> {
  try {
    const body = await jsonFetch<{ defaults?: unknown }>('/api/preferences/export-defaults')
    return { defaults: body?.defaults ?? null }
  } catch {
    return undefined
  }
}

export const putExportDefaultsRemote = (value: unknown) =>
  jsonFetch<{ ok: boolean }>('/api/preferences/export-defaults', {
    method: 'PUT',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(value),
  })

/* --------------------------- 布局版本时间线 -------------------------------- */
/**
 * 整份布局文档的版本历史，按 documentId 存在服务器 layouts/_versions/ 下，
 * 刷新、换浏览器标签页都还在。与「写回原始文件」的单图版本历史无关：
 * 恢复布局版本只改文档内容，不碰 figures 里的任何文件。
 */

/**
 * 时间线节点的类型标记（ADR 0101）。判据只在后端 `_version_kind`：
 * named = 用户起了名字、永不自动清理；moment = 关键时刻自动打的点；
 * auto = 编辑停顿的自动节点；manual = 手动存的、没起名字。
 */
export type LayoutVersionKind = 'named' | 'moment' | 'auto' | 'manual'
/** 关键时刻的闭集，与后端 `VERSION_MOMENTS` 严格同源（`tests/test_layout_timeline.py`）。 */
export const LAYOUT_MOMENTS = ['export', 'writeback', 'open', 'close', 'before_restore', 'before_delete_canvas', 'save'] as const
/**
 * 节点名字的长度上限（字符）：与后端 `app.VERSION_NAME_MAX` 严格同源（`tests/test_layout_timeline.py`
 * 对拍）。名字输入框按它截，后端超长回 `version_name_too_long`（Codex #679）。
 */
export const VERSION_NAME_MAX = 100
export type LayoutMoment = (typeof LAYOUT_MOMENTS)[number]

export interface LayoutVersionMeta {
  id: string
  name: string
  ts: number
  auto: boolean
  /** 老后端不发这两个字段：读的地方经 `versionKind()` 取，别处不猜 */
  kind?: LayoutVersionKind
  named?: boolean
  moment?: LayoutMoment
  /** 有缩略图时是它的格式（`/api/versions/<id>/<vid>/thumb`）；没有就缺席 */
  thumb?: 'webp' | 'png'
  /**
   * 这张缩略图拍的是页面的哪一块（mm）。新节点只拍内容区域（`lib/timelineThumb`），旁边记这块；
   * 缺席 = 整页（旧节点）。后端校验过才发（`_version_thumb_box`）。
   */
  thumbBox?: { x: number; y: number; w: number; h: number }
  /**
   * 新存储里这一版的信封读不出来（ADR 0140）：只赔掉这一条，别的版本照常。
   * 本版本只认下这个字段、不画专门的 UI；行为不变——点它取正文会收到 `versions_unreadable`。
   */
  damaged?: boolean
  description: string
  objects: number
  page?: { w: number; h: number }
  /**
   * 节点正文的 schema（2 = 单画布；3 / 4 = 整份项目）。恢复按它分派「只盖当前
   * 画布」还是「换整份项目」。旧后端不发这个字段 = 不知道；调用方按「不知道」
   * 处理，不拿 `page` 在不在去猜。
   */
  schema?: number
  /**
   * 这个检查点拍的是**哪一张画布**（R-03）。
   * 检查点存的是激活画布的内容，却按 documentId（整个项目）归档；不记下画布
   * 身份，恢复时就只能往「当前激活的那张」上盖。
   * **旧检查点没有这两个字段，而缺席就是缺席**——不要在读到的地方补一个
   * 默认值，那等于替它编一个身份出来。
   */
  canvasId?: string
  canvasName?: string
  /**
   * 这一版那张画布上有哪些图（面板的 `fileId`，后端读时从整份文档派生，不落盘；旧节点同样有）。
   * 时间线按「当前这张图」分开靠它；缺席 = 没有图 / 老后端，不猜。
   */
  figures?: string[]
  /**
   * 与上一条同一张画布、同一份内容的打开 / 关闭 / 恢复前（以及普通自动节点）：照今天的规则本不会
   * 记下（后端读时派生，不落盘）。时间线不显示它，数据原样留着。
   */
  unchanged?: boolean
  /**
   * 够画一行缩略图的**草图**，只有请求里要了才有（见 `fetchVersions`）。
   * 画不出来的那些版本**没有这个字段**——空草图与「这一版真的什么都没有」
   * 是两件事，前者该显示占位、后者该显示一张空白页。
   */
  sketch?: VersionSketch
}

/**
 * 一条版本的草图：页面尺寸 + 对象落位，**不含 overrides、不含脚本、不含正文**。
 *
 * 对象的形状与缩略图组件的 `ThumbObject` 逐字相同（后端按同一组字段名发），
 * 所以列表行画缩略图不需要任何转换层。缩略图画的是**当前磁盘上的素材**，
 * 不是那一版当时的图内修改——它回答「哪一版」，不回答「那一版长什么样」。
 */
export interface VersionSketch {
  page: { w: number; h: number }
  objects: ThumbObject[]
}

/**
 * 诊断包（ADR 0016）。**POST 而不是点一个链接**：前端状态与交互轨迹只活在
 * 浏览器内存里，得随请求现交上去；老的 GET 端点保留，出的包没有那两个文件。
 *
 * 回的是 zip 字节流，不是 JSON——所以不走 jsonFetch。
 */
export async function postDiagnosticsBundle(payload: unknown): Promise<Blob> {
  const res = await fetch(
    apiUrl('/api/diagnostics/bundle'),
    withProject({
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    }),
  )
  if (!res.ok) throw new ApiError(`diagnostics_bundle_${res.status}`, res.status, {})
  return res.blob()
}

/**
 * 某一次失败尝试的诊断（T04）：`kind` + `ref` 指定那一次（导出作业 id / 准备尝试 id / 试运行 `diagnostic.ref`）。
 *
 * 后端只读一份**终局时冻结**的快照，不采集、不探测；记录没有 / 过期时答 404 + 原因，这里原样交回——
 * 调用方必须如实说「当时的诊断已经没有了」，**不许**退而去拿一份当前状态的诊断包冒充。
 * `pj` 默认取调用这一刻的项目；失败提示可能比项目切换活得久，组件应传它出现时的项目。
 */
/** `dependency`（T06）：依赖准备作业的终局，`ref` = 作业 `plan_id`（`dp-…`） */
export type TaskDiagnosticKind = 'export' | 'preparation' | 'script_run' | 'dependency'
export type TaskDiagnosticResult =
  | { available: true; blob: Blob; filename: string }
  | { available: false; reason: 'not_found' | 'expired' }

export async function fetchTaskDiagnostic(
  kind: TaskDiagnosticKind,
  ref: string,
  pj: string | null = currentProjectId(),
): Promise<TaskDiagnosticResult> {
  const qs = `kind=${encodeURIComponent(kind)}&ref=${encodeURIComponent(ref)}`
  const res = await fetch(apiUrlFor(`/api/diagnostics/task?${qs}`, pj), withProjectFor(undefined, pj))
  if (res.status === 404) {
    const body = (await res.json().catch(() => ({}))) as { reason?: string }
    return { available: false, reason: body.reason === 'expired' ? 'expired' : 'not_found' }
  }
  if (!res.ok) throw new ApiError(`task_diagnostic_${res.status}`, res.status, {})
  const match = /filename="([^"]+)"/.exec(res.headers.get('Content-Disposition') ?? '')
  return { available: true, blob: await res.blob(), filename: match?.[1] ?? 'tavotto-task-diagnostic.json' }
}

/** 执行追踪快照（ADR 0151）：后端 `engine/exectrace.py` 的公开投影，字段全是闭集 / 数字 / 不透明 id */
export type ExecTraceOperation = 'ai_task' | 'fix_session' | 'preparation' | 'export'
export type ExecTraceEndStatus = 'ok' | 'failed' | 'cancelled' | 'timeout' | 'interrupted' | 'unknown'
export interface ExecTraceUsage {
  source: 'reported' | 'estimated'
  input_tokens: number | null
  output_tokens: number | null
  cached_input_tokens: number | null
  /** `estimated: false` = 内置 AI 网关实际结算的数（人民币），不是价格表估算 */
  cost: { amount: number; currency: string; pricing_version: string; estimated: boolean } | null
}
export interface ExecTraceSpanDto {
  span_id: string
  parent_span_id: string | null
  name: string
  kind: string
  start_offset_ms: number
  end_offset_ms: number | null
  duration_ms: number | null
  status: ExecTraceEndStatus | 'running'
  error_code: string | null
  attempt: number
  timing: 'measured' | 'reported' | 'point' | 'unmeasured'
  attributes: Record<string, string | number | boolean>
  usage: ExecTraceUsage | null
}
export interface ExecTraceEventDto {
  seq: number
  name: string
  span_id: string
  at_offset_ms: number
  attributes?: Record<string, string | number | boolean>
}
export interface ExecTraceDto {
  schema_version: number
  trace_id: string
  operation_kind: ExecTraceOperation
  started_at: number
  ended_at: number | null
  status: ExecTraceEndStatus | 'running' | 'interrupted'
  error_code: string | null
  root_span_id: string
  first_failure: { span_id: string; name: string; error_code: string | null; attempt: number } | null
  truncated: boolean
  dropped_count: number
  complete: boolean
  spans: ExecTraceSpanDto[]
  events: ExecTraceEventDto[]
  last_seq: number
}
export type ExecTraceResult =
  | { available: true; trace: ExecTraceDto }
  | { available: false; reason: 'not_found' | 'disabled' }

/**
 * 读一次任务的执行追踪（权威快照；SSE 会丢，断线后以这里为准）。`ref` 是任务引用：AI 会话 id、修复会话的准备会话 id……
 * `pj` 取调用这一刻的项目——追踪按项目认领，别的项目的 id 读作「没有」。
 */
export async function fetchExecTrace(
  kind: ExecTraceOperation,
  ref: string,
  pj: string | null = currentProjectId(),
): Promise<ExecTraceResult> {
  const qs = `kind=${encodeURIComponent(kind)}&ref=${encodeURIComponent(ref)}`
  const res = await fetch(apiUrlFor(`/api/exec-trace?${qs}`, pj), withProjectFor(undefined, pj))
  if (res.status === 404) {
    const body = (await res.json().catch(() => ({}))) as { reason?: string }
    return { available: false, reason: body.reason === 'disabled' ? 'disabled' : 'not_found' }
  }
  if (!res.ok) throw new ApiError(`exec_trace_${res.status}`, res.status, {})
  const body = (await res.json()) as { trace: ExecTraceDto }
  return { available: true, trace: body.trace }
}

/**
 * 用户主动导出一次任务的执行追踪诊断（ADR 0151 PR4）：后端出门投影 + 归因摘要，下载到本机，不上传。
 * 找不到（过期 / 别的项目 / 追踪关闭）= `available: false`，调用方如实说，不拿别的东西冒充。
 */
export async function fetchExecTraceDiagnostic(
  kind: ExecTraceOperation,
  ref: string,
  pj: string | null = currentProjectId(),
): Promise<{ available: true; blob: Blob; filename: string } | { available: false }> {
  const qs = `kind=${encodeURIComponent(kind)}&ref=${encodeURIComponent(ref)}`
  const res = await fetch(apiUrlFor(`/api/exec-trace/diagnostic?${qs}`, pj), withProjectFor(undefined, pj))
  if (res.status === 404) return { available: false }
  if (!res.ok) throw new ApiError(`exec_trace_diagnostic_${res.status}`, res.status, {})
  const match = /filename="([^"]+)"/.exec(res.headers.get('Content-Disposition') ?? '')
  return { available: true, blob: await res.blob(), filename: match?.[1] ?? 'tavotto-exec-trace.json' }
}

/**
 * 版本列表。`sketch` 给了才带草图 —— **默认不带**。
 *
 * 「一行缩略图画几个对象 / 几个字」是缩略图组件自己的事，所以取值随请求给
 * （`components/CanvasThumb.tsx` 的两个常量），后端不写第二份权威。
 * 这也是列表能有缩略图而**不退化成「打开面板就拉全部版本正文」**的做法：
 * 草图是列表端点本来就已经解析出来的那份数据的投影，一次请求，零份正文。
 */
export const fetchVersions = (
  docId: string,
  sketch?: { objects: number; textChars: number },
) => fetchTimeline(docId, sketch).then((r) => r.versions)

/**
 * 时间线此刻的体积（ADR 0101）。`namedOver` = 命名节点自己就超出了字节上限：
 * 它们一条都不会被删，但再命名会被拒——界面据此请用户自己删。
 */
export interface TimelineBudget {
  /** 只在文件超过上限、真的量过时才有（「没量」不冒充 0） */
  namedBytes?: number
  limit: number
  namedOver: boolean
}

/** 列表 + 体积，一次请求（老后端没有 `budget`） */
export const fetchTimeline = (
  docId: string,
  sketch?: { objects: number; textChars: number },
) => {
  const q = sketch ? `?sketch=${sketch.objects}&sketchText=${sketch.textChars}` : ''
  return jsonFetch<{
    versions: LayoutVersionMeta[]
    budget?: TimelineBudget
    /**
     * 旧时间线文件读不出来（#264）：后端已开一份空历史、旧文件原样保留。只有文件名与大小，
     * 没有路径。本版本只认下字段、不画 UI（也不据此删任何东西）。
     */
    legacy_unreadable?: { name: string; size: number | null }
  }>(
    `/api/versions/${encodeURIComponent(docId)}${q}`,
  )
}

/** 节点缩略图的地址（`<img src>`）。没有缩略图的节点别调它。 */
export const versionThumbUrl = (docId: string, v: Pick<LayoutVersionMeta, 'id' | 'thumb'>) =>
  apiUrl(`/api/versions/${encodeURIComponent(docId)}/${encodeURIComponent(v.id)}/thumb?f=${v.thumb ?? ''}`)

/** 给节点挂缩略图。`pj` = 拍节点那一刻的项目（关项目 / 回主页时它随后就变了） */
export const putVersionThumb = (
  docId: string,
  vid: string,
  thumb: { blob: Blob; type: string; box?: { x: number; y: number; w: number; h: number } },
  pj?: string | null,
) =>
  jsonFetch<{ ok: true; thumb: 'webp' | 'png' }>(
    `/api/versions/${encodeURIComponent(docId)}/${encodeURIComponent(vid)}/thumb` +
      (thumb.box ? `?box=${[thumb.box.x, thumb.box.y, thumb.box.w, thumb.box.h].join(',')}` : ''),
    { method: 'PUT', headers: { 'Content-Type': thumb.type }, body: thumb.blob },
    pj,
  )

export const fetchVersionDoc = (docId: string, vid: string, pj?: string | null) =>
  jsonFetch<{ doc: FigureDocument | ProjectDocument } & LayoutVersionMeta>(
    `/api/versions/${encodeURIComponent(docId)}/${encodeURIComponent(vid)}`,
    undefined, pj,
  )

export const createVersion = (
  docId: string,
  payload: {
    name?: string
    description?: string
    auto?: boolean
    /** 用户起的名字才是命名节点（ADR 0101）；程序起的名字（「恢复前」）不带它 */
    named?: boolean
    moment?: LayoutMoment
    /**
     * 节点正文。schema 2 = 单画布节点（既有检查点）；schema 3 / 4 = 整份项目节点
     * （原地升级的备份原语 `takeProjectCheckpoint`）。服务端本来就存整份载荷，
     * `validate_document` 按 schema 号校验，版本链这一侧不再把项目文档压成一张画布。
     */
    doc: FigureDocument | ProjectDocument
    canvasId?: string
    canvasName?: string
  },
  pj?: string | null,
) =>
  jsonFetch<{ version?: LayoutVersionMeta; skipped?: boolean }>(
    `/api/versions/${encodeURIComponent(docId)}`,
    {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    },
    pj,
  )

export const updateVersion = (
  docId: string,
  vid: string,
  /** `name` 非空 = 命名 / 改名；`named: false` = 删掉名字，变回普通节点 */
  patch: { name?: string; named?: false; description?: string; auto?: boolean },
) =>
  jsonFetch<{ version: LayoutVersionMeta }>(
    `/api/versions/${encodeURIComponent(docId)}/${encodeURIComponent(vid)}`,
    {
      method: 'PATCH',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(patch),
    },
  )

export const duplicateVersion = (docId: string, vid: string) =>
  jsonFetch<{ version: LayoutVersionMeta }>(
    `/api/versions/${encodeURIComponent(docId)}/${encodeURIComponent(vid)}/duplicate`,
    { method: 'POST' },
  )

export const deleteVersion = (docId: string, vid: string) =>
  jsonFetch<{ ok: boolean }>(
    `/api/versions/${encodeURIComponent(docId)}/${encodeURIComponent(vid)}`,
    { method: 'DELETE' },
  )

/* ----------------------- Style / Spec profile ------------------------------ */
/**
 * 全局样式与出版规范的清单。**磁盘细节一个字都不在前端**（用户数据目录、
 * 原子写、乐观并发都在 `engine/profilestore.py`）；React 组件里更不许有。
 *
 * `revision` 是乐观并发的凭据：改一条必须带上手里那一版的号，对不上后端回
 * 409 + 磁盘现值，界面据此告诉用户「这条已经被改过」。**不传 = 放弃这条
 * 保证**，而放弃它的表现是「我改的东西不见了」且没有任何报错。
 */
export type ProfileKind = 'style' | 'spec' | 'brush' | 'palette'

export interface ProfileRecord {
  id: string
  kind: ProfileKind
  schema_version: number
  revision: number
  display_name: string
  /** 内置才有：显示名跟界面语言走。用户起的名字不翻译 */
  name_key: string
  version: string
  created_at: number
  updated_at: number
  built_in: boolean
  read_only: boolean
  is_default: boolean
  derived_from: string
  /** 导入 / 迁移时没能映射的字段（保留在 data.extra 里，没有丢） */
  warnings: string[]
  data: Record<string, unknown>
}

/** 导出文件的信封（导入时逐字段核对，不认别的格式）。 */
export interface ProfileExport {
  format: string
  schema: number
  kind: ProfileKind
  display_name: string
  version: string
  exported_at: number
  data: Record<string, unknown>
}

const profilesUrl = (kind: ProfileKind, rest = '') => `/api/profiles/${kind}${rest}`

export const fetchProfiles = (kind: ProfileKind) =>
  jsonFetch<{ profiles: ProfileRecord[] }>(profilesUrl(kind)).then((r) => r.profiles)

export const createProfile = (
  kind: ProfileKind,
  displayName: string,
  data: Record<string, unknown>,
  derivedFrom?: string,
) =>
  jsonFetch<{ profile: ProfileRecord }>(profilesUrl(kind), {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ display_name: displayName, data, derived_from: derivedFrom ?? '' }),
  }).then((r) => r.profile)

export const duplicateProfile = (kind: ProfileKind, id: string, displayName?: string) =>
  jsonFetch<{ profile: ProfileRecord }>(
    profilesUrl(kind, `/${encodeURIComponent(id)}/duplicate`),
    {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(displayName ? { display_name: displayName } : {}),
    },
  ).then((r) => r.profile)

export const updateProfile = (
  kind: ProfileKind,
  id: string,
  patch: { display_name?: string; data?: Record<string, unknown> },
  expectedRevision: number,
) =>
  jsonFetch<{ profile: ProfileRecord }>(profilesUrl(kind, `/${encodeURIComponent(id)}`), {
    method: 'PATCH',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ ...patch, expected_revision: expectedRevision }),
  }).then((r) => r.profile)

export const deleteProfile = (kind: ProfileKind, id: string) =>
  jsonFetch<{ ok: boolean }>(profilesUrl(kind, `/${encodeURIComponent(id)}`), { method: 'DELETE' })

export const resetProfile = (kind: ProfileKind, id: string) =>
  jsonFetch<{ profile: ProfileRecord }>(profilesUrl(kind, `/${encodeURIComponent(id)}/reset`), {
    method: 'POST',
  }).then((r) => r.profile)

export const exportProfile = (kind: ProfileKind, id: string) =>
  jsonFetch<ProfileExport>(profilesUrl(kind, `/${encodeURIComponent(id)}/export`))

export const importProfile = (kind: ProfileKind, payload: string) =>
  jsonFetch<{ profile: ProfileRecord }>(profilesUrl(kind, '/import'), {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: payload,
  }).then((r) => r.profile)

/* ------------------------------- 导出 ------------------------------------- */

/** 导出载荷里的一个对象；四类结构与后端统一契约一一对应 */
interface ExportBox {
  x_mm: number
  y_mm: number
  w_mm: number
  h_mm: number
}

/** 导出载荷里的线型 / 端型（缺省 = 实线 / 无，不发；取值与文档里同名，ADR 0174） */
type ExportDash = 'dashed' | 'dotted' | 'longdash' | 'dashdot' | 'longdashdot'
type ExportHeadType = 'none' | 'triangle' | 'open' | 'bar' | 'dot' | 'diamond' | 'stealth'

export type ExportObject = ExportObjectBody & {
  /**
   * 剪切蒙版（ADR 0191）：裁这个对象的蒙版轮廓，外 → 内。蒙版一律以路径的几何发（形状先换成等价路径，
   * `lib/clipMask.maskAsPath`）；没有就不发——不带剪切组的文档载荷与以前逐字节一致
   */
  clip?: ExportClipPath[]
  /** 对象名（ADR 0208 §七之三）：SVG 写成 `id`；没有名字不发 */
  name?: string
  /** 所在的组链（外 → 内的组 id，`lib/groupTree.groupPathOf`）：SVG 按它嵌套 `<g>`；不在组里不发 */
  group_path?: string[]
  /** 与 `group_path` 同长的组名（缺 = 这一层 `<g>` 不写 id） */
  group_names?: string[]
}

/** 蒙版轮廓：只有几何（比例坐标的锚点 + 框 + 旋转），后端 `plan._clipped` 读 */
export type ExportClipPath = ExportBox & {
  type: 'path'
  subpaths: { closed: boolean; nodes: { p: [number, number]; in?: [number, number]; out?: [number, number] }[] }[]
  fill_rule?: 'evenodd'
  rotation_deg?: number
  /** 这个蒙版属于哪一层组（`group_path` 里的某个 id）；缺 = 只裁这一个对象（`original.clip` 等老写法） */
  group?: string
}

type ExportObjectBody =
  | (ExportBox & {
      /** 路径文字（ADR 0190）：一行字沿自带的路径排开，后端 `rendercore/pathtext` 落字 */
      type: 'pathText'
      text: string
      size_pt: number
      bold: boolean
      italic: boolean
      color: string
      font_family?: 'serif' | 'sans-serif' | 'monospace'
      subpaths: { closed: boolean; nodes: { p: [number, number]; in?: [number, number]; out?: [number, number] }[] }[]
      start_offset?: number
      text_align?: 'center' | 'end'
      flip?: true
      /** 离线（pt）；缺席 = 自动 */
      baseline_offset_pt?: number
      /** 一起成组的那条线的描边宽度（pt）；0 不发 */
      line_width_pt?: number
      rotation_deg?: number
    })
  | (ExportBox & ArtifactRequestFields & {
      type: 'panel'
      figure_snapshot?: FigureSnapshot
      figure_origin?: FigureOrigin
      chart?: PanelChartState
  chart_source?: ChartSourceRef
      chart_render_profile?: 'legacy-scaffold/1' | 'native-manifest/1' | 'native-manifest/2'
      id: string
      /** Optional user-assigned panel name for an opted-in PDF bookmark. */
      bookmark_title?: string
      overrides?: { gid: string; prop: string; value: unknown; identity?: string }[]
      /** 0–1 归一化、top-origin，与 PanelObject.crop 同构，原样直传 */
      crop?: { x: number; y: number; w: number; h: number }
      /** 0/90/180/270；x/y/w/h 已是旋转后的落位，后端只负责把内容转进去 */
      rotation?: 0 | 90 | 180 | 270
      /** 0–1；<1 时后端改用位图嵌入（矢量 xobject 没有整体 alpha） */
      opacity?: number
      /** 翻转（内容空间，先翻转后旋转）；有翻转时后端按导出 DPI 位图嵌入 */
      flip_h?: boolean
      flip_v?: boolean
    })
  | (ExportBox & {
      type: 'text'
      text: string
      size_pt: number
      bold: boolean
      italic: boolean
      color: string
      align: string
      /** 三个通用族之一；缺席 = 继承默认（衬线），后端缺省与它一致 */
      font_family?: 'serif' | 'sans-serif' | 'monospace'
      /** 原图字体的身份（ADR 0164）；缺席 = 用 font_family 的批准族 */
      source_font?: SourceFont
      /** 科学文本解释；缺席 = auto，后端缺省与它一致 */
      interpretation?: 'auto' | 'scientific'
      /** 文字写法；缺席 = 旧标记，后端缺省与它一致（ADR 0152） */
      text_format?: 'latex'
      /** 排向；缺席 = 横排，后端缺省与它一致（ADR 0163） */
      writing_mode?: 'vertical'
      underline?: boolean
      line_height?: number
      padding_mm?: number
      bg?: string
      border_color?: string
      border_pt?: number
      rotation_deg?: number
    })
  | (ExportBox & {
      type: 'arrow'
      start: { rx: number; ry: number }
      end: { rx: number; ry: number }
      stroke_pt: number
      color: string
      head: 'none' | 'end' | 'both'
      head_start?: ExportHeadType
      head_end?: ExportHeadType
      /** 端型大小；缺省 = 中（ADR 0174） */
      head_size_start?: 'small' | 'large'
      head_size_end?: 'small' | 'large'
      dash?: ExportDash
      /** 描边不透明度 0–1；缺省 1 */
      stroke_opacity?: number
      /** 线端 / 拐角；缺省 = 圆头 / 圆角 */
      line_cap?: 'butt' | 'round' | 'square'
      line_join?: 'miter' | 'bevel' | 'round'
      /** 斜接上限；缺省 10 */
      miter_limit?: number
      /** 自定义虚线（pt）；有它就不看 dash */
      dash_pattern?: number[]
      /** 描边对齐：形状发 center / outside（缺省内侧），路径发 inside / outside（缺省居中，ADR 0185 M2）；箭头不发 */
      stroke_align?: 'center' | 'outside' | 'inside'
      /** 填充 / 描边渐变（ADR 0186）：`lib/gradient.readGradient` 读过的那份；没有 / 不生效不发 */
      fill_gradient?: ReadGradient
      stroke_gradient?: ReadGradient
      rotation_deg?: number
    })
  | (ExportBox & {
      type: 'shape'
      shape: string
      /** line 专用端点（比例坐标）；缺省时后端按包围盒水平中线画 */
      start?: { rx: number; ry: number }
      end?: { rx: number; ry: number }
      stroke_pt: number
      color: string
      fill: string | null
      corner_radius_mm?: number
      sides?: number
      /** 星形内径比；缺省 0.382 */
      star_ratio?: number
      fill_opacity?: number
      dash?: ExportDash
      /** 无边框（只发 `false`；缺省 = 有描边；直线 / 大括号忽略） */
      stroke?: false
      stroke_opacity?: number
      line_cap?: 'butt' | 'round' | 'square'
      line_join?: 'miter' | 'bevel' | 'round'
      /** 斜接上限；缺省 10 */
      miter_limit?: number
      /** 自定义虚线（pt）；有它就不看 dash */
      dash_pattern?: number[]
      /** 描边对齐：形状发 center / outside（缺省内侧），路径发 inside / outside（缺省居中，ADR 0185 M2）；箭头不发 */
      stroke_align?: 'center' | 'outside' | 'inside'
      /** 填充 / 描边渐变（ADR 0186）：`lib/gradient.readGradient` 读过的那份；没有 / 不生效不发 */
      fill_gradient?: ReadGradient
      stroke_gradient?: ReadGradient
      rotation_deg?: number
    })
  | (ExportBox & {
      /** 自由路径（ADR 0185）：子路径的锚点 / 手柄是包围盒比例坐标；画法在 `rendercore/geometry.path_paths` */
      type: 'path'
      subpaths: { closed: boolean; nodes: { p: [number, number]; in?: [number, number]; out?: [number, number] }[] }[]
      /** 缺省 nonzero */
      fill_rule?: 'evenodd'
      stroke_pt: number
      color: string
      fill: string | null
      fill_opacity?: number
      dash?: ExportDash
      /** 无描边（只发 `false`） */
      stroke?: false
      stroke_opacity?: number
      line_cap?: 'butt' | 'round' | 'square'
      line_join?: 'miter' | 'bevel' | 'round'
      /** 斜接上限；缺省 10 */
      miter_limit?: number
      /** 自定义虚线（pt）；有它就不看 dash */
      dash_pattern?: number[]
      /** 描边对齐：形状发 center / outside（缺省内侧），路径发 inside / outside（缺省居中，ADR 0185 M2）；箭头不发 */
      stroke_align?: 'center' | 'outside' | 'inside'
      /** 填充 / 描边渐变（ADR 0186）：`lib/gradient.readGradient` 读过的那份；没有 / 不生效不发 */
      fill_gradient?: ReadGradient
      stroke_gradient?: ReadGradient
      /** 端型只对开放子路径生效；缺省 = 无 */
      head_start?: ExportHeadType
      head_end?: ExportHeadType
      head_size_start?: 'small' | 'large'
      head_size_end?: 'small' | 'large'
      rotation_deg?: number
    })

/**
 * 统一导出请求（ADR 0031）——**原图与画布走同一个结构**。
 *
 * 载荷的构造只有一处：`lib/exportRequest.ts`。组件不许自己拼这个对象，
 * 也不许在第二个 API 上把同一批参数再抄一遍——那正是"预检按一套规矩、
 * 导出按另一套"的来源。
 */
/** `scope=original` 的一张图的来源（`original` 段，以及多页 PDF 里每一页）。**没有 x/y/w/h，也没有页面尺寸** */
export type ExportOriginalSource = ArtifactRequestFields & {
  figure_id: string
  /** 裁这张图的剪切蒙版轮廓（ADR 0191），外 → 内；没有就不发 */
  clip?: ExportClipPath[]
  figure_snapshot?: FigureSnapshot
  figure_origin?: FigureOrigin
  chart?: PanelChartState
  chart_source?: ChartSourceRef
  chart_render_profile?: 'legacy-scaffold/1' | 'native-manifest/1' | 'native-manifest/2'
  /** 图自带的样式（不是用户改的），随可编辑 SVG 带走 */
  source_overrides?: PanelOverride[]
  overrides?: { gid: string; prop: string; value: unknown; identity?: string }[]
  w_mm?: number | null
  h_mm?: number | null
  px_w?: number | null
  px_h?: number | null
  source_kind?: string
  /** 画布上设了、原图导出**不套用**的变换（说出来，不静默忽略） */
  ignored?: string[]
  /**
   * 画布上的标注（text / arrow / shape，QA-WIN-20）：坐标已换算到原图图幅（图左上角为原点、mm），后端用整版导出
   * 那条合成路径画在原图上。缺省 / 空 = 纯原图导出（载荷与从前逐字节相同）；非空时 `w_mm` / `h_mm` 必填。
   */
  objects?: ExportObject[]
  /** `objects` 里前几个画在图的下面（图层树里放在图之下的标注）；缺省 0 = 都在图上 */
  objects_below?: number
  /**
   * 单图留白（ADR 0161 §3）：`[左, 上, 右, 下]`，mm，可为负（负值 = 裁进图幅）。缺席或全 0 = 与从前逐字节相同。
   * 非零时后端走带标注的合成路径（没有标注也走）：页面 = `w_mm + 左 + 右` × `h_mm + 上 + 下`，面板落在 `(左, 上)`，
   * `objects` 的坐标以**页面**左上为原点；非零时 `w_mm` / `h_mm` 必填；页面不再为正则 `bad_pad`。
   */
  pad_mm?: [number, number, number, number]
  /** 画布上的呈现（所见即所得，ADR 0028 §6）：裁剪（归一化、顶原点、相对源图）/ 90° 步进顺时针旋转 / 翻转 / 透明度；缺省 = 不套用 */
  crop?: { x: number; y: number; w: number; h: number }
  rotation?: number
  flip_h?: boolean
  flip_v?: boolean
  opacity?: number
}

export interface ExportRequest {
  scope: 'original' | 'canvas'
  formats: string[]
  /** 基名，不含扩展名（`lib/exportName.ts` 已经剥过） */
  filename: string
  /** **只在有位图格式时是数字**；只出 PDF 时是 null（不是 0，也不是默认值） */
  ppi: number | null
  background: 'white' | 'transparent'
  overwrite: 'ask' | 'replace' | 'rename'
  validation?: { policy: 'block_on_error' | 'acknowledged'; acknowledged?: string[] }
  include_style_check_report?: boolean
  /** 同时导出修改后的 .py（ADR 0171）；不要时不带这个键 */
  include_edited_script?: boolean
  /** 「EPS 按不透明导出」：EPS 里的画布标注把半透明压成 100%，其余格式照旧；不选时不带这个键（ADR 0046 / 0174） */
  eps_opaque?: boolean
  /** 「文字转为轮廓」：这次的 SVG 不写 `<text>`，文字画成字形轮廓；不选时不带这个键（ADR 0144 修订） */
  svg_outline_text?: boolean
  pdf_panel_bookmarks?: boolean
  pdf_panel_layers?: boolean
  pdf_annotation_layer?: boolean
  pdf_text_attachment?: boolean
  document_id?: string | null
  /** 导出开始那一刻的文档快照指纹；回执原样带回来，用来说"期间又被编辑过" */
  document_revision?: string | null
  /** `scope=canvas`：页面 + z 序对象（底 → 顶） */
  canvas?: { page_w_mm: number; page_h_mm: number; objects: ExportObject[] }
  /** `scope=original`：那一张图自己。**没有 x/y/w/h，也没有页面尺寸** */
  original?: ExportOriginalSource
  /**
   * `scope=original` 且格式恰为 `pdf`：把若干张图合成**一个多页 PDF**（#1370，PdfPages 导出）。`pages` 按页序给每一页
   * 的来源（形状同 `original`；同一张图出现多次 = 这一页重复放）。此时**不带** `original`（第一页的来源只有 `pages[0]` 一处）。
   */
  merge_pdf?: { pages: ExportOriginalSource[] }
  /** 样式检查报告的前半份（检查结果）；服务端补上版本、时间与产物事实 */
  style_check_report?: Record<string, unknown>
  /**
   * 产物检查政策（ADR 0068，D08）。**不带 = standard**（老客户端等价）：必需项只有
   * 完整性与核心尺寸；`strict` 按 `profile_id` 指向的出版规范取阈值，必需项失败
   * **或无法核验**都不发布那一项。规范 id 不认识 → `bad_inspection`，不退默认。
   */
  inspection?: { mode: 'standard' | 'strict'; profile_id?: string | null }
}

/** 一项检查的四值判据：`unknown` **不是** `verified`（不得画成绿） */
export type ArtifactCheckVerdict = 'verified' | 'failed' | 'unknown' | 'not_applicable'

/**
 * 服务端重新打开封口产物量出来的事实（`rendercore/inspector.summary()` 的投影，ADR 0068）。
 * `checks` 是逐项四值；`required` 是这次政策下的必需项；`verdict` 是政策结论
 * （被拒的那一项不会出现在 `done` 里，它带着 `artifact_rejected` 走失败分支）。
 */
export interface ArtifactManifestSummary {
  manifest_version: number
  format: string
  sha256: string | null
  bytes: number | null
  policy: 'standard' | 'strict'
  verdict: 'accepted' | 'rejected'
  required: string[]
  checks: Record<string, ArtifactCheckVerdict>
  notes: string[]
  /** 「留意」：不是失败、照常交付，但投稿时可能被退或有更好的做法（Type 3 字体、有脚本的图整张是位图）；老服务端没有 */
  advisories?: ArtifactAdvisory[]
  carrier?: string | null
  size_pt?: [number, number] | null
  px?: [number, number] | null
  dpi?: number | [number, number] | null
  fonts_used?: string[]
  plan_identity?: string | null
  backend?: string | null
  /** SVG 里的文字确实被画成了轮廓（不能再当文字编辑）；只有后端明确报了才是 true，老服务端没有 */
  text_outlined?: boolean
  /** 四身份（U09，ADR 0070）：semantic / render / artifact / run 并列，谁也不含谁；旧后端没有 RenderPlan 时前两个是 null */
  identity?: ArtifactIdentity | null
  /** 来源：源产物公开身份、回执公开事实、节点表（U09）；老服务端没有 */
  provenance?: ArtifactProvenance | null
  /** 成品实测字号（`checks.text_size` 的依据，ADR 0203）：原因码 + 量到的最小字号 + 规范下限；老服务端没有 */
  text_size?: ArtifactTextSize | null
}

export interface ArtifactTextSize {
  /** `below_min` / `ok` / `no_threshold` / `not_observed` / `budget` / `no_reader` / `no_text` / `unmeasured_runs` */
  reason: string
  min_pt: number | null
  floor_pt: number | null
}

export interface ArtifactAdvisory {
  /** 闭集：`lib/artifactInspection.ADVISORY_CODES` */
  code: string
  /** `type3_fonts`：用到的 Type 3 字体名（至多 5 个） */
  fonts?: string[]
  /** `scripted_raster`：整张嵌成位图、却有脚本的图（项目内相对 id，至多 5 个） */
  panels?: string[]
  /** 全部个数（`fonts` / `panels` 只带前几个） */
  count?: number
}

export interface ArtifactIdentity {
  identity_version: number
  semantic: string | null
  render: string | null
  artifact: string | null
  run: string | null
}

export interface ArtifactProvenance {
  sources: {
    source_id: string
    origin: 'execution' | 'static' | 'declarative'
    kind: string
    bytes_sha256: string
    receipt_identity: string | null
    patch_hash: string | null
    render_revision?: string
  }[]
  execution_receipts: string[]
  receipts: ArtifactReceiptFacts[]
  nodes: Record<string, unknown>[]
  nodes_truncated: boolean
}

/** 回执的公开事实（`receipt.public_facts()`）：版本号与结论，没有路径 */
export interface ArtifactReceiptFacts {
  receipt_identity: string
  receipt_id: string
  /** Explicit file evidence captured during this execution; not whole-input coverage. */
  captured_inputs?: { version: 1; revision: string }
  completeness: 'complete' | 'partial'
  runtime_rejected: string | null
  pid_check: string | null
  control_plane: string
  python_source: string
  generation: number
  source_revision: string
  python_version: string | null
  python_implementation: string | null
  platform: string | null
  machine: string | null
  packages: Record<string, string>
  cwd_origin: string | null
  observation: string | null
  /** safe 档的执行保真度（V2 PR3a，`receipt.project_fidelity`）：闭集枚举 + 计数，没有路径；native / 老 worker 没有 */
  fidelity?: {
    level: 'deviated' | 'suspect' | 'none_observed'
    blocked: { op: string; kind: string; count: number }[]
    intercepted: { op: string; kind: string; count: number }[]
    signals: { kind: string; via: string; count: number }[]
    unobserved: string[]
  } | null
  binding: { revision: string | null; matched: boolean | null; changed: number; unobserved: number }
}

/** 有界的阶段轨迹（U09，ADR 0071）：坏在哪一步就停在哪一步；不记内容 */
export interface ExportTrace {
  trace_version: number
  events: { phase: string; at_ms: number; outcome: 'ok' | 'failed' | 'cancelled'; code?: string; facts?: Record<string, unknown> }[]
  limit: number
  truncated: boolean
  dropped: number
  current_phase: string | null
  failed_phase: string | null
  failed_code: string | null
}

/** 一件产出。**成功与失败是同一个结构**——失败项也要出现在清单里 */
export interface ExportOutput {
  format: string
  name: string | null
  url: string | null
  bytes: number | null
  dimensions: { px: [number, number] | null; mm: [number, number] | null }
  /** 这一份是不是真矢量。**PNG 恒 false**（不得伪称矢量） */
  vector: boolean
  status: 'done' | 'failed'
  replaced: boolean
  error: { code: string; params: Record<string, unknown> } | null
  /**
   * 有限产物验证的结果（ADR 0068）。没有 = 这一项**没核验过**（老服务端、检查器没跑），
   * 界面按「未核验」画，不按通过画；`verified` 之外的任何值都不许画成绿。
   */
  manifest?: ArtifactManifestSummary | null
  /** 打开成品量出来的色彩模式；只有要求转 CMYK 的作业带（ADR 0256） */
  color_space?: 'cmyk' | 'rgb'
  /** 修改后的 .py（`format: 'script'`）写进去了什么；别的产物没有这个键（ADR 0171） */
  script_report?: ExportScriptReport
}

export interface ExportScriptReport {
  /** 写进脚本的调整条数 */
  written: number
  /** 没写进去的调整：新脚本跑出来不含它们 */
  skipped: { gid: string; prop: string; label: string }[]
}

export type ExportJobStatus =
  | 'pending'
  | 'running'
  | 'done'
  | 'partial'
  | 'failed'
  | 'cancelled'
  | 'conflict'
  | 'unknown'

/** 渲染计划 problems 的结构化形态（后端 `warning_items`）：界面按 `code` 取文案，`message` 只用来与 `warnings` 里的原句配对 */
export interface ExportWarningItem {
  code: string
  object_id?: string
  chars?: string[]
  font?: string
  reason?: string
  message: string
}

export interface ExportJob {
  job_id: string
  status: ExportJobStatus
  request?: Record<string, unknown>
  outputs: ExportOutput[]
  warnings: string[]
  /** 老服务端没有 */
  warning_items?: ExportWarningItem[]
  /** `overwrite: 'ask'` 撞上已有文件时，撞的是哪几个名字 */
  conflicts: string[]
  export_dir?: string
  document_revision?: string | null
  progress?: { phase: string; step: number; total: number }
  /** 阶段轨迹（U09）；老服务端没有 */
  trace?: ExportTrace
  timing?: { started_at: number | null; finished_at: number | null; elapsed_ms: number | null }
  error: { code: string; params: Record<string, unknown>; recoverable: boolean } | null
  /** 旧契约的投影（老标签页与 CI 脚本读它）；新界面读 outputs */
  files?: { name: string; url: string }[]
}

async function requireExportArtifactAck(req: ExportRequest, pj: string | null): Promise<void> {
  const sources = req.scope === 'original'
    ? req.original ? [{...req.original,id:req.original.figure_id}] : []
    : req.canvas?.objects.filter(o=>o.type==='panel') ?? []
  const guarded = sources.filter(o=>o.source_policy !== undefined || o.expected_source !== undefined)
  if (!guarded.length) return
  const checked = await validateExport(req, pj)
  for (const s of guarded) {
    const context = verifiedSource(checked.artifact_sources?.[s.id], s.id, s.source_policy ?? FIGSIZE_SOURCE_POLICY)
    if (!s.expected_source || context.bytesSha256 !== s.expected_source.bytes_sha256 || context.sizeBytes !== s.expected_source.size_bytes) throw new ArtifactValidationError('source_changed')
  }
}

/** 同步导出（一次请求出完）。桌面/浏览器/内嵌三条路都发同一个结构。 */
export const exportFigure = async (req: ExportRequest) => {
  const pj = currentProjectId()
  await requireExportArtifactAck(req, pj)
  return jsonFetch<ExportJob>('/api/export', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(req),
  }, pj)
}

/** 起一个后台导出作业，立刻回 job_id；进度经 SSE `export.progress`。 */
export const startExport = async (req: ExportRequest) => {
  const pj = currentProjectId()
  await requireExportArtifactAck(req, pj)
  return jsonFetch<ExportJob>('/api/export/start', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(req),
  }, pj)
}

/** 作业当前状态（SSE 断了之后的补拉）。 */
export const exportState = (jobId: string) =>
  jsonFetch<ExportJob>(`/api/export/state?job_id=${encodeURIComponent(jobId)}`)

/** 取消。回的是「有没有这个作业可取消」，不是「已经取消了」。 */
export const cancelExport = (jobId: string) =>
  jsonFetch<{ cancelling: boolean }>('/api/export/cancel', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ job_id: jobId }),
  })

export interface ExportValidation {
  /** 每个面板 × 每种格式的来源（后端 `engine/exportroute.py`）；旧后端 / 算不出时缺 */
  route?: ExportRoute
  artifact_sources?: Record<string, unknown>
  ok: boolean
  /** 会撞上的已有文件名 */
  conflicts?: string[]
  writable?: boolean
  ppi_applies?: boolean
  names?: Record<string, string>
  error?: { code: string; params: Record<string, unknown>; message: string }
}

/** 真的开始之前能看出来的问题：重名、目录写不写得了、PPI 有没有意义。 */
export const validateExport = (req: ExportRequest, pj?: string | null) =>
  jsonFetch<ExportValidation>('/api/export/validate', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(req),
  }, pj)

/* --------------------------- 标注公式排版（ADR 0152 PR 4） --------------------------- */

/**
 * 一个公式的排版结果：em 单位、基线 y = 0、**y 向上**的轮廓段（M / L / C / Z）与盒子；
 * 或排不出来的原因。与导出读同一份（`engine/mathtypeset.py`），所以画布与 PDF 逐点相同。
 */
export interface MathBox {
  ok: boolean
  width?: number
  ascent?: number
  descent?: number
  segments?: (string | number)[][]
  error?: string
}

/** 一次最多排几条（与后端 `MATHTEXT_MAX_ITEMS` 同值） */
export const MATHTEXT_MAX_ITEMS = 64

/* ----------------------- 原图字体在本机的状态（ADR 0164） ----------------------- */

/** `state`：`ok` 或 `lib/sourceFont.SOURCE_FONT_REASONS` 里的一个（后端 `sourcefont.REASONS`） */
export const fetchSourceFontStatus = (fonts: { sha256: string; face: number }[]) =>
  jsonFetch<{ ok: boolean; results: { sha256: string; face: number; state: string }[] }>(
    '/api/source-fonts/status',
    {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ fonts }),
    },
  )

/** 这台机器上画布文字能用的字体（ADR 0169）；`state: 'scanning'` 时清单还不全，过一会儿再问。 */
export const fetchSourceFontCatalog = () =>
  jsonFetch<{ ok: boolean; state: 'ready' | 'scanning' } & FontCatalog>('/api/source-fonts/catalog')

/** 本机上这张脸的字节（单脸 sfnt）；只给预览加载用，不供禁止嵌入的脸。失败抛错（调用方退回批准族）。 */
export const fetchSourceFontBytes = async (sha256: string, face: number): Promise<ArrayBuffer> => {
  const res = await fetch(apiUrl(`/api/source-fonts/${sha256}/${face}`), withProject())
  if (!res.ok) throw new Error(`source font HTTP ${res.status}`)
  return res.arrayBuffer()
}

/** 外部 SVG 导入（ADR 0189）：后端 `rendercore/svgimport` 的结果。`unsupported` 非空 = 有做不准的东西，整个当图片放 */
export interface SvgImportResult {
  ok: boolean
  error?: string
  objects?: unknown[]
  size_mm?: [number, number]
  unsupported?: Record<string, number>
}
export const importSvg = (svg: string) =>
  jsonFetch<SvgImportResult>('/api/svg/import', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ svg }),
  })

/** 复制为 SVG（ADR 0189）：导出 SVG 的同一个写入器写出来的一段 SVG 文本 */
export const copyAsSvg = (objects: ExportObject[], w_mm: number, h_mm: number) =>
  jsonFetch<{ ok: boolean; svg?: string; error?: string }>('/api/svg/copy', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ objects, w_mm, h_mm }),
  })

/** 文字转轮廓（ADR 0189）：每个文字对象一份结果，路径对象是页面 mm、不带 id */
export interface TextOutlineResult {
  ok: boolean
  /** 路径文字另带 `auto_offset_pt`：自动离线算出来是多少（ADR 0190） */
  results: ({ paths: unknown[]; auto_offset_pt?: number; overflow?: boolean } | { error: string })[]
}
export const outlineText = (objects: ExportObject[]) =>
  jsonFetch<TextOutlineResult>('/api/text/outline', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ objects }),
  })

export const typesetMath = (items: { src: string; family: string }[]) =>
  jsonFetch<{ ok: boolean; results: MathBox[] }>('/api/mathtext', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ items }),
  })

/* --------------------------- 可复现项目包 ---------------------------------- */

export const CHART_PACKAGE_FORMAT = 'v4'

export interface PackageResult {
  name: string
  /** 包实际写入的文件夹（后端选定的导出文件夹）；旧后端没有这一项 */
  dir?: string
  url: string
  assets: number
  missing: string[]
  chart_sources?: number
  document_format?: typeof CHART_PACKAGE_FORMAT
  missing_chart_sources?: string[]
  execution_coverage?: {
    state: 'incomplete' | 'complete'
    issues: { script: string; reason: string }[]
  }
}

export const createPackage = (
  stem: string,
  doc: FigureDocument | ProjectDocument,
  settings: Record<string, unknown>,
  opts?: {
    pj?: string | null
    canvasId?: string
    canvasIds?: readonly string[]
    includeOriginProjects?: boolean
  },
) =>
  jsonFetch<PackageResult>('/api/package', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({
      stem, doc, settings,
      canvas_id: opts?.canvasId,
      canvas_ids: opts?.canvasIds,
      include_origin_projects: opts?.includeOriginProjects,
    }),
  }, opts?.pj)

export interface PackageOpenResult {
  /** 旧包 schema 2 / 新包 schema 3 / 带计算图表的 schema 4；switchDocument 统一迁移 */
  doc: FigureDocument | ProjectDocument
  manifest: {
    created_at?: string
    figures_dir?: string
    page?: unknown
    export_settings?: Record<string, unknown>
    scripts?: string[]
  }
  /** 当前图库缺失的素材 id */
  missing: string[]
  /** 存在但内容与打包时不一致（sha1 漂移） */
  drifted: string[]
  /**
   * schema 4 的来源附件没能装进当前项目（包损坏 / 项目只读）：这次包不完整，
   * 打开入口明确报告失败。缺省 = 旧后端没有提供此事实。
   */
  missing_chart_sources?: string[]
  /** 后端逐面板核实的完整附件引用，只有这些面板免于普通素材重链接。 */
  verified_chart_sources?: ChartSourceRef[]
}

/**
 * 把一个文件作为素材放进当前项目文件夹（ADR 0176，`POST /api/assets/import`）。
 * 后端按**内容**判类型、清洗文件名、同名同内容复用 / 异内容改名、不覆盖；`id` 与 `/api/panels` 的素材 id 同一个值。
 * `pj` = 发起那一刻的项目（切项目的窗口里文件绝不写进别的项目）。
 */
export interface ImportedChart {
  /** 自包含 SVG 通过冷重放后才有。/2 的框来自这次重放，呈现来自 v3 包。 */
  computed_frame?: ComputedRenderFrame
  presentation?: ChartPresentation
  chart_source?: ChartSourceRef
  origin_source?: PanelObject['originProject']
  /** `overrides` 是原图自带的样式（Origin 导入），不是用户改的 */
  from_origin?: boolean
  /** 可编辑 SVG 带回来的图自带样式：`overrides` 里与它相同的不算用户改的 */
  source_overrides?: PanelOverride[]
  chart: PanelChartState
  overrides: PanelOverride[]
  omissions: string[]
  /** 只打开了一个图层时，页面里没打开的层数。 */
  hidden_layers?: number
}

export interface ImportedAsset {
  imported_chart?: ImportedChart
  id: string
  name: string
  file: string
  kind: 'pdf' | 'svg' | 'raster'
  /** 项目里已有内容相同的文件，没有写第二份 */
  reused: boolean
  /** 同名异内容：自动改成了 `名 (2).ext` */
  renamed: boolean
  bytes: number
}

/** Recover a page-local preview only when the batch identifies one submitted panel. */
export function originCopyPageError(err: unknown, pages: PanelObject[]) {
  if (!(err instanceof ApiError) || err.status !== 409 || err.body.code !== 'origin_copy_page_failed') return null
  const params = err.body.params as { page?: unknown; reason?: unknown; cause?: unknown } | undefined
  if (typeof params?.page !== 'string' || !params.page || typeof params.reason !== 'string' ||
    !params.cause || typeof params.cause !== 'object' || Array.isArray(params.cause)) return null
  const owners = pages.filter(p => p.originProject?.page === params.page)
  if (owners.length !== 1) return null
  return { panel: owners[0], cause: new ApiError(err.message, err.status, {
    code: params.reason, params: params.cause,
  }, err.diagnosticRef) }
}

export function originSolidTextEdits(err: unknown): PanelOverride[] | null {
  if (!(err instanceof ApiError) || err.status !== 409 || err.body.code !== 'origin_copy_text_opacity') return null
  const patches = (err.body.params as { patches?: unknown } | null)?.patches
  if (!Array.isArray(patches) || !patches.length || patches.length % 2) return null
  const seen = new Set<string>()
  const out: PanelOverride[] = []
  for (let i = 0; i < patches.length; i += 2) {
    const color = patches[i]
    const reset = patches[i + 1]
    // 文字本身（color + alpha）或带边框的文字底框（bbox_facecolor + bbox_alpha）
    const box = color?.prop === 'bbox_facecolor'
    if (!color || !reset || typeof color.gid !== 'string' ||
      !/^(?:axes_\d+\.[xy]label|fig\.texts_\d+)$/.test(color.gid) || seen.has(`${color.gid} ${color.prop}`) ||
      (!box && color.prop !== 'color') || typeof color.value !== 'string' ||
      !(/^#[a-f0-9]{6}$/i.test(color.value) || (box && color.value === 'none')) ||
      reset.gid !== color.gid || reset.prop !== (box ? 'bbox_alpha' : 'alpha') || reset.value !== 1) return null
    seen.add(`${color.gid} ${color.prop}`)
    out.push({ gid: color.gid, prop: color.prop, value: color.value }, { gid: color.gid, prop: reset.prop, value: 1 })
  }
  return out
}

export function originLegendLayoutEdits(err: unknown): PanelOverride[] | null {
  if (!(err instanceof ApiError)) return null
  const heading = err.body.code === 'origin_copy_legend_title'
  if (err.status === 409 && (heading || err.body.code === 'origin_copy_legend_frame')) {
    const patches = (err.body.params as LegendPreview | null)?.patches
    if (!Array.isArray(patches) || !patches.length) return null
    return patches.every(p => {
      if (!p || typeof p.gid !== 'string' || !/^axes_\d+\.legend$/.test(p.gid)) return false
      if (heading) return p.prop === 'title_fontsize' && Number.isFinite(p.value) && p.value >= 3 && p.value <= 200
      if (p.prop === 'frame_linewidth') return Number.isFinite(p.value) && p.value >= 0 && p.value <= 4
      return (p.prop === 'facecolor' || p.prop === 'edgecolor') &&
        typeof p.value === 'string' && /^#[a-f0-9]{6}$/i.test(p.value)
    }) ? patches.map(({ gid, prop, value }) => ({ gid, prop, value })) : null
  }
  const size = err.body.code === 'origin_copy_legend_size'
  if (!size && err.body.code !== 'origin_copy_legend_layout') return null
  return legendPreviewEdits(err.body.params as LegendPreview | null, size)
}

type LegendPreview = { patches?: unknown; sample_layouts?: unknown; legend_scales?: unknown; half_point_legends?: unknown }

function legendPreviewEdits(params: LegendPreview | null, size: boolean): PanelOverride[] | null {
  const patches = params?.patches
  if (!Array.isArray(patches) || !patches.length) return null
  const scales = params?.legend_scales
  if (scales !== undefined && (!scales || typeof scales !== 'object' || Array.isArray(scales))) return null
  const halves = params?.half_point_legends ?? []
  if (!Array.isArray(halves) || !halves.every(gid => typeof gid === 'string' && scales && Object.hasOwn(scales, gid))) return null
  return patches.every(p => {
    if (!p || typeof p.gid !== 'string') return false
    // 旧版导入时没写明字体的图例项，更新时补上应用字体
    if (!size && p.prop === 'fontfamily') return /^axes_\d+\.legend\.texts_\d+$/.test(p.gid) && typeof p.value === 'string'
    if (!size) {
      if (!/^axes_\d+\.legend$/.test(p.gid)) return false
      if (p.prop === 'facecolor' || p.prop === 'edgecolor') return typeof p.value === 'string' && /^(none|#[0-9a-f]{6})$/i.test(p.value)
      if (p.prop === 'frame_rounded' || p.prop === 'frameon') return typeof p.value === 'boolean'
      if (p.prop === 'framealpha') return Number.isFinite(p.value) && p.value >= 0 && p.value <= 1
      if (p.prop === 'frame_linewidth' || p.prop === 'borderpad') return Number.isFinite(p.value) && p.value >= 0
    }
    if (!/^axes_\d+\.legend$/.test(p.gid)) return false
    if (size || (params?.sample_layouts && p.prop === 'fontsize')) {
      if (typeof p.value !== 'number' || !Number.isFinite(p.value) || p.value < 0 || p.value > 32767) return false
      const scale = (scales as Record<string, unknown> | undefined)?.[p.gid]
      if (scale === undefined) return p.prop === 'fontsize' && Number.isInteger(p.value * 2) && p.value >= 1
      if (typeof scale !== 'number' || !Number.isFinite(scale) || scale <= 0 || scale > 100) return false
      const matches = (nominal: number) => Math.abs(nominal * scale - p.value) <= 2 * Number.EPSILON * p.value
      if (p.prop === 'frame_linewidth') {
        const units = Math.round(p.value / scale * 500)
        return units <= 65535 && matches(units / 500)
      }
      const step = halves.includes(p.gid) ? 0.5 : 1
      const nominal = Math.round(p.value / scale / step) * step
      return p.prop === 'fontsize' && nominal >= step && nominal <= 32767 && matches(nominal)
    }
    if (p.prop === 'ncol') return Number.isInteger(p.value) && p.value >= 1 && p.value <= 6
    if (p.prop === 'columnspacing') return Number.isFinite(p.value) && p.value >= 0 && p.value <= 6
    if (p.prop === 'loc_frac') return Array.isArray(p.value) && p.value.length === 2 && p.value.every(Number.isFinite)
    return ['handlelength', 'handletextpad', 'labelspacing'].includes(p.prop) && Number.isFinite(p.value) && p.value >= 0
  }) ? patches.map(({ gid, prop, value }) => ({ gid, prop, value })) : null
}

function originAxisFontDefault(p: PanelOverride) {
  const ticks = /^axes_\d+\.[xy]ticks$/.test(p.gid)
  const bar = /^axes_\d+\.colorbar$/.test(p.gid)
  if (ticks && p.prop === 'fontfamily') return typeof p.value === 'string' && p.value.trim().length > 0
  if (ticks && p.prop === 'weight') return p.value === 'bold'
  if (ticks && p.prop === 'style') return p.value === 'italic'
  if (bar && p.prop === 'tick_color') return typeof p.value === 'string' && /^#[0-9a-f]{6}$/i.test(p.value)
  if (typeof p.value !== 'number' || !Number.isFinite(p.value) || p.value <= 0 || p.value > 32767) return false
  return bar ? p.prop === 'tick_fontsize' : (ticks || /^axes_\d+\.(?:zticks|[xy]label)$/.test(p.gid)) && p.prop === 'fontsize'
}

// Mirror svgchart._scaffold_legends. Only the first key on an axis receives
// axes_N.legend. Keys spanning separate axes belong to the figure unless anchored.
function originAxisLegends({ model, binding }: PanelChartState) {
  const result = new Map<string, ChartLegendBinding>()
  if (!binding.legend?.length) return result
  const hosts = new Map(model.axes.map(ax => [ax.id, ax.right_y_of ?? ax.id]))
  const series = new Map(model.series.map(s => [s.id, hosts.get(s.axes)]))
  for (const key of binding.legend) {
    let owner = key.axes
    if (!owner) {
      const samples = new Set(key.entries.flatMap(e => e.series ? [series.get(e.series)] : []))
      if (samples.size > 1) continue
      owner = samples.size ? [...samples][0] : model.axes[0].id
    }
    if (owner && !result.has(owner)) result.set(owner, key)
  }
  return result
}

/** 预览补丁里哪些地址给的是原图自己读出来的值（其余是按用户修改算出来的） */
export function originPreviewOriginals(err: unknown): { gid: string; prop: string }[] {
  const list = err instanceof ApiError ? (err.body.params as { original?: unknown } | null)?.original : null
  return Array.isArray(list) ? list.filter((p) => typeof p?.gid === 'string' && typeof p.prop === 'string') : []
}

export function originSourceLayoutEdit(err: unknown, fileId: string, previous?: PanelChartState): {
  chart: PanelChartState
  source: ChartSourceRef
  patches: PanelOverride[]
  resetLegendAnchors?: Set<string>
  resetAnnotations?: Set<string>
} | null {
  if (!(err instanceof ApiError)) return null
  const annotations = err.body.code === 'origin_copy_annotation_layout'
  const symbols = err.body.code === 'origin_copy_symbol_layout'
  if (!annotations && !symbols && err.body.code !== 'origin_copy_drawing_layout' && err.body.code !== 'origin_copy_axis_layout') return null
  const grid = err.body.code === 'origin_copy_axis_layout'
  const data = err.body.params as { chart?: PanelChartState; source?: ChartSourceRef; patches?: PanelOverride[]; reset_legend_anchors?: unknown; reset_annotations?: unknown } | null
  const chart = data?.chart, source = data?.source, patches = data?.patches
  if (!chart || !source || source.schema !== 1 || source.sourceId !== fileId || !/^[a-f0-9]{64}$/.test(source.bytesSha256) ||
    !Number.isSafeInteger(source.sizeBytes) || source.sizeBytes <= 0 || !validateChartModel(chart.model).ok ||
    source.sceneDigest !== chart.model.scene_digest || !validateChartBinding(chart.binding, chart.model).ok ||
    !Array.isArray(patches)) return null
  const legends = originAxisLegends(chart)
  const measured = new Set<string>()
  const before = previous?.model
  const samePlots = before && before.data_digest === chart.model.data_digest && before.scene_digest === source.sceneDigest &&
    before.series.length === chart.model.series.length && before.series.every((old, i) => {
      const s = chart.model.series[i]
      return s.id === old.id && s.kind === old.kind && s.axes === old.axes && s.x === old.x && s.y === old.y
    })
  // A restored symbol and a scaled text box can live in different layers.
  // Only the same free legend may adopt its native anchor on another layer.
  const inherited = new Set<string>()
  if ((annotations || symbols) && samePlots && previous) {
    const old = originAxisLegends(previous)
    for (const [axis, key] of legends) {
      const prior = old.get(axis)
      if (key.anchor && prior?.id === key.id && !prior.anchor) inherited.add(axis)
    }
  }
  const withLegendSettings = (axes: Set<string>, settings: PanelOverride[]) => {
    const owners = new Set(chart.model.axes.flatMap((axis, i) =>
      axes.has(axis.id) && legends.get(axis.id)?.anchor ? [`axes_${i}.legend`] : []))
    if (settings.length && (!legendPreviewEdits({ ...data, patches: settings, sample_layouts: true }, false) ||
        !settings.every(p => owners.has(p.gid.split('.texts_')[0]) ||
          (measured.has(p.gid) && ['handlelength', 'handletextpad', 'labelspacing', 'loc_frac'].includes(p.prop))))) return null
    const resets = data?.reset_legend_anchors ?? []
    if (!Array.isArray(resets) || !resets.every(gid => owners.has(gid))) return null
    return { chart, source, patches, ...(resets.length ? { resetLegendAnchors: new Set<string>(resets) } : {}) }
  }
  if (symbols) {
    const groups = new Set(chart.model.series.flatMap(s => (s.kind === 'scatter' || (s.kind === 'line' && !s.bar_anchor && s.style?.marker)) &&
      s.style_sources?.markersize && s.style_sources.markersize === s.style_sources.linewidth ? [s.axes] : []))
    // Older imports could link a whole layer even when each scatter owns
    // its pen. Only the same worksheet and the same plots may detach it.
    if (samePlots) {
      const owners = new Map(before.series.filter(s => s.kind === 'scatter').map(s => [s.id, s.axes]))
      chart.model.series.forEach((s, i) => {
        const prior = before.series[i], old = prior.style_sources
        const detached = s.kind === 'scatter' && old?.markersize && old.markersize === old.linewidth &&
          !s.style_sources?.markersize && !s.style_sources?.linewidth && s.style?.marker &&
          s.style.markersize !== undefined && s.style.linewidth !== undefined && owners.get(old.markersize) === s.axes
        const open = (s.kind === 'scatter' || s.kind === 'line') && s.style?.marker &&
          s.style.marker === prior.style?.marker && (
            (!prior.style.markerfacecolor && s.style.markerfacecolor === '#FFFFFF') ||
            (s.style.markerfacecolor === prior.style.markerfacecolor && !prior.marker_geometry &&
              s.marker_geometry?.some(m => m.shape === s.style?.marker && m.interior === 'open'))
          )
        if (detached || open) groups.add(s.axes)
      })
      // Restoring a linked label can change the measured gap even in a
      // freely positioned legend. It never authorizes resetting the anchor.
      chart.model.axes.forEach((axis, i) => {
        if (groups.has(axis.id) && legends.get(axis.id)?.entries.some(e => e.worksheet_label)) measured.add(`axes_${i}.legend`)
      })
    }
    return err.status === 409 && groups.size ? withLegendSettings(new Set([...groups, ...inherited]), patches) : null
  }
  if (annotations) {
    // Numbered notes can shift when one of them becomes a legend. The
    // backend has checked the previous defaults against the displayed page.
    const ids = data?.reset_annotations
    const annotation = (gid: unknown) => typeof gid === 'string' &&
      /^(?:fig\.texts_\d+|axes_\d+\.(?:legend(?:\.texts_\d+)?|tables_\d+))$/.test(gid)
    if (err.status !== 409 || (!chart.binding.legend?.length && !chart.model.tables?.length) ||
      !Array.isArray(ids) || !ids.every(annotation)) return null
    if (data?.reset_legend_anchors !== undefined) {
      if (!inherited.size || ids.length) return null
      const layout = withLegendSettings(inherited, patches)
      return layout && { ...layout, resetAnnotations: new Set<string>() }
    }
    const valid = patches.every(p => {
      if (!p || !annotation(p.gid)) return false
      if (p.prop === 'text') return validOriginCaptions([p], chart)
      const note = /^fig\.texts_(\d+)$/.exec(p.gid)
      if (note) {
        if (!chart.model.texts?.[Number(note[1])]) return false
        if (p.prop === 'visible') return typeof p.value === 'boolean'
        if (p.prop === 'fontfamily') return typeof p.value === 'string' && p.value.length > 0
        if (p.prop === 'rotation') return Number.isFinite(p.value)
        if (p.prop === 'fontsize') return typeof p.value === 'number' && p.value > 0 && p.value <= 32767
        return p.prop === 'pos_frac' && Array.isArray(p.value) && p.value.length === 2 && p.value.every(Number.isFinite)
      }
      const axis = chart.model.axes[Number(p.gid.split('.')[0].slice(5))]
      if (!axis) return false
      const table = /\.tables_(\d+)$/.exec(p.gid)
      if (table) return p.prop === 'visible' && typeof p.value === 'boolean' &&
        !!chart.model.tables?.filter(t => (t.axes ?? chart.model.axes[0].id) === axis.id)[Number(table[1])]
      const row = /\.texts_(\d+)$/.exec(p.gid)
      const key = legends.get(axis.id)
      if (!key || (row && !key.entries.some(e => e.index === Number(row[1])))) return false
      return p.prop === 'visible' ? typeof p.value === 'boolean' : !!legendPreviewEdits({ ...data, patches: [p], sample_layouts: true }, false)
    })
    return valid ? { chart, source, patches, resetAnnotations: new Set<string>(ids) } : null
  }
  if (grid) {
    if (validOriginCaptions(patches, chart) && (chart.model.series.some(s => s.row_x_start !== undefined) ||
      chart.model.axes.some(ax => Object.values(ax.log_ticks ?? {}).some(t => t?.linear_region || t?.linear_break)))) return { chart, source, patches }
    const [matrix] = chart.model.series
    const frame = chart.model.axes[0]?.mirrored_axis_pens
    const guide = matrix?.cbar_node && matrix.image_spec?.colorbar_style?.label_cell && !matrix.image_spec.horizontal_endcap_pt
    if (chart.model.axes.length === 1 && chart.model.series.length === 1 && matrix.kind === 'image' && (guide || frame)) {
      const linkedPen = (p: PanelOverride) => {
        if (p.gid !== 'axes_0' || !frame) return false
        const side = /^spine_(top|bottom|left|right)(?:_(color|linewidth))?$/.exec(p.prop)
        if (!side) return false
        const [near, far, pen] = side[1] === 'top' || side[1] === 'bottom'
          ? ['bottom', 'top', frame.x] as const : ['left', 'right', frame.y] as const
        if (!pen) return false
        if (side[2] === 'color') return typeof p.value === 'string' && /^#[0-9a-f]{6}$/i.test(p.value)
        if (side[2] === 'linewidth') return typeof p.value === 'number' && Number.isFinite(p.value) && p.value >= 0
        return side[1] === (pen.source === 'near' ? far : near) && typeof p.value === 'boolean'
      }
      return patches.every(p => p && (linkedPen(p) || guide && (p.gid === 'axes_1.colorbar' || p.gid === 'axes_1.yticks') && originAxisFontDefault(p)))
        ? { chart, source, patches } : null
    }
    // Older Cartesian panels stored nominal widths beside the scaled text.
    // Only restore physical sizes for the axes present on this source page.
    // Child tick axes follow the data axes and colour bars in renderer order.
    const rulers = new Map<string, ChartAxes>()
    let child = chart.model.axes.length + chart.model.series.filter(s => s.cbar_node).length
    for (const ax of chart.model.axes) {
      for (const dim of ['x', 'y'] as const) {
        if (ax.secondary_ticks?.[dim]) rulers.set(`axes_${child++}.${dim}ticks`, ax)
      }
      if (ax.tick_label_table) child++
    }
    const axisSizes = patches.filter(p => typeof p?.gid === 'string' && !p.gid.includes('.legend'))
    const legendSizes = patches.filter(p => typeof p?.gid === 'string' && p.gid.includes('.legend'))
    if (axisSizes.length && axisSizes.length + legendSizes.length === patches.length && axisSizes.every(p => {
      if (!p || typeof p.gid !== 'string' || typeof p.prop !== 'string' ||
          typeof p.value !== 'number' || !Number.isFinite(p.value) || p.value < 0) return false
      const match = /^axes_(0|[1-9]\d*)(?:\.([xy])(ticks|label))?$/.exec(p.gid)
      if (!match) return false
      const ruler = rulers.get(p.gid)
      const axis = ruler ?? chart.model.axes[Number(match[1])]
      if (!axis?.tick_marks || !axis.gridlines || axis.kind === 'ternary' || axis.polar) return false
      if (ruler) return p.prop === 'fontsize' ? p.value > 0 : /^(minor_)?(length|width)$/.test(p.prop)
      if (!match[2]) return /^spine_(top|bottom|left|right)_linewidth$/.test(p.prop)
      if (match[3] === 'ticks' && p.prop === 'minor_length') {
        const key = match[2] === 'x' ? 'x_minor' : 'y_minor'
        return !!axis.tick_geometry && !!axis.tick_marks[key]
      }
      return (match[3] === 'ticks' && p.prop === 'length') || (p.prop === 'fontsize' && p.value > 0)
    })) {
      return withLegendSettings(new Set(chart.model.axes.filter(axis => axis.tick_marks).map(axis => axis.id)), legendSizes)
    }
    const tickOwners = new Set(chart.model.axes.flatMap((ax, i) => ax.polar && 'radial_grid' in ax.polar ? [`axes_${i}.xticks`, `axes_${i}.yticks`] : []))
    const bottomText = new Set(chart.model.axes.flatMap((ax, i) =>
      ax.xlabel_tick_clearance?.offset_pt && !ax.xlabel_tick_clearance.alignment
        ? [`axes_${i}.xticks`, `axes_${i}.xlabel`] : []))
    const bottomFont = (p: PanelOverride) => p && bottomText.has(p.gid) &&
      p.prop === 'fontfamily' && typeof p.value === 'string' && p.value.length > 0
    const componentOwners = new Set(chart.model.axes.flatMap((ax, i) => ax.kind === 'ternary'
      ? Object.keys(ax.linear_ticks ?? {}).map(dim => `axes_${i}.${dim}ticks`) : []))
    const componentDefault = (p: PanelOverride) => componentOwners.has(p.gid) && (
      (p.prop === 'major_mode' && p.value === 'step') ||
      (p.prop === 'minor_visible' && typeof p.value === 'boolean') ||
      (p.prop === 'major_step' && typeof p.value === 'number' && Number.isFinite(p.value) && p.value > 0) ||
      ((p.gid.endsWith('.yticks') || p.gid.endsWith('.zticks')) && (
        (p.prop === 'fontsize' && typeof p.value === 'number' && Number.isFinite(p.value) && p.value > 0) ||
        (p.prop === 'color' && typeof p.value === 'string' && /^#[0-9a-f]{6}$/i.test(p.value)) ||
        (p.prop === 'fontfamily' && typeof p.value === 'string') ||
        (p.prop === 'weight' && p.value === 'bold') || (p.prop === 'style' && p.value === 'italic') ||
        (p.prop === 'format' && typeof p.value === 'string' && /^%\.[0-3]f$/.test(p.value))
      ))
    )
    const vertexCells = chart.model.series.some(s => s.ternary) && chart.model.texts?.some(t => t.font_cell_edge)
    // A restored pen is part of the axis model. No override should
    // replace an edit the user already has on that tick group.
    const tickPens = chart.model.axes.some(ax => ax.tick_geometry !== undefined || ax.spine_fill_links !== undefined ||
      Object.values(ax.tick_marks ?? {}).some(mark => mark?.color !== undefined) ||
      Object.keys(ax.tick_label_spines ?? {}).length > 0)
    if ((!tickOwners.size && !componentOwners.size && !((vertexCells || tickPens) && !patches.length) && !patches.some(bottomFont)) || !patches.every(p => p && (bottomFont(p) || componentDefault(p) || tickOwners.has(p.gid) && (
      (p.prop === 'major_mode' && ['auto', 'step'].includes(String(p.value))) ||
      (['major_step', 'fontsize', 'length'].includes(p.prop) && typeof p.value === 'number' && Number.isFinite(p.value) && p.value >= 0) ||
      ((p.prop === 'visible' || (p.prop === 'bbox_visible' && p.gid.endsWith('.xticks'))) && typeof p.value === 'boolean') ||
      (['fontfamily', 'color', 'weight', 'style'].includes(p.prop) && typeof p.value === 'string')
    )))) return null
  } else if (chart.model.axes.some(ax => ax.direction_arrows?.some(line => line.space)) ||
    (patches.some(p => p?.prop === 'text') && chart.model.axes.some(ax => ax.series_order))) {
    if (!validOriginCaptions(patches, chart)) return null
  } else if (!patches.every(p => p && /^axes_0\.(?:fill|lines)_\d+$/.test(p.gid) && p.prop === 'visible' && p.value === false)) return null
  return { chart, source, patches }
}

export function originLegendMetricEdit(err: unknown, chart: PanelChartState | undefined): PanelChartState | null {
  const legends = chart?.binding.legend
  if (!chart || !legends || !(err instanceof ApiError) || err.body.code !== 'origin_copy_legend_layout') return null
  const params = err.body.params as { typographic_legends?: unknown; sample_layouts?: unknown; patches?: unknown } | null
  const ids = params?.typographic_legends ?? []
  if (!Array.isArray(ids) || new Set(ids).size !== ids.length) return null
  const eligible = new Set(legends.filter(leg => !leg.label_metrics).map(leg => leg.id))
  if (!ids.every(id => eligible.has(id))) return null
  const layouts = params?.sample_layouts ?? {}
  if (!layouts || typeof layouts !== 'object' || Array.isArray(layouts)) return null
  const samples = new Map<string, Partial<ChartLegendBinding>>()
  for (const [id, layout] of Object.entries(layouts)) {
    const current = legends.find(leg => leg.id === id)
    if (!current || !layout || typeof layout !== 'object' || Array.isArray(layout)) return null
    const keys = Object.keys(layout)
    const replacesFrame = 'row_padding' in layout && current.row_padding !== undefined && (current.frame_outset ?? 0) > 0
      && 'frame_outset' in layout && layout.frame_outset === 0
    // 只许补旧面板没有的字段；例外是上面的外框换法，和把旧版读法给的色块高度换成工程里的实际高度
    if (!keys.length || !keys.every(k => k === 'rect'
      ? 'frame_outset' in layout && !('frame_outset' in current)
      : replacesFrame && (k === 'row_padding' || k === 'frame_outset') ||
        k === 'handle_height' && current.handle_height !== undefined ||
        ['anchor', 'handle_height', 'row_padding', 'frame_over_keys', 'frame_outset', 'column_layout', 'sample_ink', 'row_offset', 'sample_box'].includes(k) && !(k in current))) return null
    samples.set(id, layout)
  }
  if ((!ids.length && !samples.size) || !Array.isArray(params?.patches) || (params.patches.length && !originLegendLayoutEdits(err))) return null
  const legend = legends.map(leg => ({ ...leg, ...samples.get(leg.id), ...(ids.includes(leg.id) ? { label_metrics: 'typographic' as const } : {}) }))
  const binding = { ...chart.binding, legend }
  return validateChartBinding(binding, chart.model).ok ? { ...chart, binding } : null
}

export function originSectorSizeEdits(err: unknown): PanelOverride[] | null {
  if (!(err instanceof ApiError) || err.body.code !== 'origin_copy_sector_size') return null
  const patches = (err.body.params as { patches?: unknown } | null)?.patches
  if (!Array.isArray(patches) || !patches.length) return null
  return patches.every(p => p && typeof p.gid === 'string' &&
    /^axes_0\.(?:sector|ring_[1-9]\d?)_label_\d{1,7}$/.test(p.gid) &&
    p.prop === 'fontsize' && Number.isFinite(p.value) && p.value > 0 && p.value <= 1000)
    ? patches.map(({ gid, prop, value }) => ({ gid, prop, value })) : null
}

export function originAxisStyleEdits(err: unknown, chart?: PanelChartState): PanelOverride[] | null {
  if (!(err instanceof ApiError)) return null
  if (err.body.code === 'origin_copy_column_styles') {
    const patches = (err.body.params as { patches?: unknown } | null)?.patches
    if (err.status !== 409 || !chart || !Array.isArray(patches) || !patches.length) return null
    const { axes, series, dataset } = chart.model
    // Row annotations are only resolved on axes with one bar series.
    const rows = new Map<string, number>()
    for (const s of series) {
      if (s.kind === 'bar') rows.set(s.axes, rows.has(s.axes) ? 0 : dataset.columns[s.y]?.length ?? 0)
    }
    const seen = new Set<string>()
    const edits: PanelOverride[] = []
    for (const p of patches) {
      const match = typeof p?.gid === 'string' && /^axes_(0|[1-9]\d*)\.barseries_0\.bar_(0|[1-9]\d*)$/.exec(p.gid)
      if (!match || Number(match[2]) >= (rows.get(axes[Number(match[1])]?.id) ?? 0)) return null
      const hide = p.prop === 'visible' && p.value === false
      const color = (p.prop === 'facecolor' || p.prop === 'edgecolor') &&
        typeof p.value === 'string' && /^#[a-f0-9]{6}$/i.test(p.value)
      const key = p.gid + '.' + p.prop
      if ((!hide && !color) || seen.has(key)) return null
      seen.add(key)
      edits.push({ gid: p.gid, prop: p.prop, value: p.value })
    }
    return edits
  }
  if (err.body.code === 'origin_copy_minor_step') {
    const patches = (err.body.params as { patches?: unknown } | null)?.patches
    if (!Array.isArray(patches) || !patches.length) return null
    const seen = new Set<string>()
    const edits: PanelOverride[] = []
    for (const p of patches) {
      if (!p || typeof p.gid !== 'string' || !/^axes_\d+\.(?:[xyz]|z2)ticks$/.test(p.gid) || seen.has(p.gid) ||
        p.prop !== 'minor_step' || !Number.isFinite(p.value) || p.value <= 0) return null
      seen.add(p.gid)
      edits.push({ gid: p.gid, prop: p.prop, value: p.value })
    }
    return edits
  }
  if (err.body.code === 'origin_copy_scale_ticks') {
    const patches = (err.body.params as { patches?: unknown } | null)?.patches
    if (!Array.isArray(patches) || !patches.length || patches.length % 3) return null
    const seen = new Set<string>()
    const edits: PanelOverride[] = []
    for (let i = 0; i < patches.length; i += 3) {
      const [mode, step, ticks] = patches.slice(i, i + 3)
      const gid = mode?.gid
      if (typeof gid !== 'string' || !/^axes_\d+\.[xy]ticks$/.test(gid) || seen.has(gid) ||
        mode.prop !== 'major_mode' || mode.value !== 'fixed' ||
        step?.gid !== gid || step.prop !== 'major_step' || step.value !== 0 ||
        ticks?.gid !== gid || ticks.prop !== 'major_values' ||
        !Array.isArray(ticks.value) || !ticks.value.length || ticks.value.length > 1025 ||
        !ticks.value.every((v: number, j: number) => Number.isFinite(v) && (!j || v > ticks.value[j - 1]))) return null
      seen.add(gid)
      edits.push(...[mode, step, ticks].map(({ prop, value }) => ({ gid, prop, value })))
    }
    return edits
  }
  const font = err.body.code === 'origin_copy_axis_font'
  const width = err.body.code === 'origin_copy_scale_tick_width'
  const points = err.body.code === 'origin_copy_axis_points'
  if (!font && !width && !points && err.body.code !== 'origin_copy_scale_tick_length') return null
  const patches = (err.body.params as { patches?: unknown } | null)?.patches
  if (!Array.isArray(patches) || !patches.length) return null
  return patches.every(p => {
    if (!p || typeof p.gid !== 'string') return false
    if (font) {
      const label = /^axes_(\d+)\.texts_(\d+)$/.exec(p.gid)
      if (!label) return originAxisFontDefault(p)
      if (!chart || p.prop !== 'fontsize' || !Number.isInteger(p.value) || p.value < 1 || p.value > 256) return false
      const axis = chart.model.axes[Number(label[1])]
      const strip = axis && chart.model.series.find(s => s.axes === axis.id && s.bridge?.panel_header)?.bridge
      const groups = strip?.group_column && chart.model.dataset.columns[strip.group_column]
      return !!groups && Number(label[2]) < new Set(groups).size
    }
    if (!Number.isFinite(p.value)) return false
    if (points) return typeof p.prop === 'string' && p.value >= 0 && (
      (/^axes_\d+$/.test(p.gid) && /^(?:spine_(?:left|right|top|bottom)|grid)_linewidth$/.test(p.prop)) ||
      (/^axes_\d+\.lines_\d+$/.test(p.gid) && ['linewidth', 'markersize'].includes(p.prop)) ||
      (/^axes_\d+\.[xy]ticks$/.test(p.gid) && /^(minor_)?(length|width)$/.test(p.prop)))
    if (width) return /^axes_\d+\.[xyz]ticks$/.test(p.gid) && ['axline_width', 'width', 'minor_width'].includes(p.prop) && p.value > 0
    return /^axes_\d+\.[xyz]ticks$/.test(p.gid) && ['length', 'minor_length'].includes(p.prop) && p.value >= 0
  }) ? patches.map(({ gid, prop, value }) => ({ gid, prop, value })) : null
}

export function originPositionEdits(err: unknown): PanelOverride[] | null {
  if (!(err instanceof ApiError)) return null
  const viewport = err.body.code === 'origin_copy_viewport'
  if (!viewport && err.body.code !== 'origin_copy_title_position') return null
  const patches = (err.body.params as { patches?: unknown } | null)?.patches
  if (!Array.isArray(patches) || !patches.length) return null
  return patches.every(p => {
    if (!p || typeof p.gid !== 'string' || !Array.isArray(p.value) || !p.value.every(Number.isFinite)) return false
    return viewport
      ? /^axes_\d+$/.test(p.gid) && p.prop === 'position' && p.value.length === 4 && p.value[2] > 0 && p.value[3] > 0
      : /^(?:axes_\d+\.[xy]label|fig\.texts_\d+)$/.test(p.gid) && p.prop === 'pos_frac' && p.value.length === 2
  }) ? patches.map(({ gid, prop, value }) => ({ gid, prop, value })) : null
}

function validOriginCaptions(patches: PanelOverride[], page: PanelChartState, layerPreview = false) {
  const text = new Map<string, string>()
  let legends: Map<string, ChartLegendBinding> | undefined
  for (const p of patches) {
    if (p?.prop === 'text' && typeof p.value === 'string') text.set(p.gid, p.value)
  }
  return patches.every(p => {
    if (!p || typeof p.gid !== 'string') return false
    const axis = /^axes_(\d+)\.(?:[xy]label|legend\.texts_(\d+))$/.exec(p.gid)
    if (axis) {
      const owner = page.model.axes[Number(axis[1])]
      if (!owner) return false
      if (axis[2] !== undefined) {
        legends ??= originAxisLegends(page)
        return p.prop === 'text' && typeof p.value === 'string' &&
          legends.get(owner.id)?.entries.some(entry => entry.index === Number(axis[2]))
      }
    } else {
      const note = /^fig\.texts_(\d+)$/.exec(p.gid)
      if (!note || !page.model.texts?.[Number(note[1])]) return false
    }
    if (p.prop === 'text') return typeof p.value === 'string'
    const multiline = !axis && text.get(p.gid)?.includes('\n')
    // caption_preview can restore missing emphasis even when the text is already current.
    if (layerPreview) {
      if (p.prop === 'weight') return p.value === 'bold'
      if (p.prop === 'style') return p.value === 'italic'
      if (p.prop === 'color') return text.has(p.gid) && typeof p.value === 'string' && /^#[0-9a-f]{6}$/i.test(p.value)
    }
    if (p.prop === 'fontsize' && (multiline || (layerPreview && text.has(p.gid)))) {
      return typeof p.value === 'number' && p.value > 0 && p.value <= 32767
    }
    return multiline && p.prop === 'pos_frac' && Array.isArray(p.value) && p.value.length === 2 && p.value.every(Number.isFinite)
  })
}

export function originLayerCaptionEdits(err: unknown, chart: PanelChartState | undefined): PanelOverride[] | null {
  if (!chart || !(err instanceof ApiError) || err.status !== 409 || err.body.code !== 'origin_copy_layer_captions') return null
  const patches = (err.body.params as { patches?: unknown } | null)?.patches
  if (!Array.isArray(patches) || !patches.length) return null
  return validOriginCaptions(patches, chart, true)
    ? patches.map(({ gid, prop, value }) => ({ gid, prop, value })) : null
}

/** Preview native 3D scale edges and linked captions as a single undoable edit. */
export function originSpatialLayoutEdit(err: unknown, chart: PanelChartState | undefined) {
  if (!chart || !(err instanceof ApiError) || err.body.code !== 'origin_copy_axis_layout') return null
  type Camera = NonNullable<NonNullable<ChartAxes['depth_projection']>['camera']>
  type Entry = ChartLegendBinding['entries'][number]
  type Delta = {
    axes: Record<string, Pick<ChartAxes, 'spatial_titles' | 'band_end_labels' | 'spatial_major_grid'> & {
      camera: Pick<Camera, 'floor_axes' | 'axis_edges' | 'spatial_ticks'>
      secondary_minor_count?: number
    }>
    labels: Record<string, Pick<Entry, 'index' | 'label' | 'worksheet_label'>[]>
    patches: PanelOverride[]
  }
  const delta = (err.body.params as { floor_layout?: Delta } | null)?.floor_layout
  if (!delta?.axes || !delta.labels || !Array.isArray(delta.patches)) return null
  const axes = [...chart.model.axes]
  const entries = Object.entries(delta.axes)
  if (!entries.length) return null
  for (const [id, addition] of entries) {
    const i = axes.findIndex(a => a.id === id)
    const previous = axes[i]?.depth_projection
    const next = addition?.camera
    if (!previous?.camera || !next?.spatial_ticks || (next.floor_axes && next.axis_edges)) return null
    const edges = next.floor_axes ? { floor_axes: next.floor_axes } : next.axis_edges ? { axis_edges: next.axis_edges } : {}
    if (next.floor_axes || next.axis_edges) {
      if (previous.camera.floor_axes || previous.camera.axis_edges) return null
    } else {
      const ticks = previous.camera.spatial_ticks
      const restored = next.spatial_ticks
      if ((!previous.camera.axis_edges && !previous.camera.floor_axes) || !ticks || ticks.minor || !restored.minor) return null
      if (ticks.labels !== restored.labels && !(ticks.labels === 'numeric' && restored.labels === 'auto_numeric')) return null
      const retained = ['length', 'inward', 'outward', 'labels_in_plane', 'marks_in_plane'] as const
      if (retained.some(key => ticks[key] !== restored[key])) return null
    }
    const projection = { ...previous, camera: {
      ...previous.camera, ...edges, spatial_ticks: next.spatial_ticks,
    } }
    if ('secondary_minor_count' in addition) {
      if (!previous.secondary_z || 'minor_count' in previous.secondary_z) return null
      projection.secondary_z = { ...previous.secondary_z, minor_count: addition.secondary_minor_count }
    }
    axes[i] = { ...axes[i], depth_projection: projection, ...(addition.spatial_titles && { spatial_titles: addition.spatial_titles }),
    ...(addition.band_end_labels && { band_end_labels: addition.band_end_labels }),
    ...(addition.spatial_major_grid && { spatial_major_grid: addition.spatial_major_grid }) }
  }
  const model = { ...chart.model, axes }
  if (!validateChartModel(model).ok) return null
  const legends = [...chart.binding.legend ?? []]
  for (const [id, links] of Object.entries(delta.labels)) {
    const i = legends.findIndex(l => l.id === id)
    if (i < 0 || !Array.isArray(links)) return null
    const items = [...legends[i].entries]
    for (const link of links) {
      const j = items.findIndex(e => e.index === link?.index)
      if (j < 0 || items[j].worksheet_label || !link.worksheet_label) return null
      items[j] = { ...items[j], label: link.label, worksheet_label: link.worksheet_label }
    }
    legends[i] = { ...legends[i], entries: items }
  }
  const binding = legends.length ? { ...chart.binding, legend: legends } : chart.binding
  if (!validateChartBinding(binding, model).ok || !delta.patches.every(p => p && /^axes_\d+\.(?:[xyz]ticks|texts_\d+)$/.test(p.gid)
    && ((p.prop === 'fontfamily' && typeof p.value === 'string') ||
      (p.prop === 'fontsize' && typeof p.value === 'number' && Number.isFinite(p.value) && p.value > 0) ||
      (p.gid.endsWith('ticks') && ((p.prop === 'axline_color' && typeof p.value === 'string' && /^#[0-9a-f]{6}$/i.test(p.value)) ||
        (p.prop === 'axline_width' && typeof p.value === 'number' && Number.isFinite(p.value) && p.value > 0)))))) return null
  return { chart: { ...chart, model, binding }, patches: delta.patches.map(({ gid, prop, value }) => ({ gid, prop, value })) }
}

export function originSectorLabelsEdit(err: unknown, chart: PanelChartState | undefined) {
  if (!chart || !(err instanceof ApiError) || err.body.code !== 'origin_copy_sector_labels') return null
  const changes = (err.body.params as { labels?: Record<string, unknown> } | null)?.labels
  if (!changes || typeof changes !== 'object' || Array.isArray(changes) || !Object.keys(changes).length) return null
  const series = [...chart.model.series]
  for (const [id, labels] of Object.entries(changes)) {
    const i = series.findIndex(s => s.id === id)
    const pie = series[i]?.pie
    if (!pie || pie.labels || !labels || typeof labels !== 'object' || Array.isArray(labels)) return null
    series[i] = { ...series[i], pie: { ...pie, labels: labels as NonNullable<typeof pie.labels> } }
  }
  const model = { ...chart.model, series }
  return validateChartModel(model).ok && validateChartBinding(chart.binding, model).ok ? { ...chart, model } : null
}

// Releasing a cached rotation is part of the same undoable axis upgrade.
// Restrict it to captions just attached to a line, with the old angle intact.
export function originGuideRotationResets(err: unknown, previous: PanelChartState | undefined, next: PanelChartState, overrides: PanelOverride[]) {
  const reset = new Set<string>()
  if (!previous || !(err instanceof ApiError) || (err.body.code !== 'origin_copy_axis_layout' && err.body.code !== 'origin_copy_symbol_layout')) return reset
  const values = (err.body.params as { reset_guide_rotations?: unknown } | null)?.reset_guide_rotations
  if (!values || typeof values !== 'object' || Array.isArray(values)) return reset
  const ids = new Set(next.model.axes.flatMap((axis, i) =>
    previous.model.axes[i]?.id === axis.id && !previous.model.axes[i].power_guides
      ? (axis.power_guides ?? []).map(g => g.caption) : []))
  const notes = next.model.texts?.filter(note => !('series_end' in note)) ?? []
  for (const [gid, angle] of Object.entries(values)) {
    const match = /^fig\.texts_(0|[1-9]\d*)$/.exec(gid)
    const note = match && notes[Number(match[1])]
    if (note && ids.has(note.id) && typeof angle === 'number' && Number.isFinite(angle) &&
      effectiveOverride(overrides, gid, 'rotation')?.value === angle) reset.add(gid)
  }
  return reset
}

export function originAxesLayoutEdit(err: unknown, chart: PanelChartState | undefined) {
  if (!chart || !(err instanceof ApiError)) return null
  const titleOnly = err.body.code === 'origin_copy_title_layout'
  const markers = err.body.code === 'origin_copy_symbol_layout'
  if (!titleOnly && !markers && err.body.code !== 'origin_copy_axis_layout') return null
  const params = err.body.params as { axes?: Record<string, unknown>; scales?: Record<string, unknown>; symbols?: Record<string, unknown> } | null
  const values = params?.axes
  const scales = params?.scales
  if (!values || typeof values !== 'object' || Array.isArray(values) || (!Object.keys(values).length && !scales && !markers)) return null
  const series = [...chart.model.series]
  if (markers) {
    const changes = params?.symbols
    if (!changes || typeof changes !== 'object' || Array.isArray(changes) || !Object.keys(changes).length) return null
    for (const [id, fields] of Object.entries(changes)) {
      const i = series.findIndex(s => s.id === id)
      if (i < 0 || !fields || typeof fields !== 'object' || Array.isArray(fields)) return null
      const keys = Object.keys(fields)
      const sr = series[i]
      if (keys.length === 1 && 'bar_anchor' in fields) {
        const old = sr.bar_anchor
        const next = fields.bar_anchor
        if (sr.kind !== 'line' || !old || old.order !== 'x' || old.markers || old.stem_profiles ||
          !next || typeof next !== 'object' || !('series' in next) || next.series !== old.series ||
          !('order' in next) || next.order !== old.order || !('stem_profiles' in next) ||
          Object.keys(next).length !== 3) return null
        // Only accept the measured clearance. Retain this line's column and ink.
        series[i] = { ...sr, bar_anchor: { ...old, stem_profiles: next.stem_profiles as typeof old.stem_profiles } }
        continue
      }
      if (keys.length !== 2) return null
      if ('marker_geometry' in fields && 'style' in fields && (sr.kind === 'scatter' || sr.kind === 'line') && !sr.marker_geometry) {
        const style = fields.style
        const geometry = fields.marker_geometry
        if (!style || typeof style !== 'object' || !Array.isArray(geometry)) return null
        if (sr.kind === 'scatter' && 'markeredgewidth' in style && style.markeredgewidth === 0) {
          series[i] = { ...sr, marker_geometry: geometry, style: { ...sr.style, markeredgewidth: 0 } }
        } else if (err.status === 409 && !('markeredgewidth' in style) && sr.style?.marker &&
          'marker' in style && style.marker === sr.style.marker &&
          geometry.some(m => m?.shape === sr.style?.marker && m?.stroke_width)) {
          // Only adopt measured strokes. Keep both the series ink and any independent fill.
          series[i] = { ...sr, marker_geometry: geometry }
        } else return null
      } else if ('style_sources' in fields && 'row_groups' in fields && sr.row_groups?.symbols) {
        const group = fields.row_groups
        if (!group || typeof group !== 'object' || !('symbols' in group) || ('zorder' in group && typeof group.zorder !== 'number')) return null
        series[i] = { ...sr, style_sources: fields.style_sources as typeof sr.style_sources, row_groups: { ...sr.row_groups, ...('zorder' in group ? { zorder: group.zorder as number } : {}), symbols: group.symbols as typeof sr.row_groups.symbols } }
      } else return null
    }
  }
  if (scales !== undefined) {
    if (titleOnly || !scales || typeof scales !== 'object' || Array.isArray(scales) || !Object.keys(scales).length) return null
    for (const [id, fields] of Object.entries(scales)) {
      const index = series.findIndex(s => s.id === id)
      if (index < 0 || !fields || typeof fields !== 'object' ||
        !('colorbar_rect' in fields) || !('colorbar_style' in fields)) return null
      // A fixed decimal count stands alone. Only a trimming formatter also
      // supplies the flag. validateChartModel checks the reconstructed scale.
      const trim = 'colorbar_trim_zeros' in fields && fields.colorbar_trim_zeros === true
      const precision = 'colorbar_decimal_places' in fields && typeof fields.colorbar_decimal_places === 'number'
        ? { colorbar_decimal_places: fields.colorbar_decimal_places, ...(trim && { colorbar_trim_zeros: true }) } : null
      const cap = 'colorbar_extend' in fields ? fields.colorbar_extend : undefined
      if (cap !== undefined && cap !== 'min' && cap !== 'max' && cap !== 'both') return null
      if (Object.keys(fields).length !== 2 + (precision ? Object.keys(precision).length : 0) + (cap ? 1 : 0)) return null
      const sr = series[index]
      const key = sr.image_spec ? 'image_spec' : sr.contour_scale ? 'contour_scale' : sr.point_scale ? 'point_scale' : 'stroke_scale'
      const spec = sr[key] ?? sr.square_cells?.scale ?? sr.pie?.scale
      if (!spec?.colorbar_rect || (precision && spec.colorbar_decimal_places !== undefined)) return null
      if (cap && spec.colorbar_extend !== 'neither') return null
      const upgraded = fields.colorbar_style as typeof spec.colorbar_style
      let style = upgraded
      if (spec.colorbar_style) {
        const rect = fields.colorbar_rect
        if (!upgraded || !Array.isArray(rect)) return null
        const moved = spec.colorbar_rect.some((v, i) => v !== rect[i])
        const title = !spec.colorbar_style.title && upgraded.title
        // The cached rectangle can be identical to the layer-relative one
        // until the plot moves. Restore the relationship independently.
        const anchor = !spec.colorbar_style.layer_anchor && upgraded.layer_anchor
        const previousCell = spec.colorbar_style.label_cell
        const edges = !spec.colorbar_style.edges && upgraded.edges
        const inset = previousCell?.left_tick_scale === undefined ? upgraded.label_cell?.left_tick_scale : undefined
        const restoredMetrics = edges && previousCell?.include_leading === undefined &&
          upgraded.label_cell?.include_leading === false
        const cell = !previousCell ? upgraded.label_cell :
          inset !== undefined || restoredMetrics
            ? {
              ...previousCell,
              ...(inset !== undefined && { left_tick_scale: inset }),
              ...(restoredMetrics && { include_leading: false }),
            } : undefined
        const minus = spec.colorbar_style.minus_sign === undefined && upgraded.minus_sign === '−' &&
          (spec.colorbar_decimal_places !== undefined || precision)
        if (!title && !cell && !moved && !cap && !edges && !anchor && !precision && !minus) return null
        style = {
          ...spec.colorbar_style, ...(title && { title }), ...(cell && { label_cell: cell }), ...(edges && { edges }),
          ...(anchor && { layer_anchor: anchor }),
          ...(minus && { minus_sign: upgraded.minus_sign }),
          ...(restoredMetrics && upgraded.label_pad !== undefined && { label_pad: upgraded.label_pad }),
        }
      }
      const updates = {
        colorbar_rect: fields.colorbar_rect as typeof spec.colorbar_rect, colorbar_style: style, ...precision,
        ...(cap && { colorbar_extend: cap as 'min' | 'max' | 'both' }),
      }
      if (sr.square_cells?.scale) {
        series[index] = { ...sr, square_cells: { ...sr.square_cells, scale: { ...sr.square_cells.scale, ...updates } } }
      } else if (sr.pie?.scale) {
        series[index] = { ...sr, pie: { ...sr.pie, scale: { ...sr.pie.scale, ...updates } } }
      } else {
        series[index] = { ...sr, [key]: { ...spec, ...updates } }
      }
    }
  }
  const axes = [...chart.model.axes]
  for (const [id, value] of Object.entries(values)) {
    const index = axes.findIndex(ax => ax.id === id)
    const fields = titleOnly ? { xlabel_tick_clearance: value } : value
    if (index < 0 || !fields || typeof fields !== 'object' || Array.isArray(fields)) return null
    const keys = Object.keys(fields)
    const previous = axes[index]
    if (!keys.length || !keys.every(k => {
      if (k === 'log_ticks' && previous.log_ticks) {
        const updated = (fields as Partial<ChartAxes>).log_ticks
        const old = previous.log_ticks
        return !!updated && typeof updated === 'object' && (['x', 'y'] as const).every(dim => {
          const a = old[dim], b = updated[dim]
          if (!a || !b) return a === b
          return a.increment === b.increment && a.max_ticks === b.max_ticks && a.linear_decades === b.linear_decades &&
            a.minor_count === b.minor_count && a.label_from === b.label_from &&
            JSON.stringify(a.decade_subs) === JSON.stringify(b.decade_subs) &&
            (!a.label_subs || JSON.stringify(a.label_subs) === JSON.stringify(b.label_subs))
        }) && (['x', 'y'] as const).some(dim => !old[dim]?.label_subs && updated[dim]?.label_subs)
      }
      if (k === 'tick_marks' || k === 'tick_label_spines' || k === 'minor_tick_length_ratio') {
        if (!series.some(s => s.axes === id && s.bridge?.panel_header)) return false
        const prior = previous[k] ?? {}
        const complete = (fields as Record<string, unknown>)[k]
        if (!complete || typeof complete !== 'object' || Array.isArray(complete)) return false
        const updated = complete as Record<string, unknown>
        const added = Object.keys(updated).filter(p => !Object.hasOwn(prior, p))
        return added.length > 0 && added.every(p => k === 'tick_marks' ? p === 'x_major' || p === 'x_minor' : p === 'x')
          && Object.entries(prior).every(([p, value]) => updated[p] !== undefined && identityBytes(updated[p]) === identityBytes(value))
      }
      if (k === 'tick_label_pad' && previous.tick_label_pad) {
        const updated = (fields as Partial<ChartAxes>).tick_label_pad
        const old = previous.tick_label_pad
        return !!updated && typeof updated === 'object' && Object.keys(updated).length > Object.keys(old).length &&
          (['x', 'y'] as const).every(dim => {
            const a = old[dim], b = updated[dim]
            return a === undefined || a === b || (typeof a === 'object' && typeof b === 'object' && b !== null &&
              a.inward === b.inward && a.outward === b.outward &&
              ('anchor' in a ? a.anchor : undefined) === ('anchor' in b ? b.anchor : undefined))
          })
      }
      if (k === 'tick_divisors') return !titleOnly && !markers && err.status === 409 && !Object.hasOwn(previous, k)
      if (!titleOnly && !markers && err.status === 409 &&
        (k === 'xlabel_tick_clearance' || k === 'left_ylabel_layout' || k === 'right_ylabel_layout')) {
        const prior = previous[k]
        const next = (fields as Partial<ChartAxes>)[k]
        if (prior?.offset_pt && Array.isArray(next?.offset_pt) &&
          identityBytes(prior.offset_pt) !== identityBytes(next.offset_pt) &&
          identityBytes({ ...next, offset_pt: prior.offset_pt }) === identityBytes(prior)) return true
      }
      if (k === 'xlabel_tick_clearance' && previous.xlabel_tick_clearance) {
        const gap = (fields as Partial<ChartAxes>).xlabel_tick_clearance
        return !!gap?.alignment && !previous.xlabel_tick_clearance.alignment &&
          gap.outward === previous.xlabel_tick_clearance.outward && gap.inward === previous.xlabel_tick_clearance.inward
      }
      if (k === 'xlabel' || k === 'ylabel') {
        const label = (fields as Partial<ChartAxes>)[k]
        return typeof previous[k] === 'string' && typeof label === 'string' && label !== previous[k]
      }
      return ['xlabel_tick_clearance', 'top_xlabel_layout', 'left_ylabel_layout', 'secondary_minor_tick_length_ratio', 'mean_lines', 'identity_line', 'power_guides', 'bound_guides', 'mean_markers', 'spatial_titles', 'band_end_labels', 'spatial_major_grid', 'bar_frame', 'line_frame', 'inner_angular_axis', 'tick_label_pad', 'date_tick_unit_pt', 'named_ticks'].includes(k) && !Object.hasOwn(previous, k)
    })) return null
    axes[index] = { ...axes[index], ...fields }
  }
  if (!validateChartModel({ ...chart.model, axes, series }).ok) return null
  return { ...chart, model: { ...chart.model, axes, series } } as PanelChartState
}

type OriginPreviewStatus = 'updated' | 'updated_with_secondary' | 'retained' | 'absent' | 'unchanged'

type OriginCopyReceipt = {
  file: string
  export_dir: string
  preview?: OriginPreviewStatus
  sibling_previews?: Record<string, OriginPreviewStatus>
  widened_columns?: string[]
  pages?: string[]
  /** 没有照预览写进副本的项（数据在前）；全部写成时没有这个字段 */
  not_saved?: OriginNotSaved[]
  /** 副本与原工程逐字节相同：这次的改动一项都没写进去 */
  nothing_written?: boolean
  /** 多页保存时，改动一项都没写进去的图页 */
  unwritten_pages?: string[]
  /** 核对用的重画一直出错、保持原样没写的图页 */
  pages_not_updated?: string[]
}

function originPageEdits(panel: PanelObject, revision: string) {
  return {
    id: panel.fileId, origin_source: panel.originProject, chart: panel.chart,
    patches: panel.overrides, chart_revision: revision, chart_source: panel.chartSource,
    render_profile: panel.chartFrame?.renderProfile,
  }
}

export function saveOriginCopy(panel: PanelObject, revision: string, pj: string | null, siblings?: { panel: PanelObject; revision: string }[]) {
  const selected = originPageEdits(panel, revision)
  const body = siblings ? { pages: [selected, ...siblings.map(s => originPageEdits(s.panel, s.revision))] } : selected
  return jsonFetch<OriginCopyReceipt>('/api/assets/origin-copy', {
    method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body),
  }, pj)
}

export function importAsset(file: Blob | { originSha256: string }, name: string, pj?: string | null, page?: string, layer?: number): Promise<ImportedAsset> {
  const params = new URLSearchParams({ name })
  if (page) params.set('page', page)
  if (layer) params.set('layer', String(layer))
  const archived = 'originSha256' in file
  if (archived) params.set('origin_sha256', file.originSha256)
  return jsonFetch<ImportedAsset>(
    `/api/assets/import?${params}`,
    { method: 'POST', headers: { 'Content-Type': 'application/octet-stream' }, body: archived ? undefined : file },
    pj,
  )
}

/**
 * 把拖进助手输入框的、项目外的数据文件**复制**进当前项目的 `data/` 目录（ADR 0178 修订 2026-12-14，`POST /api/data/import`）。
 * 后端按**内容**判是不是数据文件（不认后缀）、同名不覆盖（`名 (2).ext`）、同名同内容复用；`path` 是项目相对 POSIX 路径，与数据文件清单里的同一种写法。
 * 只做本地复制，不经过 AI、不上传。`pj` = 发起那一刻的项目。
 */
export interface ImportedDataFile {
  path: string
  file: string
  reused: boolean
  renamed: boolean
  bytes: number
}

export function importDataFile(file: Blob, name: string, pj?: string | null): Promise<ImportedDataFile> {
  return jsonFetch<ImportedDataFile>(
    `/api/data/import?name=${encodeURIComponent(name)}`,
    { method: 'POST', headers: { 'Content-Type': 'application/octet-stream' }, body: file },
    pj,
  )
}

/** `.ipynb` 抽成同名 `.py` 的结果（ADR 0179）：`script` 是项目相对路径；`status` 见后端 `notebookscript.Placed` */
export interface NotebookScript {
  notebook: string
  script: string
  status: 'created' | 'updated' | 'reused' | 'renamed'
}

/** 项目里的 `.ipynb`（项目相对路径）→ 它旁边的同名 `.py`；笔记本只读，不覆盖用户自己的同名脚本 */
export function extractNotebook(notebook: string, pj?: string | null): Promise<NotebookScript> {
  return jsonFetch<NotebookScript>(
    '/api/notebook/extract',
    { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ notebook }) },
    pj,
  )
}

/** 拿不到路径时：把笔记本内容交给后端，抽成当前项目根里的 `.py`（笔记本本身不存进项目） */
export function importNotebook(file: Blob, name: string, pj?: string | null): Promise<NotebookScript> {
  return jsonFetch<NotebookScript>(
    `/api/notebook/import?name=${encodeURIComponent(name)}`,
    { method: 'POST', headers: { 'Content-Type': 'application/octet-stream' }, body: file },
    pj,
  )
}

type PackageOpenResponse = PackageOpenResult | { document_format: typeof CHART_PACKAGE_FORMAT }

export function openPackage(file: File): Promise<PackageOpenResponse> {
  const form = new FormData()
  form.append('package', file)
  return jsonFetch<PackageOpenResponse>('/api/package/open', { method: 'POST', body: form })
}

export interface ProjectPackageWarning {
  reason: string
  id: string
}

/** 显式v4检视事实；普通包仍由原openPackage消费。 */
export interface ProjectPackageInspection {
  document_format: typeof CHART_PACKAGE_FORMAT
  doc: ProjectDocument
  manifest: Record<string, unknown>
  resources: { target: string; record: Record<string, unknown> }[]
  missing: string[]
  warnings: ProjectPackageWarning[]
  figure_snapshots: number
  execution_coverage: PackageResult['execution_coverage'] | null
  captured_inputs?: Record<string, unknown>[]
}

/** 资源、配置及正文分别提交；503也可能携带已经发布的真实目录。 */
export interface ProjectPackageInstallation {
  state: 'resources_installed' | 'publication_unconfirmed' | 'installation_unconfirmed'
  path: string
  document_format: typeof CHART_PACKAGE_FORMAT
  doc: ProjectDocument
  execution: Record<string, unknown> | null
  missing: string[]
  warnings: ProjectPackageWarning[]
  execution_coverage: PackageResult['execution_coverage'] | null
  configuration: 'pending' | 'needs_review' | 'ready'
  configuration_review: {
    version: 1
    existing_local_metadata: boolean
    workdir: WorkdirState | null
    defaults: { script: string; selection: Record<string, unknown> | null; unavailable_code: string | null }[]
    issues: { reason: string; script: string | null }[]
  }
  document_saved: false
  configuration_error?: string
  runconfig_skipped?: { conflict: number; capacity: number }
  upload_cleanup?: 'pending'
}

export interface ProjectPackageInstallOptions {
  destination: string
}

function isProjectPackageInstallation(value: unknown): value is ProjectPackageInstallation {
  if (!value || typeof value !== 'object') return false
  const body = value as Partial<ProjectPackageInstallation>
  return body.document_format === CHART_PACKAGE_FORMAT && body.doc?.schema === SCHEMA_CURRENT
    && typeof body.path === 'string' && body.path.length > 0
    && ['resources_installed', 'publication_unconfirmed', 'installation_unconfirmed'].includes(body.state ?? '')
    && ['pending', 'needs_review', 'ready'].includes(body.configuration ?? '')
    && body.document_saved === false && Array.isArray(body.missing) && Array.isArray(body.warnings)
}

export async function inspectProjectPackage(file: File, pj: string | null): Promise<ProjectPackageInspection> {
  const form = new FormData()
  form.append('package', file)
  const result = await jsonFetch<ProjectPackageInspection>(
    '/api/package/inspect', { method: 'POST', body: form }, pj,
  )
  if (!result || typeof result !== 'object' || result.document_format !== CHART_PACKAGE_FORMAT || result.doc?.schema !== SCHEMA_CURRENT) {
    throw new ApiError('Unexpected document format.', 400, { code: 'invalid_document' })
  }
  return result
}

export async function installProjectPackage(
  file: File, options: ProjectPackageInstallOptions, pj: string | null,
): Promise<ProjectPackageInstallation> {
  const form = new FormData()
  form.append('package', file)
  form.append('options', JSON.stringify({ destination: options.destination }))
  try {
    const result = await jsonFetch<ProjectPackageInstallation>(
      '/api/package/install', { method: 'POST', body: form }, pj,
    )
    if (!isProjectPackageInstallation(result)) {
      throw new ApiError('Unexpected installation receipt.', 400, { code: 'invalid_document', receipt: result })
    }
    return result
  } catch (error) {
    // A known published tree is recoverable state, not permission to retry the
    // same destination. Keep the original phase receipt for the dialog.
    if (error instanceof ApiError && error.status === 503 && isProjectPackageInstallation(error.body)) {
      return error.body
    }
    throw error
  }
}


/* --------------------------- 参数化渲染引擎 -------------------------------- */

/** 半填充标记（matplotlib `fillstyle='left'` 等）填的是哪一半，另一半只有轮廓 */
export type MarkerHalf = 'left' | 'right' | 'top' | 'bottom'

/**
 * 标记（marker）这一族 enum 字段上的**只读事实**：图上此刻画的是什么形状。
 *
 * 为什么需要它：`value` 回答的是「用户选中的是哪个取值」，那不等于形状。
 * 散点没被整体换过标记时 `value` 是 `"original"`（继承脚本），说不出形状；
 * 曲线的 `value` 可能是 `(5, 1, 0)` / `$\alpha$` / 一个 Path 的 repr，
 * 界面上只剩一行认不出的字。
 *
 * 约定（与 engine/manifest.py 的 `_marker_field` 同源）：
 * * 它是**渲染态派生数据**：每次渲染由引擎现读 artist，不进用户文档、
 *   不是 override、不参与写回。有 override 时它就是 override 之后的形状；
 * * `named` 只用于引擎确认前端画得出的那些名字。万一两侧漂了
 *   （这里给了一个 `markerShape()` 没有的名字），**退回代码字样**——
 *   漂移只会回到没有这个字段时的样子，不会画错一个形状；
 * * `path` 的顶点已归一化进单位框 `[-0.5, 0.5]`（y 向上，与 matplotlib 同向、
 *   与 SVG 相反），4 位小数；`codes` 是 matplotlib 的路径码
 *   （1 MOVETO / 2 LINETO / 3 CURVE3 / 4 CURVE4 / 79 CLOSEPOLY），
 *   `null` = 「首点 MOVETO，其余 LINETO」。CLOSEPOLY 那一个顶点是占位，
 *   坐标一律 `[0, 0]`，别读它；
 * * **字段整个缺席 = 引擎说不出**（老引擎、或构造标记时出了岔子），
 *   与 `none`（这个对象确实没有标记）是两个不同的答案。
 */
export type MarkerShape =
  | { kind: 'named'; name: string; half?: MarkerHalf }
  | { kind: 'path'; vertices: [number, number][]; codes: number[] | null; half?: MarkerHalf }
  /** 一个 collection 里混着两种以上形状：说不出「那一个」是什么 */
  | { kind: 'multiple' }
  /** 这个对象此刻不画标记 */
  | { kind: 'none' }
  /** 有一个叫不出名字的形状，但顶点太多，几何不搬进 manifest */
  | { kind: 'too_complex' }

/**
 * 一个图元**画出来长什么样**（引擎 `manifest._glyph_fact`，只读、不是 override、不进文档）。
 * 图例卡的色样与小样张照它画；缺席 = 引擎说不出（老引擎、复合示意），退回按字段值画。
 * 颜色 `"none"` = 没有这一笔；`line` / `marker` / `patch` 缺席 = 图上没有这一样。
 */
export interface GlyphFact {
  line?: { color: string; style: string; width: number }
  marker?: {
    shape: MarkerShape
    /** 图上不同的 `[填充色, 边色]`，按出现次序（最多五种） */
    paints: [face: string, edge: string][]
  }
  patch?: { face: string; edge: string }
  /** 只在不为 1 时出现 */
  alpha?: number
}

/** manifest 里一个可编辑字段；ElementInspector 完全由它驱动，前端不硬编码属性名 */
export interface EditableField {
  prop: string
  /** Worker supports an explicit glyph fallback in the fontfamily override. */
  font_fallback_selection?: boolean
  /**
   * order：可重排列表（图例条目顺序），value 为原始序号排列，options 为显示文字。
   * number_list：一串数（固定刻度位置），value 为 number[]。
   * gradient：渐变色带的两端颜色，value 为 `{stops: [起端, 止端], direction, screen_start, legend?}`（`overrides.gradient_detect`，ADR 0167）。
   */
  type:
    | 'text'
    | 'number'
    | 'color'
    | 'bool'
    | 'enum'
    | 'pair'
    | 'rect'
    | 'order'
    | 'number_list'
    | 'gradient'
  value: unknown
  /**
   * 这一个元素里有多个成员（散点的各个点、柱组的各根柱、一条轴的各个刻度文字），它们的取值并不相同。
   * 此时 `value` 只是第一个成员（点大小是平均）的值，界面写「多个值」。缺席 = 全体一致；老引擎不发它。
   */
  mixed?: boolean
  /** 这个颜色只管连线：标记的颜色另有取值，不画连线时改它没有效果 */
  line_only?: boolean
  /**
   * 这个颜色没有单独设过、跟着同一元素的另一条属性走（标记颜色跟线条颜色、描边跟填充）。
   * 改了那一条、画面还没回来时，界面据此显示新值。缺席 = 各是各的；老引擎不发它。
   */
  follows?: string
  /** Current layout units per stored data unit, e.g. columns sharing a category. */
  display_scale?: number
  min?: number
  max?: number
  step?: number
  unit?: string
  options?: string[]
  /** `cmap` 字段专有：除了 `options` 里的名字，还收自带色标的定义。原生适配器与老引擎不发 */
  accepts_definition?: boolean
  /** This renderer only accepts the listed values for this field. */
  strict_options?: boolean
  /** 接受本机已安装的具体字体名（原生 R 图的 fontfamily，ADR 0224 修订）：引擎核对，不在 options 里也可写 */
  installed_family?: boolean
  /**
   * `options` 里**这个运行时画不出来**的那几个。
   *
   * 只有字体族会用到：脚本写死了一个本机没装的字体时，引擎仍把它放进选项
   * （enum 必须含有自己的当前值，否则界面显示空白），但它是一句**假承诺**
   * ——选中它什么都不会变。界面据此保留名字、加一条 warning，而不是悄悄
   * 换成别的字体再把文档改掉。
   */
  options_unavailable?: string[]
  /**
   * 选项的**显示名**（只有字体族会有：{族名: 中文名}）。前端并表时从 manifest 顶层
   * `font_family_names` 挂上来（`withMachineFamilies`），引擎不按元素发。只影响显示——
   * 写入的仍是 `options` 里的原名（matplotlib 按名字找得到的是它）。
   */
  option_labels?: Record<string, string>
  /**
   * 字体族字段专有：当前值是通用族（`serif`）时，matplotlib 此刻真正用来画它的那张脸
   * （`{serif: 'Times New Roman'}`）。**只用于显示**——`value` 与写回脚本的仍是 `serif`。
   * 老引擎不发它，下拉照旧只写通用族。
   */
  option_faces?: Record<string, string>
  /**
   * marker 一族字段专有的**只读事实**：图上此刻画的是什么形状（见
   * `MarkerShape`）。`value` 说的是「选中的是哪个取值」，它说的是形状。
   */
  marker_current?: MarkerShape
  /**
   * 同一套结构的第二个只读事实：**override 之前**那个形状。
   *
   * `marker_current` 读的是图上此刻那条路径——换过标记之后脚本原来那条已经
   * 不在图上了，「脚本原始」那一格于是说不出自己会变成什么形状。这一条补的
   * 正是那句话，取自引擎 `state.originals`（override 系统采下的那份脚本原样，
   * 撤销时回灌的也是它），所以「回到脚本原始 = 回到这个形状」是可兑现的。
   *
   * **没有 override 时它整个缺席，缺席 = 与 `marker_current` 相同**——前端
   * 不用再判一次「改没改过」，直接 `?? marker_current` 即可。
   */
  marker_original?: MarkerShape
  /**
   * `cmap` 字段专有的只读事实：图上此刻这张色图**长什么样**（见 `ColormapFacts`）。
   * 只在名字不在引擎 `CMAPS` 白名单里时出现（白名单里的前端有离线表，
   * `colormapStops.ts`）；缺席 = 按名字查表。
   */
  cmap_current?: ColormapFacts
  /**
   * **override 之前**那张色图的事实（多一个 `name`）。没有 override、或原样就在
   * 白名单里时整个缺席。有它时选择器多一格「脚本原样」，选它 = 清掉 override
   * ——自定义色图的名字写不进 override，只能这么回去。
   */
  cmap_original?: ColormapFacts
  /**
   * **override 之前脚本的值**，与 `value` 同一口径（ADR 0081 §十三）。只有这个字段上有已应用的
   * override 时才发；缺席 = 没有 override，或引擎说不出（老引擎）——**不知道**，不是「与 `value`
   * 相同」。脚本重跑 / native 屏障 rebase 之后它是**新的**脚本值：样式写的 override 靠它判断
   * 「脚本改过这一项没有」。严格同源：`engine/manifest.VALUE_ORIGINAL_KEY`。
   */
  value_original?: unknown
  /**
   * 颜色字段专有（现在只有纹理颜色 `hatchcolor`）：这条颜色此刻是不是「跟随边框」（matplotlib 的
   * `'edge'`）。`value` 说的是**画出来的**色号（跟随时就是边色的实况），这一条说它为什么是这个色；
   * 写回仍是同一个 prop：`'#rrggbb'` 或字面量 `'edge'`（`controls/HatchColorField.FOLLOW_EDGE`）。
   * 缺席 = 这条颜色没有「跟随」这个选项。严格同源：`engine/manifest._hatch_style_fields`。
   */
  follows_edge?: boolean
  /** 归到哪个可折叠小节（排版 / 背景 / 描边）；无值 = 基本属性，平铺在前 */
  group?: string
}

/** 路径几何的一条子路径（figure 分数、y 向下） */
export interface GeometryPath {
  points: [number, number][]
  closed: boolean
}

/**
 * 元素**真正画出来的那条路径**（曲线 / 填充 / 独立形状）。
 *
 * 为什么需要它：bbox 回答的是「占了多大一块」，当不了选中轮廓也当不了命中
 * 判据——斜曲线、fill_between、多边形的包围盒里绝大部分是空白，用它画选择框
 * 会画出一个与图形对不上的矩形，用它做命中会让用户在空白处误选。
 *
 * 约定（与 engine/pathgeom.py 同源）：
 * * 坐标与 bbox 同一套：figure 分数、y 向下；
 * * 它是**渲染派生数据**：每次渲染由引擎现算，不进用户文档、不是 override、
 *   不参与写回。xlim / scale / axes position / figsize / aspect / 色条方向一变，
 *   下一版 manifest 里它自然就是新的——前端**绝不**自己推算它；
 * * bbox 一个字节没少：布局、缩放、对齐、resize 手柄仍然只认 bbox，
 *   没有 geometry 的元素（文字、图例、子图、散点）也仍然只用 bbox。
 * * 散点与「只有 marker 没有连线」的曲线**有意不给** geometry：一个 marker
 *   一条小路径撑爆 manifest，而那条穿过点位的折线图上根本不存在。
 */
export interface ElementGeometry {
  kind: 'polyline' | 'path' | 'multi_path'
  paths: GeometryPath[]
  /** 这条路径是填充的（选中时给一层很淡的底色，命中含内部） */
  fill: boolean
  /** 这条路径有描边 */
  stroke: boolean
  /** 描边宽度（pt）。命中容差要把可见墨迹的半宽算进去，宽度只有引擎知道 */
  stroke_pt?: number
  /** 曲线标记的直径（pt）；与 `marker_xy` 同有同无。点在标记上算点中曲线 */
  marker_pt?: number
  /** 实际画出的标记中心（figure 分数、y 向下，已按 markevery 挑过）；标记太多时不给 */
  marker_xy?: [number, number][]
  /** 裁剪框（figure 分数、y 向下）；只有矩形裁剪才给，非矩形裁剪不给 */
  clip?: [number, number, number, number]
  /**
   * 真实绘制次序（ADR 0086 修订）：越大越晚画、越在上层，跨 axes 也可比。主语是 manifest 测量那一刻
   * 的 figure 对象（`pathgeom.paint_ranks`：Figure/Axes 的 children 按 zorder 稳定升序，与
   * matplotlib draw 同一规则），不是 zorder 字面值也不是登记序。伪元素取成员里最晚画的，成员被别的 artist 隔开则不给。
   * 缺席 = 次序未知（老引擎、3D 子轴），前端不据此判遮挡。
   */
  paint_order?: number
  /**
   * 填充此刻画出来的有效不透明度（0..1）；只有 `fill` 的 geometry 才有。matplotlib 的 artist alpha
   * 是**替换**颜色里的 alpha 而非相乘，所以这就是 `get_facecolor()` 的 alpha；逐元素色取最小
   * （保守：宁可认为盖不住）。缺席 = 未知，前端按「盖不住」处理。
   */
  fill_alpha?: number
}

/**
 * guard 挡掉一条能力时给出的**稳定 reason**。
 *
 * guard 的完整形态是 `detect → guard/hide → unsupported reason → issue → 修`：
 * 少了 reason 这一环，用户看到的就是「开关就这么消失了，没有任何解释」。
 *
 * `reason` 是 code 不是文案——界面按 code 翻译（`inspector:unsupported.*`），
 * 绝不透传英文。`detail` 里的字段进插值（如 `multi_host_colorbar` 的 hosts）。
 */
export interface UnsupportedProp {
  prop: string
  reason: string
  detail?: Record<string, unknown>
}

export type SpineSide = 'top' | 'bottom' | 'left' | 'right'

export interface SpineGeom {
  visible: boolean
  ticks: boolean
  from: [number, number]
  to: [number, number]
  /** 线宽（pt）与真实绘制次序：只给外部审阅页把边框线当独立目标用，画布不读 */
  stroke_pt?: number
  paint_order?: number
}

/**
 * 一张色图**长什么样**（引擎 `manifest._cmap_facts()`）。
 *
 * `custom`：这张色图不是 matplotlib 注册表里的那张——名字没注册（`ListedColormap([...])`
 * 的默认名，哪一档 matplotlib 叫什么由它定），或名字注册了但对象不是那张
 * （`ListedColormap([...], name="viridis")`）——**不是一个能写进 override 的取值**，
 * 界面显示「自定义」而不是那个名字。自定义与否**只认这一位**，不拿 `name` 判。
 * `stops`：按顺序采出来的十六进制色；`discrete` 时一格一色（画成硬边色块），
 * 否则是九点均匀采样（与离线表同一口径）。
 */
export interface ColormapFacts {
  /** 事实描述的是哪张色图：override 刚写下、渲染还没回来时 `value` 已经换了名字，
   * 事实还是上一张的——按名字对得上才作数 */
  name: string
  custom: boolean
  stops: string[]
  discrete: boolean
  /** Normalized edges of discrete bins whose widths are given by the source guide. */
  boundaries?: number[]
  /** 这张是写进去的定义（目录里的 / 用户自建的），不是脚本自定义的；老引擎不发 */
  definition?: { name: string; stops: string[]; discrete: boolean }
}

/** manifest 里一张脸的文件级身份（`engine/manifest._face_source`） */
export interface ManifestFaceSource {
  family: string
  sha256: string
  face: number
  bold: boolean
  italic: boolean
}

/** `ManifestElement.text_block`：文字块的位置、尺寸与样式。见该字段的说明。 */
export interface ManifestTextBlock {
  /** 文字块中心（figure 分数，y 向下）；转了的文字也是它自己那个矩形的中心 */
  center: [number, number]
  /** 块宽（沿阅读方向，图宽分数）与块高（含最后一行下行，图高分数） */
  w: number
  h: number
  /** 块顶到第一行基线（图高分数） */
  asc: number
  /** 多行时相邻基线的平均间距（图高分数）；单行缺席 */
  step?: number
  text: string
  /** 文字里有 mathtext（`$…$`）并且 matplotlib 真会当公式排 */
  math: boolean
  /** 脚本 pt（换到页面 pt 走 `pagePtLens`） */
  size: number
  color: string
  /** 字重 / 字形原样（名字或数字）；粗不粗、斜不斜的判据在 `weightIsBold` / `styleIsItalic` */
  weight: string | number
  style: string
  /** 度，逆时针为正 */
  rotation: number
  ha: 'left' | 'center' | 'right'
}

/** `ManifestElement.scale_domain` 的一维（`engine/manifest.SCALE_DOMAIN_STATUSES` 是 `status` 的闭集）。 */
export interface ScaleDomainFact {
  status: 'ok' | 'over_budget' | 'unavailable'
  nonpositive?: number
  errorbar_low_nonpositive?: number
}

/** `ManifestElement.bar_baseline` 的一维（`engine/manifest.BAR_BASELINE_STATUSES` 是 `status` 的闭集）。 */
export interface BarBaselineFact {
  status: 'ok' | 'over_budget' | 'unavailable'
  /** 有共同基线的柱容器：底相同的合并、柱数相加，按首次出现排序；数值不舍入 */
  baselines?: { value: number; bars: number }[]
}

/** `ManifestElement.legend_cover`（`engine/manifest.LEGEND_COVER_STATUSES` 是 `status` 的闭集）。 */
export interface LegendCoverFact {
  status: 'ok' | 'over_budget' | 'unavailable'
  opaque?: boolean
  face_alpha?: number
  px_mm?: number
  handles?: [number, number, number, number][]
}

export type TextCoordinateScale = 'linear' | 'log' | 'logit'
  | { linthresh: number; logstep: number; positive_only?: true }
  | { low: number; high: number; gap: number }

export interface ManifestElement {
  gid: string
  role: string
  label: string
  /** 画出来的样子：只有曲线、散点与图例项有 */
  glyph?: GlyphFact
  /**
   * 目标身份（ADR 0083）：脚本给这个对象显式起的 label 的摘要（`l1:` + 16 位十六进制），
   * 在 baseline 那一刻采、不随编辑变。没有显式 label 的元素缺席。产生者只有
   * `engine/overrides.artist_identity`；前端写 override 时抄进 `PanelOverride.identity`。
   */
  identity?: string
  /** figure 分数坐标，y 向下：[x, y, w, h] */
  bbox: [number, number, number, number]
  /**
   * 只有 `gid === 'figure'` 的元素有（ADR 0161 §2）：图的内容边缘 `[x0, y0, x1, y1]`（**两个角点**，不是 `bbox` 的 `[x, y, w, h]`）——
   * `fig.get_tightbbox(renderer)`，即 matplotlib `bbox_inches="tight"` 用的同一个框，**不含 pad**；换成相对
   * manifest 对外报的图幅（有 savefig frame 时是 frame，ADR 0098，否则 figsize）的分数，y 向下，与 `bbox` 同一套坐标。
   * 可以略伸出 [0, 1]（内容被图幅切掉的那部分）。**缺席**（旧后端 / 引擎量不出）= 没有「紧凑」停靠点，不猜。
   * 产生者只有 `engine/manifest._ink_bbox()`；前端读它只经 `exactPanelManifest`（ADR 0017）。
   */
  ink_bbox?: [number, number, number, number]
  /**
   * matplotlib 会在这个框处把这个元素切掉，框外一笔都不画（figure 分数、
   * y 向下，与 `bbox` 同一套坐标）。**缺席 = 不裁 / 裁不掉任何东西。**
   *
   * `bbox` 不含这一维：曲线 / 散点 / 填充的包围盒是**未裁剪的整个数据范围**，
   * 一个 x=1e3 而 xlim=(0,1) 的离群点能把它撑到图幅的几百倍。命中与选中高亮
   * 仍然用 `bbox`（那是有意的），只有预检的「元素超出图幅」读这一条——它问的
   * 是「真画出来的那部分到哪儿」。产生者只有 `engine/manifest._clip_bbox()`。
   */
  clip_bbox?: [number, number, number, number]
  /** 真实路径（见 ElementGeometry）；没有就退回 bbox */
  geometry?: ElementGeometry
  editable: EditableField[]
  draggable: boolean
  /** axes：可在画布上直接拖动/缩放子图占比（写 position override） */
  resizable?: boolean
  /**
   * 可编辑矩形形状的未裁剪外框（figure 分数、y 向下，含圆角框 padding）。
   * editable 中的 size_frac 才是改宽高的能力声明；不借用 axes 的 resizable。
   */
  shape_bounds?: [number, number, number, number]
  /** 保留 padding / 圆角形状所需的最小外框宽高（figure 分数）。 */
  shape_min_size?: [number, number]
  /**
   * 引擎明确不宣称、且**说得出为什么**的属性。渲染出口在
   * `inspector/UnsupportedProps.tsx`；没有它这个字段就只到 manifest、没到眼睛。
   */
  unsupported_props?: UnsupportedProp[]
  /** 当前版本改不了、只显示当前值的字段（不在 `editable` 里，任何写入口都读不到它）。 */
  locked_fields?: EditableField[]
  /**
   * 这段文字里**当前字体画不出来**的字符（导出后是方框）。产生者只有
   * `engine/manifest._glyph_scan()` 一处——两个预检求值器读的是同一份
   * manifest，所以这条判据天然不会分叉。缺席 = 一个都不缺。
   */
  glyphs_missing?: string[]
  /** 画出来了、但不是用它自己的字体画的（matplotlib 逐字形回退）。 */
  glyphs_fallback?: string[]
  /** 正文真正由哪张脸画出来（族名）。产生者只有 `engine/manifest.font_faces`。 */
  face?: string
  /**
   * 文字里有 `$…$` 时，公式真正由哪张脸画出来（族名；内置公式字体集报它那张脸，`custom` 报 `mathtext.rm` 解析到的族）。
   * 编辑框里的公式预览按它排（`lib/figureMathFont.figureMathFamily`）。无公式的文字缺席。
   */
  math_face?: string
  /**
   * 这段文字里的汉字由回退链上哪张脸画出来的（ADR 0045）。正文族自己画得
   * 出汉字、或文字里没有汉字时缺席。预检拿它对出版规范的中日韩白名单。
   */
  cjk_family?: string
  /**
   * 正文真正由哪张**文件级**的脸画出来（ADR 0164）：名字 + 文件 sha256 + 面序号 + 粗斜，**没有路径**。
   * 产生者只有 `engine/manifest.face_sources` 一处；「复制为画布文字标注」据此写 `TextObject.sourceFont`
   * （换算只在 `lib/sourceFont.sourceFontFromElement`）。解析不出 / 读不了文件时缺席。
   */
  face_src?: ManifestFaceSource
  /** 汉字由回退链上哪张文件级脸画的（同上）；正文脸自己画得出汉字 / 没有汉字时缺席。 */
  cjk_src?: ManifestFaceSource
  /**
   * 这段文字排出来的**块**与此刻画出来的样子（ADR 0163「图内文字复制为标注」）。产生者只有
   * `engine/manifest.text_block` 一处；换算成画布文字标注只在 `lib/figureTextCopy.ts`。
   * 有它 = 这是一段单独的文字（刻度**组**没有；排不出 / wrap / usetex 的文字缺席 = 不可复制）。
   * 长度都是 figure 分数：`center` 与 `w` 按图宽、`h` / `asc` / `step` 按图高；`rotation` 逆时针为正（matplotlib 语义）。
   */
  text_block?: ManifestTextBlock
  /**
   * 自己没有几何属性、位置由别的元素决定时，指向那个元素的 gid。
   * imshow 位图就是这样贴合宿主 axes 的：拖它等于拖宿主子图。
   */
  geom_gid?: string
  /**
   * 对数轴上「画不出来的值」的只读事实（V-001 `log-axis-nonpositive`）：只在 axes 元素、且某一维尺度是 `log`
   * 时出现（色条轴 / 3D 轴不发）。`nonpositive` 数线 / 散点上有限且 ≤ 0 的坐标，`errorbar_low_nonpositive`
   * 数下端 ≤ 0 的误差线；`status` 不是 `ok`（超预算 / 量不了）时没有计数，预检不判。产生者只有
   * `engine/manifest.scale_domain`；消费者只有 `lib/preflight.ts` 的 `checkLogAxisNonpositive`。
   */
  scale_domain?: Partial<Record<'x' | 'y', ScaleDomainFact>>
  /**
   * 柱的共同基线的只读事实（V-002 `bar-baseline-truncated`）：只在 axes 元素、且这根直角坐标轴上有可见的柱时
   * 出现；竖柱记 `y`、横柱记 `x`。浮动柱 / 堆叠的上层没有共同基线，不进 `baselines`。只有基线——范围与尺度
   * 由预检从本元素的 `xlim` / `ylim` / `xscale` / `yscale` 读。产生者只有 `engine/manifest.bar_baseline`；
   * 消费者只有 `lib/preflight.ts` 的 `checkBarBaselineTruncated`。
   */
  bar_baseline?: Partial<Record<'x' | 'y', BarBaselineFact>>
  /**
   * 图例**真正挡住数据的东西**的只读事实（V-011「图例一侧的取法」）：只在 legend 元素上。`opaque` = 框画出来且背景
   * 有效不透明度 `face_alpha > 0`；`handles` = 每格示意的框（figure 分数、y 向下）；`px_mm` = 一个显示像素的 mm。
   * `status` 不是 `ok`（超预算 / 读不出）时没有其余字段，判据退回整块图例框。产生者只有 `engine/manifest.legend_cover`；
   * 消费者只有 `lib/interference.ts` 的 `legendCoverRects`。
   */
  legend_cover?: LegendCoverFact
  /** 源系列被隐藏时，未收起图例行的宽、高，按画布分数计。 */
  legend_full_size?: [number, number]
  /** 该 axes 其实是色条轴；属性页应改用它的色条元素 */
  is_colorbar?: boolean
  colorbar_gid?: string
  /**
   * 色条元素的**稳定语义身份**（`cbar:<宿主 axes gid>:<序号>`）与宿主 gid。
   * `axes_i.colorbar` 是按 fig.axes 的排序编出来的名字，语义身份才是「这是谁的
   * 色条」；引擎在 index 里两个都认，所以旧文档的 gid 照旧生效。
   */
  colorbar_key?: string
  /** 真正绘制的数值顺序。反向时最小值在竖条上方或横条右端。 */
  colorbar_reversed?: boolean
  host_gid?: string
  /** 刻度组所属的子图和轴向。与刻度组的稳定 gid 独立。 */
  tick_host?: { axes_gid: string; axis: 'x' | 'y' | 'z' }
  /**
   * 色条**声明的宿主**（`fig.colorbar(..., ax=[…])` 的 ax 列表，matplotlib 建色条时
   * 记下的，引擎 `colorbarmodel.declared_parents`）。结构归属的证据，与颜色来源
   * （`mappable_gid`）是两件事。手动 `cax` 的显式 `ax` 由执行入口记录。
   */
  owner_gids?: string[]
  /** 明确未声明布局宿主；缺席兼容旧引擎，不从颜色关联补出归属。 */
  owner_status?: 'undeclared'
  /**
   * **显式结构父级**（引擎 `manifest._colorbar_structure`）：共享色条的成员子图与色条轴
   * 指向它们的组（`Manifest.groups`），单宿主色条的色条轴指向宿主子图。元素树与面包屑
   * 先认它、再按 gid 路径逐级回退（`roles/hierarchy.parentGid`）。缺席 = 按路径。
   */
  parent_gid?: string
  /**
   * 色条**给谁上色**：那个 image / 集合元素的 gid。色条与它是同一份颜色映射
   * 状态的两个 gid（引擎 `ALIAS_GROUPS`），界面上「与图像共用色阶」这句话与
   * 「选中图像」那个入口靠的就是它。可选：脚本自己造的 ScalarMappable 没有
   * 登记成元素时不发，界面不摆一个指向空处的链接。
   */
  mappable_gid?: string
  /**
   * 色条**还给谁上色**：与 `mappable_gid` 那个元素共用同一份 norm 对象的其它
   * 图像 / 集合（引擎 `colorbarmodel.scale_siblings`）。脚本把一个 `Normalize`
   * 实例交给几块 `pcolormesh` 就是在声明它们同一个色阶，色条的色图 / 上下限
   * 落到整组。可选：没有兄弟就不发。`mappable_gid` 不在这个列表里。
   */
  scale_gids?: string[]
  /**
   * 色阶组的**结构性**成员（引擎 `_cmap_alias_gids`，唯一出处）：与这个元素共用同一份色图状态的其它
   * gid——它的 mappable / 共用 norm 的兄弟（不看此刻是否在映射）/ 给这组上色的全部色条（含独立
   * `ScalarMappable` 色条之间）。任一成员改 cmap = 整组改，写 cmap 时同一次 commit 清掉这些 gid 上的旧
   * cmap override（ADR 0135）。可选：组里只有自己就不发。
   */
  cmap_group_gids?: string[]
  /**
   * 广播型字段**会盖掉谁**（引擎 `overrides.alias_covers`，唯一出处）：`{ 广播 prop: { 窄 prop: [窄 gid, ...] } }`，
   * 如图例 `title_fontsize → { fontsize: ['axes_0.legend.title'] }`、`fontsize → { fontsize: [每条图例项] }`、
   * 色条 `tick_fontsize` → 色条轴刻度组、柱形系列样式 → 每根柱。引擎里窄端永远排在广播之后应用，所以一个量有两个
   * override 地址时广播端那条被盖、控件却显示它的旧值——写入口（`lib/aliasOverrides.ts`）据此让一个量只留一个
   * 地址。不含同一元素上的别名（`fill → facecolor` 等）与 `cmap`（色阶组走 `cmap_group_gids`）。可选：没有就不发，
   * 旧引擎也不发（前端退化为只 upsert）。
   */
  alias_covers?: Record<string, Record<string, string[]>>
  /**
   * `alias_covers` 里**纯别名**的广播 prop（引擎 `overrides.ALIAS_PURE`，逐个读过 setter 才进）：广播端没有任何
   * 窄端存不下的额外状态，两个地址可互换。只有这些才能在写窄端时反向删掉广播端那条 override；图例整体字号
   * （还改 `Legend._fontsize` 并重建布局）等不纯的不在其中，窄端写入不许动它们。
   * 同一 prop 的双向纯别名表示同一个共享值（例如分面的共享轴），读、写和重置都沿双向关系查找成员。可选。
   */
  alias_pure?: string[]
  /**
   * 拖动这个 axes 时该一起走的**其他 axes**（色条轴、twinx/twiny 的孪生轴）。
   * 由引擎裁决（只有那边有 matplotlib 的共享关系与落点），前端只负责把同一个
   * 位移发给它们。子图自己的标题/轴标签不在这里——它们是 Axes 的孩子，
   * set_position 一挪天然跟着走。
   */
  follow_gids?: string[]
  /**
   * 插图（`ax.inset_axes`）的宿主子图 gid。没挪过的插图由定位器带着宿主走；**挪过**的
   * （写了 position）钉在图幅上，拖宿主时要作为随行元素一起写（`axesCompanions`，ADR 0100）。
   */
  inset_of?: string
  /**
   * 坐标轴的只读事实（产生者 `engine/manifest`）：范围此刻是不是自动缩放算出的，以及共享该方向范围的其他轴 `peers`
   * （空列表 = 实际观测到没有共享，缺键 = 没取得证据）。预检的「坐标轴缺标题」按它把共享轴合成一组。
   */
  autoscale?: { x?: boolean; y?: boolean; peers?: { x?: string[]; y?: string[] } }
  /**
   * 框（`AnnotationBbox` / `AnchoredText` …）里的文字：外框的 gid。文字自己的落位归打包器、不可拖，
   * 按住它拖起来时改拖外框（`inFigureMoveOf`）；点一下仍是选中这段字。
   */
  drag_host?: string
  /**
   * 带文字的标注的箭头：它所属的那段标注文字的 gid。箭头的位置归文字（尾巴跟着文字、尖钉在
   * 数据点上），拖它时提示「拖文字」；没有这个字段的箭头（独立箭头、纯箭头注释）不是这回事（ADR 0100）。
   */
  arrow_of?: string
  /**
   * 可拖元素的锚点（figure 分数、y 向下）与拖动写哪条 override：文字 / 独立形状
   * 是 `pos_frac`（形状的锚点是包围盒左下角），图例是 `loc_frac`。前端只按
   * `anchor + 位移` 写绝对值，不关心锚点在元素上的哪一处。
   */
  anchor?: [number, number]
  drag_prop?: string
  /** Data limits followed by their displayed text-anchor fractions, in the measured output frame. */
  data_coordinates?: {
    x: [number, number, number, number]
    y: [number, number, number, number]
    xscale: TextCoordinateScale
    yscale: TextCoordinateScale
  }
  /**
   * 图内箭头的两个端点 [尾, 头]（figure 分数、y 向下）：脚本 add_patch 的独立
   * FancyArrowPatch，以及纯箭头注释 `annotate("", xy=…, xytext=…)`（引擎改的是注释的
   * 两个锚点；有字的注释不出）。有它 = 可整体拖动、可拖单个端点，
   * 写 endpoints_frac override（[ax, ay, bx, by]）。
   */
  arrow_endpoints?: [number, number][]
  /**
   * 位置不是数据的线（引线、分隔线）每个顶点此刻落在哪（figure 分数、top-origin）。有它的线按段 / 按点拖，
   * 整条平移也写 `points_frac`（全部顶点，摊平）；数据曲线与顶点太多的长线没有（ADR 0100 修订 2026-11-19）。
   */
  line_points?: [number, number][]
  /**
   * 端点箭头（有 `arrow_endpoints`、不出 geometry）与按 bbox 命中的文字 / 图例类的真实绘制次序，语义同 `ElementGeometry.paint_order`。
   * 缺席 = 次序未知，不判遮挡。
   */
  paint_order?: number
  /**
   * 直角坐标轴四条边框**画出来的那条线**（figure 分数、y 向下），供画布建立
   * 「边框内侧 / 外侧」的语义命中区（Prompt 16，`lib/tickSides.ts`）。
   * 极坐标 / 3D / 色条轴没有；twinx 关掉的那条轴、退化成一点的边不出。
   * `visible` 是边框线本身，`ticks` 是这一侧的主刻度线——两件事分开报。
   */
  spines?: Partial<Record<SpineSide, SpineGeom>>
  /**
   * 直角坐标轴上**画出来**的网格线 / 刻度线（按轴成组的描边多路径，figure 分数、y 向下）。
   * 只给外部审阅页点选用（ADR 0187 修订 2026-11-17）：画布不据此建任何可选元素，只用来给审阅意见的圆点找落点。
   * 没开网格 / 刻度线全关的那条轴没有对应键。
   */
  grid?: Partial<Record<'x' | 'y', ElementGeometry>>
  tickmarks?: Partial<Record<'x' | 'y', ElementGeometry>>
  /**
   * 图例项的身份（ADR 0034）：原始序号、图中源对象的 gid、脚本原样的绑定。
   * 只有图例**项**有（图例标题没有）。`source_gid` 缺席 = 没有源——界面显示
   * 「未关联图中对象」，不摆假开关。
   */
  legend_entry?: {
    index: number
    source_gid?: string
    binding_default?: 'follow_source' | 'custom'
  }
  /**
   * 图例项的示意与它代表的图中对象（`legend_style_source`）**看得见的样式**哪里不一样（只读事实，不改图）：
   * 只在来源确证、认得准（曲线 ↔ 线示意、柱 / 形状 ↔ 色块）、且确实不一致时出现；`legend` / `source` 是两边的值
   * （颜色 `#rrggbb`，不比透明度），`fix` 是改得掉它的那条图例项属性（只给改图助手看）。产生者只有
   * `engine/legendmodel.legend_style_mismatch`；消费者是 `lib/preflight.ts` 的 `checkLegendStyleMismatch`。
   */
  legend_style_mismatch?: LegendStyleMismatch[]
  /**
   * 与 `legend_style_mismatch` 一起出现：worker **确证**的来源系列 gid（ADR 0219——创建图例时这一项实际传入的
   * 就是同一面板里这条已画系列）。不是 `legend_entry.source_gid`（0034 的编辑绑定，可能按样式 / 标签猜出来）。
   */
  legend_style_source?: string
  /**
   * 代理图例句柄（脚本自己画的 `plt.Line2D`，没确证来源）按文字**唯一**对上的那条线的 gid；对不上 / 对上多条时缺席（ADR 0219 修订 2026-12-14）。
   * 改这条线的样式时这根示意线不会跟着变。产生者 `engine/legendmodel.proxy_series_match`。
   */
  legend_proxy_source?: string
  /** 同上那根示意线与那条线颜色 / 线型对不上的几处（`prop` 只有 `color` / `linestyle`）；消费者 `lib/preflight.ts` 的 `checkLegendHandleStyleMismatch` */
  legend_proxy_mismatch?: LegendStyleMismatch[]
  /** 同一子图里与这条线 / 散点同属一个逻辑系列的其它部件的 gid（线层 + 点层，按 label 的「分组」段对上）；没有别的部件时缺席 */
  same_label_gids?: string[]
  /**
   * `false` = 装饰线（小提琴 / 箱线图里没有名字、成群出现的须线 / 箱体 / 中位数点），不是数据系列：配色与样式的配色循环跳过它
   * （产生者 `engine/seriesrole.palette_series`，ADR 0210 修订 2026-12-09）。**缺席 = 系列**（旧后端同义，行为不变）；引擎不写 `true`。
   */
  palette_series?: boolean
  /**
   * 数据指纹（`engine/manifest.data_fingerprint`，TAF L2）：数据类元素才有。预检只读它判「散点是不是这条曲线的 marker」
   * （`status: 'ok'` 才算数；`parts` 只有一份数据：曲线 `xy` / 散点 `offsets`）。**缺席 = 判不了**。
   */
  data_fingerprint?: {
    status?: string
    parts?: Record<string, { sha256?: string; shape?: number[]; finite?: number }>
  }
  /**
   * `true` = 小提琴的面（`fill`）/ 箱线的箱体（`patch`）这类**主体**：配色按脚本原来的填充色分类、一类一色（ADR 0210 修订 2026-12-10）。
   * 误差带、置信带、面积图不是主体。**缺席 = 不是主体**（旧后端同义：不参与配色）；引擎不写 `false`。产生者 `engine/seriesrole.palette_body`。
   */
  palette_body?: boolean
  /**
   * `true` = 小提琴的伴随线组（matplotlib `violinplot` 的须 / 帽 / 均值 / 中位数，`linecoll`）：原色与同 axes 里某类主体相同时，
   * 配色让它跟着那一类一起改。缺席 = 不是。产生者 `engine/seriesrole.palette_body_part`。
   */
  palette_body_part?: boolean
  /**
   * 脚本给这组柱逐柱分了颜色时，每根柱（`<gid>.bar_<k>`，按 k）属于第几种颜色；`-1` = 空心柱，不上色。配色据此逐柱上色
   * （产生者 `engine/seriesrole.bar_color_groups`，ADR 0210 修订 2026-12-11）。**缺席 = 整组同色**（旧后端同义）。
   */
  palette_groups?: number[]
}

export interface LegendStyleMismatch {
  prop:
    | 'color'
    | 'linestyle'
    | 'linewidth'
    | 'marker'
    | 'markerfacecolor'
    | 'markeredgecolor'
    | 'facecolor'
    | 'edgecolor'
  legend: string | number
  source: string | number
  fix?: { prop: string; value: unknown }
}

/**
 * 真实的组：几个子图与它们共享的附件（第一阶段只有显式声明的共享色条）。
 *
 * 组**不是**图内元素：它不在 `elements` 里、画布上点不中、没有 override 可写。它是
 * 可选择的结构节点——选中它 = 选中它的成员一起平移 / 缩放（`lib/elementGeom.alignEntries`
 * 把组展开成成员）。每次渲染由引擎从脚本自己的调用参数重新推出，不进文档；组上的
 * 布局操作落成成员各自的 position override。产生者只有 `engine/manifest._colorbar_structure`。
 */
export interface ManifestGroup {
  /** `group:<色条轴 gid>`，与元素 gid 同一套稳定性 */
  gid: string
  kind: 'shared_colorbar'
  /** 成员（结构子节点，也是布局一起变换的那批）：子图 + 色条轴 */
  members: string[]
  subplot_gids: string[]
  /** 共享的那条色条元素 */
  colorbar_gid: string
  /** 色条的颜色来源（它的 mappable）。组只转述、不代替：换色图仍写在色条 / mappable 上 */
  mappable_gid?: string
  /** 成员框的并集（figure 分数、y 向下） */
  bbox: [number, number, number, number]
  /** 每个成员都能改落位 = 组能整体平移 / 缩放 */
  resizable: boolean
}

/**
 * 图的科研关系层的一条发现（ADR 0219；产生者只有 `engine/figrelations.py`，worker 建 manifest 时写）。
 * 前端**只折叠、不重算**（`preflight.ts` `checkFigureRelations`）：只收 `certain` 且 `check` 在 `RELATION_CHECKS` 里的。
 */
export interface FigureRelationFinding {
  check: string
  confidence: 'certain' | 'inferred'
  /** 主语 = 不一致的那一方（如图例项）的 gid */
  subject: string
  /** 另一方（如它代表的曲线）的 gid */
  other?: string
  axes?: string
  props?: string[]
  detail?: Record<string, unknown>
}

/** manifest 只读字段 `relations`（ADR 0219）。`status` 不是 `ok` = 认关系出错：不报、不显示「已通过」。 */
export interface FigureRelations {
  version: number
  status: 'ok' | 'unknown'
  entities?: { gid: string; kind: string }[]
  /**
   * 关系本身（只给改图助手的事实块；预检不读）。图例项 ↔ 系列只在 worker 确证来源时出现（`basis: 'captured'`），
   * `check` 是 `legend_style_mismatch` 的核对结果；误差线 `checked` = 颜色真比过。
   */
  relations?: {
    type: string
    from: string
    to: string
    confidence: 'certain' | 'inferred'
    basis?: string
    /** 图例：consistent / mismatch / unchecked；误差线另有 mismatch_other_series / differs；色条另有 clipped / extended */
    check?: 'consistent' | 'mismatch' | 'mismatch_other_series' | 'differs' | 'clipped' | 'extended' | 'unchecked'
    checked?: boolean
    label?: string
    /** 双轴（`series->axis`）：这根轴在哪一侧；显著性（`significance->groups`）：横线的左端 / 右端 */
    side?: 'left' | 'right' | 'top' | 'bottom'
  }[]
  findings?: FigureRelationFinding[]
  truncated?: string[]
}

export interface Manifest {
  /** 已应用且仍有目标的修改，没有独立元素行的 gid（例如隐藏了文字的刻度组）。 */
  unlisted_override_gids?: string[]
  /** Immutable source order, by axis, with inseparable group members sharing a position. */
  series_orders?: string[][][]
  stem: string
  size_mm: [number, number]
  elements: ManifestElement[]
  /** 真实的组（见 `ManifestGroup`）。可选：没有组时不发，老引擎也不发 */
  groups?: ManifestGroup[]
  /**
   * 元素之间的关系与一致性发现（ADR 0219）。加字段协议：老引擎不发、逃生口
   * `TAVOTTO_NO_FIGURE_RELATIONS=1` 下也不发——缺席 = 不判。
   */
  relations?: FigureRelations
  /**
   * 有面、没做颜色映射、又不在配色名单里的数据型 `fill` 的个数（小提琴主体、`fill_between` 的带）。只在 > 0 时出现，老引擎不发。
   * 配色据此判断「认不出数据系列」：有它、而剩下的系列候选全是装饰线或为空时，整张面板不上色并说明。
   */
  palette_unclaimed?: number
  /**
   * 这台机器上 matplotlib 认得的全部字体族（引擎 `installed_font_families()`），
   * 排好序、每一个都画得出来。**整份 manifest 只发一次**——逐条塞进每个文字
   * 元素的 `fontfamily.options` 会让一份 88 个文字元素的 manifest 多出半兆。
   * 字体下拉把它并在首选项（`options`）之后；老引擎不发它，下拉照旧只有首选项。
   */
  font_families?: string[]
  /** Families proven not to cover the Chinese-font character ranges. */
  font_latin_only_families?: string[]
  /**
   * `font_families` 里有中文名的那些：{族名: 中文名}（引擎读 name 表，`Songti SC` →
   * `宋体-简`）。只给下拉显示用，值仍是族名；老引擎不发它，下拉照旧显示族名。
   */
  font_family_names?: Record<string, string>
  /**
   * 脚本存盘时按 `bbox_inches` 裁过的图才有（ADR 0098）：脚本那个图幅在 figsize 里的位置、此刻
   * 生不生效。前端只拿它给升级前的面板提示与「内容不动」的换算；几何照旧只认 `size_mm` 与分数。
   */
  frame?: ManifestFrame
  /**
   * 脚本按 `bbox_inches` 存过盘、引擎却算不出那个图幅时的原因（ADR 0098 §一第 4 条）：这一版按
   * figsize 出图、可能切边。有它才分得清「算不出」与「脚本本来就不裁」；缺席 = 两者之外。
   */
  frame_unavailable?: string
  /**
   * 脚本存完盘之后又改过这张图（ADR 0139 §八）：编辑的是脚本跑完时的最终态，与磁盘上的文件不同。
   * 只在为真时出现；老引擎不发它。
   */
  modified_after_save?: boolean
  /**
   * 与 `modified_after_save` 同时出现（ADR 0139 §九）：编辑基础是保存那一刻的 Figure 复制品，与磁盘上的文件对应；
   * 脚本后来的改动不在其中。缺席 = 没拍到快照，编辑的仍是脚本跑完时的最终态。
   */
  save_moment?: 'restored'
  /** 快照没用上的原因（闭集，`figcapture.SAVE_MOMENT_REASONS`）；只用来区分文案之外的诊断，界面照旧说「与存盘文件不同」。 */
  save_moment_unavailable?: string
  /**
   * native-manifest/2（计算图表）才有：这次实际 SVG draw 的外框声明（闭式形状
   * 判据的唯一出处是引擎 `engine/chartframe.py`，前端消费方 `lib/chartFrame.ts`）。
   * /1 与老引擎不发它。
   */
  render_frame?: ComputedRenderFrame
}

export interface EngineRenderResponse {
  figure_origin?: FigureOrigin
  /** 冷重放核验通过后采用了新 receipt：`figure_origin` 回显的是重指向后的引用。 */
  figure_origin_adopted?: boolean
  /** 本次渲染所属执行的正面证据（`include_figure_execution` 请求时才可能出现）。 */
  figure_execution?: FigureExecutionProof
  /** 计算图表最终 SVG + manifest + 完整 patches 的后端渲染身份。 */
  chart_revision?: string
  /** build 成功、但沙盒里 glob 回空而脚本目录里有文件（图可能缺数据，#1254）；出图结果与状态码不变 */
  workdir_hint?: WorkdirConfirmation
  /** 写已有文件被系统拒绝（别的程序占着 / 只读）、这次改写进暂存区的项目相对路径（图照常出；通知轨一枚胶囊）；没有就不出现 */
  locked_writes?: string[]
  /** 运行期间用户也改了的文件：用户那份没动，脚本那份另存（ADR 0255）；没有就不出现 */
  kept_aside?: { file: string; saved_as: string }[]
  /** 别的原因（磁盘满、建不出文件夹……）没能存进项目的结果，项目相对路径（ADR 0255）；没有就不出现 */
  failed_writes?: string[]
  figure_snapshot_invalidation?: FigureSnapshotInvalidation
  artifact_source?: unknown
  /** 来源驱动策略（`script-backed-figure-v1`）的准入结论：状态、重画摘要、差异度量（ADR 0139） */
  source_backed?: unknown
  /** 无 source_policy 的 PNG 渲染：产物未与已存字节核对（#1145，只标记不拒绝） */
  source_unverified?: { reason: string; kind: string }
  rev: number
  manifest: Manifest
  warnings?: string[]
  /**
   * 阶段计时（毫秒）：worker 的 script_build_ms / patch_apply_ms /
   * canvas_draw_ms / manifest_ms + 控制面的 queue_wait_ms / total_ms。
   * 键集合随后端演进，前端只存不解释（暂无 UI）。
   */
  timings?: Record<string, number>
  /**
   * 本次渲染的预览 SVG（请求带 inline_svg 时才有）。**与 manifest 同一响应
   * 才能保证配对**：单独 GET /api/engine/svg 读的是磁盘上那一份，另一个变体
   * 或另一个标签页的渲染插进来就会拿到别人的图，而元素框还是这次的。
   */
  svg?: string
  /**
   * 这一版预览该用哪种表示法（ADR 0022）。**加字段协议**：老后端不返回它，
   * 前端按 `vector` 解读，行为与从前逐字节一致。
   *
   * `mode === 'raster'` 时 `svg` **不出现**——那不是渲染失败，是引擎按硬闸
   * 决定不把那份 SVG 读进内存（issue #181：读一份 126 MB 的预览 SVG 就能
   * 让服务进程峰值 RSS 到 1.2 GB，而它一个字节都还没到浏览器）。
   */
  preview?: PreviewMetadata
  /**
   * 这张图还欠着几条还原（引擎撤掉改动时还原抛了、账还留着，下一次渲染重试；Codex #549
   * 第八轮）。> 0 = live Figure 与文档不一致。老后端不给这个字段，按 0 读。
   */
  unrestored?: number
  /**
   * 只在**这一次响应真的发生了项目环境自动接手**时出现（ADR 0018）：
   * 内置环境缺包 → Tavotto 自己找到并换用了项目的 `.venv`。界面据此给一条
   * 轻量 toast（「已自动使用这个项目的 Python 环境」），不弹阻断式对话框——
   * 用户点的是「渲染」，不是「读一段技术说明」。
   */
  environment_switched?: {
    source: EngineSource
    /** 项目相对路径 */
    python: string
    /** 因为缺哪个包才切的 */
    module: string
  }
}

export class EngineError extends Error {
  figureSnapshotInvalidation?: FigureSnapshotInvalidation
  params?: Record<string, unknown>
  retryable?: boolean
  traceback: string
  /**
   * 机器可读的原因，界面据此换成对应的出口而不是甩错误文字：
   *   no_worker_python         没有可用的渲染环境（源码/pip 安装模式）
   *   bundled_runtime_missing  桌面版该带的内置环境没带 → 让用户重装
   *   bundled_runtime_invalid  内置环境残缺/损坏 → 同上
   *   missing_dependency       脚本要的包当前环境里没有 → 让用户换自己的环境
   */
  code: string
  /** code === 'missing_dependency' 时缺的那个包名 */
  module: string
  /** 缺依赖的后端分类；平台限制不能通过更换本机 Python 补齐 */
  installRoute?: string
  /**
   * `missing_dependency` 且**项目环境自动接手也没成**时的结构化原因
   * （ADR 0018）。有它才能把「这个项目附近没有虚拟环境」和「找到了但它
   * 也没有这个包」分开引导。
   */
  projectEnv?: ProjectEnvFailure
  /**
   * `missing_dependency` 时「这个包能怎么修」（ADR 0019）。解析不出可信包名
   * 时 `requirement` 为 null，界面据此**不给**一键安装。
   */
  dependencyRepair?: DependencyRepairOffer
  /**
   * `workdir_confirmation_required`（U03）时「需要用户先选运行目录」的结构化载荷——
   * 它不是错误块该显示的东西，是一次确认框（`WorkdirConfirmDialog`）。
   */
  confirmation?: WorkdirConfirmation
  /** `explicit_python_unusable` / `project_python_unusable` 时是哪一条显式选择、为什么 */
  explicit?: ExplicitInterpreterFailure
  /**
   * `dependency_preparation_required`（U04）时「脚本开跑要的包目标环境里没有、能一次装全」的
   * 整份联合计划——同样不是错误块，是一次授权（`DependencyPrepareDialog`）。
   */
  dependencyPreparation?: DependencyPreparationOffer
  /**
   * 数据找不到（ADR 0106）：`missing_input`（说得出缺的是哪一串）或「脚本跑完没出图」时脚本里写着、
   * 此刻哪儿都找不到的路径——一次「指认数据位置」的对话框（`MissingInputDialog`），不是错误文字。
   */
  missingInput?: MissingInputOffer
  /**
   * 沙盒里 glob / listdir / exists / C++ 读取器落空、同一个相对目标在脚本目录里找得到（#1254，ADR 0084 运行时证据）：
   * 与首开确认框同形的「在脚本目录里运行」引导。只诊断——不是 `confirmation`（那是起会话前要先答的门），码不变。
   */
  workdirHint?: WorkdirConfirmation
  constructor(
    message: string,
    traceback = '',
    code = '',
    module = '',
    projectEnv?: ProjectEnvFailure,
    dependencyRepair?: DependencyRepairOffer,
    extra?: {
      figureSnapshotInvalidation?: FigureSnapshotInvalidation
      params?: Record<string, unknown>
      retryable?: boolean
      installRoute?: string
      confirmation?: WorkdirConfirmation
      explicit?: ExplicitInterpreterFailure
      dependencyPreparation?: DependencyPreparationOffer
      missingInput?: MissingInputOffer
      workdirHint?: WorkdirConfirmation
    },
  ) {
    super(message)
    this.figureSnapshotInvalidation = extra?.figureSnapshotInvalidation
    this.params = extra?.params
    this.retryable = extra?.retryable
    this.installRoute = extra?.installRoute
    this.traceback = traceback
    this.code = code
    this.module = module
    this.projectEnv = projectEnv
    this.dependencyRepair = dependencyRepair
    this.confirmation = extra?.confirmation
    this.explicit = extra?.explicit
    this.dependencyPreparation = extra?.dependencyPreparation
    this.missingInput = extra?.missingInput
    this.workdirHint = extra?.workdirHint
  }
}

/** 渲染环境缺件类错误：这些不是「脚本报错」，不该给 traceback 而该给出口 */
export const ENVIRONMENT_CODES = [
  'no_worker_python',
  'bundled_runtime_missing',
  'bundled_runtime_invalid',
  'missing_dependency',
] as const

export interface EngineRenderOptions extends ArtifactRequestFields {
  figure_origin?: FigureOrigin
  /** 显式计算图表状态；与完整 patches 一起走同一次配对渲染。 */
  chart?: PanelChartState
  chart_source?: ChartSourceRef
  /**
   * 计算图表的坐标合同（`panel.chartFrame?.renderProfile`，仅 /2 面板携带）。
   * 同一 chart 不同坐标语义不能共用渲染身份；/1 面板不传，请求形状逐字不变。
   */
  render_profile?: 'native-manifest/1' | 'native-manifest/2'
  signal?: AbortSignal
  /**
   * 这一次预览 SVG 里**嵌入位图**的 dpi（不给 = worker 的默认）。
   * 只对含图像的面板有意义：连续调整期间降到 100 能省三分之一往返、
   * 四分之三传输；纯矢量图上一分钱都不值（docs/perf-baseline.md）。
   */
  previewDpi?: number
  /**
   * 这次渲染的意图（后端闭集，缺省 = foreground）。`neighbour` = 同步器「顺手补渲染」视口里别的图
   * （跨图对齐，ADR 0128）：后端不为它刷新 LRU、需要冷启动而会话池已满时回 409
   * `background_render_deferred`（见 `lib/renderPurpose`），**不是失败**。
   */
  purpose?: RenderPurpose
  /**
   * 请求后端在成功响应里附带**本次**执行的正面证据（`figure_execution`）。
   * 只增加证据：缺证据时字段省略，普通成功不受影响。
   */
  includeFigureExecution?: boolean
}

/**
 * 重复交接命中已显示面板时回给后端的「当前渲染状态」（ADR 0131 第六节修订 2026-10-18）。
 * 形状与 `handoffreceipt.parse_ack` 同源：`ok` 带 manifest 元素数、`failed` 带稳定 code、
 * `displayed` = 显示着但拿不出这一版的精确渲染。走会话 cookie，不新造凭据。
 */
export type HandoffDisplayAck =
  | { id: string; status: 'ok'; manifest_elements: number }
  | { id: string; status: 'failed'; code: string }
  | { id: string; status: 'displayed' }

/** 旁路：失败（老后端 404 / 网络）一律吞掉——CLI 那头回落到等超时，与没有这条确认时一样。 */
export async function postHandoffDisplayAck(ack: HandoffDisplayAck): Promise<void> {
  try {
    await fetch(apiUrl('/api/handoff/display-ack'), withProject({
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(ack),
    }))
  } catch {
    /* 旁路 */
  }
}

/**
 * 后台预热（ADR 0160）：让后端提前为这张图**取渲染会话**（不 build、不出图、不写盘、不发事件）。
 * 纯旁路：任何失败（老后端 404 / 网络）一律吞掉，界面什么都不显示。
 */
export async function postEnginePrewarm(id: string): Promise<void> {
  try {
    await fetch(apiUrl('/api/engine/prewarm'), withProject({
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ id }),
    }))
  } catch {
    /* 旁路 */
  }
}

export async function engineRender(
  id: string,
  patches: unknown[],
  opts: EngineRenderOptions = {},
): Promise<EngineRenderResponse> {
  const origin = checkedFigureOrigin(id, opts.figure_origin, opts)
  const claim = projectClaim(undefined, opts.signal)
  const res = await fetch(apiUrl('/api/engine/render'), withProject({
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    // inline_svg 恒发：SVG 必须与 manifest 原子配对（见 EngineRenderResponse.svg）
    body: JSON.stringify({
      id,
      patches,
      inline_svg: true,
      ...(origin !== undefined ? { figure_origin: origin } : {}),
      ...(opts.chart ? { chart: structuredClone(opts.chart) } : {}),
      ...(opts.chart_source !== undefined ? { chart_source: structuredClone(opts.chart_source) } : {}),
      ...(opts.chart && opts.render_profile !== undefined ? { render_profile: opts.render_profile } : {}),
      source_policy: opts.source_policy,
      expected_source: opts.expected_source,
      ...(opts.confirmed_reconstruction_sha256 ? { confirmed_reconstruction_sha256: opts.confirmed_reconstruction_sha256 } : {}),
      ...(opts.previewDpi ? { preview_dpi: opts.previewDpi } : {}),
      ...(opts.purpose && opts.purpose !== 'foreground' ? { purpose: opts.purpose } : {}),
      ...(opts.includeFigureExecution ? { include_figure_execution: true } : {}),
    }),
    signal: opts.signal,
  }))
  const body = await res.json().catch(() => ({}) as Record<string, unknown>)
  if (!res.ok) {
    noteProjectGone(res.status, body, claim)
    throw new EngineError(
      (body.error as string) || t('render.failed', { ns: 'errors', status: res.status }),
      (body.traceback as string) || '',
      (body.code as string) || '',
      (body.module as string) || '',
      body.project_env as ProjectEnvFailure | undefined,
      body.dependency_repair as DependencyRepairOffer | undefined,
      {
        figureSnapshotInvalidation: body.figure_snapshot_invalidation as FigureSnapshotInvalidation | undefined,
        params: body.params as Record<string, unknown> | undefined,
        retryable: body.retryable as boolean | undefined,
        installRoute: body.install_route as string | undefined,
        confirmation: body.confirmation as WorkdirConfirmation | undefined,
        explicit: body.explicit as ExplicitInterpreterFailure | undefined,
        dependencyPreparation: body.dependency_preparation as
          | DependencyPreparationOffer
          | undefined,
        missingInput: body.missing_input as MissingInputOffer | undefined,
        workdirHint: body.workdir_hint as WorkdirConfirmation | undefined,
      },
    )
  }
  if (opts.source_policy) {
    const g = verifiedSource(body.artifact_source, id, opts.source_policy)
    if (opts.expected_source && (g.bytesSha256 !== opts.expected_source.bytes_sha256 || g.sizeBytes !== opts.expected_source.size_bytes)) throw new ArtifactValidationError('source_changed')
  }
  verifyFigureOriginRender(origin, body)
  return body as EngineRenderResponse
}

function checkedFigureOrigin(id: string, origin: FigureOrigin | undefined, input?: EngineRenderOptions): FigureOrigin | undefined {
  if (origin === undefined) return undefined
  if (!validFigureOrigin(origin, id)) throw new EngineError('Invalid historical Figure input.', '', 'svg_source_unavailable')
  if (input && [input.chart, input.chart_source, input.source_policy, input.expected_source, input.confirmed_reconstruction_sha256].some(value => value !== undefined)) {
    throw new EngineError('Historical Figure inputs cannot be combined with a current source selection.', '', 'svg_source_unavailable')
  }
  return structuredClone(origin)
}

/** Echo identifies the captured input; it does not grant geometry without a paired draw. */
function verifyFigureOriginEcho(origin: FigureOrigin | undefined, response: unknown): void {
  if (origin === undefined) return
  const actual = response && typeof response === 'object' ? (response as { figure_origin?: unknown }).figure_origin : undefined
  if (!validFigureOrigin(actual, origin.snapshot.sourceId) || !sameFigureOrigin(origin, actual)) {
    throw new EngineError('The historical Figure input could not be verified.', '', 'svg_source_unavailable')
  }
}

/**
 * A verified cold-replay adoption: the same input P and owner re-pointed to the
 * replayed receipt's reference. Anything else about the echo stays a mismatch.
 */
function replayAdoptionOf(sent: FigureOrigin, adopted: unknown): FigureOrigin | undefined {
  if (adopted === undefined || !validFigureOrigin(adopted, sent.snapshot.sourceId)) return undefined
  const next = adopted as FigureOrigin
  if (sameFigureOrigin(sent, next)) return undefined
  if (next.snapshot.sourceId !== sent.snapshot.sourceId ||
      next.snapshot.patchHash !== sent.snapshot.patchHash ||
      !sameFigureOrigin(next.snapshot.executionOwner, sent.snapshot.executionOwner) ||
      figureOriginIdentity(next.patches) !== figureOriginIdentity(sent.patches)) return undefined
  return next
}

export function verifyFigureOriginRender(origin: FigureOrigin | undefined, response: EngineRenderResponse): FigureOrigin | undefined {
  if (origin !== undefined && response.figure_origin_adopted === true) {
    const adopted = replayAdoptionOf(origin, response.figure_origin)
    if (adopted !== undefined) {
      if (!response || !response.manifest ||
          (response.preview?.mode !== 'raster' && (typeof response.svg !== 'string' || !response.svg))) {
        throw new EngineError('The historical Figure response has no matching pixels and geometry.', '', 'svg_source_unavailable')
      }
      return adopted
    }
  }
  verifyFigureOriginEcho(origin, response)
  if (origin !== undefined && (!response || !response.manifest ||
      (response.preview?.mode !== 'raster' && (typeof response.svg !== 'string' || !response.svg)))) {
    throw new EngineError('The historical Figure response has no matching pixels and geometry.', '', 'svg_source_unavailable')
  }
  return undefined
}

/**
 * 按出版规范修一张图（ADR 0080）：后端算计划、真实渲染、对着修改前逐项裁决。
 *
 * **只算不写**：通过时回 `ok: true` 与这张图**最终的全量 override 列表**，由调用方
 * 一次 commit 写进文档；不通过时 `ok: false`、`patches` 原样是发上去的那份，
 * 调用方一个字不改。`only` 点名要修的 `(规则, gid)`；不给 = 全部（建议档不在内）。
 */
export interface SpecFixResponse {
  figure_origin?: FigureOrigin
  ok: boolean
  /** `done` / `nothing_to_do` / `font_unavailable` / `constraint_conflict` / `protected_changed` / `not_resolved` / `unsupported` / `budget_exceeded` */
  exit: string
  patches: { gid: string; prop: string; value: unknown }[]
  changes: { rule: string; gid: string; prop: string; before: unknown; after: unknown }[]
  skipped: { rule: string; gid: string; reason: string }[]
  unresolved: { rule: string; gid: string }[]
  blocking: { id: string; gids: string[]; bucket: string }[]
  adjustments: unknown[]
  /**
   * 这次事务里有一次渲染带 warning 或抛了：热 worker 的状态不可信，后端已把它作废（下一次
   * 请求重新起、按全量列表重放）。调用方没提交结果时要按此刻的列表重放一次。老后端不带。
   */
  worker_retired?: boolean
  /**
   * 这次事务里有一次渲染不干净，热态不是发出去的那份：调用方没提交结果时要按此刻的列表
   * 重放一次。safe worker 时与 `worker_retired` 同真；native 会话不作废（ADR 0021），
   * 只有这一个为真——引擎把还原失败的键留在账上，重放时自动重试。老后端不带。
   */
  replay_required?: boolean
}

const isStr = (v: unknown): v is string => typeof v === 'string'
const isRec = (v: unknown): v is Record<string, unknown> =>
  typeof v === 'object' && v !== null && !Array.isArray(v)

/**
 * 成功体的形状：**调用方会读的每一个字段**都验过（Codex #549 第七轮 P1）。缺一个就不是
 * 「修好了 / 没修成」，是「不知道」——交给调用方的不确定路径，不许在消费处才炸。
 */
function isSpecFixResponse(body: Record<string, unknown>): boolean {
  return (
    typeof body.ok === 'boolean' &&
    isStr(body.exit) &&
    Array.isArray(body.patches) &&
    body.patches.every((p) => isRec(p) && isStr(p.gid) && isStr(p.prop) && 'value' in p) &&
    Array.isArray(body.skipped) &&
    body.skipped.every((s) => isRec(s) && isStr(s.rule) && isStr(s.gid) && isStr(s.reason)) &&
    (body.worker_retired === undefined || typeof body.worker_retired === 'boolean') &&
    (body.replay_required === undefined || typeof body.replay_required === 'boolean')
  )
}

export async function engineSpecfix(
  id: string,
  patches: unknown[],
  scale: number,
  profile: unknown,
  only?: { rule: string; gid: string }[],
  source: Pick<EngineRenderOptions, 'figure_origin'> = {},
  pj: string | null = currentProjectId(),
): Promise<SpecFixResponse> {
  const origin = checkedFigureOrigin(id, source.figure_origin, source)
  const claim = projectClaim(pj)
  const res = await fetch(apiUrlFor('/api/engine/specfix', pj), withProjectFor({
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ id, patches, scale, profile, ...(only ? { only } : {}), ...(origin === undefined ? {} : { figure_origin: origin }) }),
  }, pj))
  const body = await res.json().catch(() => ({}) as Record<string, unknown>)
  if (!res.ok) {
    noteProjectGone(res.status, body, claim)
    throw new EngineError(
      (body.error as string) || t('render.failed', { ns: 'errors', status: res.status }),
      (body.traceback as string) || '',
      (body.code as string) || '',
      (body.module as string) || '',
      undefined,
      undefined,
      { params: body.params as Record<string, unknown> | undefined },
    )
  }
  // 形状不对 = 没拿到（代理页、别的服务占了端口、半截的响应），不是「修好了」
  if (!isSpecFixResponse(body)) {
    throw new EngineError(t('render.failed', { ns: 'errors', status: res.status }), '', 'bad_shape', '')
  }
  verifyFigureOriginEcho(origin, body)
  return body as unknown as SpecFixResponse
}

/** 一键排版（ADR 0199）的请求体；字段形状与 `app.api_pro_quick_layout_plan` 一一对应 */
export interface QuickLayoutRequest {
  /** 只有格子版面板退回原有排法时带（工具条直接排不带） */
  grid?: true
  /** `key` = 画布上的面板对象 id；`id` = `panel.fileId`（与 engineSpecfix 同一个 id）；`patches` = 此刻的全量覆盖列表（B0） */
  panels: { key: string; id: string; patches: unknown[]; box: [number, number, number, number]; layout_aspects?: string[]; rigid?: boolean; view?: { rotation: number; crop: { x: number; y: number; w: number; h: number } | null } }[]
  /** 不能改图幅的面板（非图、旋转 / 翻转、位图）：只当障碍物 / 固定盒子 */
  /** `id` / `patches`：那张图可能自带 (a)(b)，后端渲一次读出占用的字母（不改它） */
  fixed: { key: string; box: [number, number, number, number]; id?: string; patches?: unknown[] }[]
  /** 画布上的「(a)」形文字：后端据此知道哪些字母已被不参与排版的图占用 */
  page_labels?: { text: string; x: number; y: number }[]
  page: { w: number; h: number; margin: number }
  /** auto = 用户没选过宽度：按规范的双栏；规范没写栏宽时单张多子图保持原宽 */
  target: 'single' | 'double' | 'page' | 'auto'
  gap_mm: number
  profile: unknown
  label_pt: number
  /** 同时按规范修文字和线条（工具条小下拉里的开关） */
  fix_spec: boolean
  /** 仅在多脚本排版并按规范修正时请求协调轴字号，缺省沿用逐图修正。 */
  match_axis_text?: boolean
  /** 列数；null = 按各图现在大致的摆放位置认行列（互相压住时后端退回自动网格） */
  columns: number | null
  /** keep = 在当前页面 w×h 里排；fit = 页宽 = 目标期刊宽、页高跟着内容 */
  canvas: 'keep' | 'fit'
  /**
   * 拖分隔线得到的行 / 列相对权重（图框尺寸的占比）；`rows_mm` = 每行图框的绝对高度（mm，取自预览框），
   * 求解器原样采用，保证结果与松手前的预览一致
   */
  ratios?: { cols?: number[]; rows?: number[]; rows_mm?: number[] }
  /** 多图排版助手的意图（ADR 0235）：面板用 `key`（画布对象 id）；后端核对，不合规整份忽略 */
  intent?: {
    order?: string[]
    compare?: string[][]
    emphasis?: string | null
    /** 主图占几行几列（用户说了才有；上限由组件判，超了回 `span_too_big`）——ADR 0235 2026-12-09 修订 */
    span?: [number, number]
    /** 主图贴着哪一边（用户说了才有） */
    placement?: LayoutPlacement
    rationale?: string
  }
}

/** 主图方位（闭集，与后端 `layoutintent.PLACEMENTS` 同一组词） */
export type LayoutPlacement = 'left' | 'top' | 'right' | 'bottom'

/** 按求解结果算的版面事实（后端 `layoutintent.describe`）：界面据它说一句版面，不用模型事先写的话 */
export interface QuickLayoutFacts {
  rows: number
  cols: number
  /** 有主图且它在网格里才有；`side` = 主图实际贴着的那一边，哪边都不贴 = null */
  main?: { key: string; span: [number, number]; side: LayoutPlacement | null }
}

export type QuickLayoutFailureCode =
  | 'not_licensed'
  | 'unavailable'
  | 'too_few'
  | 'invalid_plan'
  | 'not_converged'
  | 'render_failed'
  | 'page_too_small'
  /** 图内排版：组件太旧、不认图内排版的命令（ADR 0199 §十二） */
  | 'pro_outdated'
  /** 图内排版：图里有认不出归属、又挡路的元素 */
  | 'figure_obstacle'
  /** 格子版面板：列候选的任务过期了（前端自动重列一次）/ 被后来的一轮取消了（静默） */
  | 'expired'
  | 'cancelled'

/** 求解器回的网格：行列数、每张图（画布对象 id）在哪一格、行 / 列相对权重 */
export interface QuickLayoutGrid {
  rows: number
  cols: number
  cells: Record<string, [number, number]>
  col_ratios: number[]
  row_ratios: number[]
  /** 主图跨格（ADR 0235，组件 pro_api 2）：`{图: [占几行, 占几列]}`；没有跨格 = 缺席 */
  spans?: Record<string, [number, number]>
  /** 每行撑满栏宽的网格（组件 2026-12-14 起）：每行几张；`cols` 是各行张数的最小公倍数拆出的刻度，说版面用 `max(per_row)` */
  per_row?: number[]
}

/** 意图的处置：`applied` 排成了没有；`tier` 1 = 开源侧骨架、2 = 组件原生、0 = 核对不过；`dropped` 档 1 做不到而略去的；`reason` 没排成的原因码 */
export interface QuickLayoutIntentResult {
  applied: boolean
  tier: 0 | 1 | 2
  reason?: string
  /** `placement`：要的方位没落实（组件不认方位，或结果里主图不贴那一边） */
  dropped?: ('emphasis' | 'compare' | 'placement')[]
  /** 按求解结果算的版面事实；网格说不出时缺席 */
  layout?: QuickLayoutFacts
}

/**
 * `in_figure`：这次排的是一张图里面的子图（ADR 0199 §十二）；`label_offset_varied`：为绕开图里原地不动的元素，
 * 个别标签的偏移与别的不同（暂不出文案）；`columns_reduced`：原来的列数放不下文字，自动减到 `count` 列
 */
export type QuickLayoutNoteCode = 'equal_aspect' | 'spec_not_fixed' | 'in_figure' | 'label_offset_varied' | 'columns_reduced' | 'crowded'

/** 按规范改过哪几类（封闭集合；关着开关或没改动 = 空） */
export type QuickLayoutSpecChange =
  | 'font_family'
  | 'font_size'
  | 'line_width'
  | 'tick_direction'
  | 'legend_frame'
  | 'text_weight'
  | 'other'

export type QuickLayoutResponse =
  | {
      ok: true
      panels: { key: string; patches: { gid: string; prop: string; value: unknown }[]; box: [number, number, number, number]; index?: number; layout_aspects?: string[]; rigid?: boolean }[]
      /** `index`：整页连续编号时这个标签是第几个字母（0 = a）；缺席 = 按数组顺序。`panels[].index` = 这张图的第一个字母 */
      labels: { key: string; x: number; y: number; index?: number }[]
      notes: { code: QuickLayoutNoteCode; ref: string; count?: number }[]
      spec_changes: QuickLayoutSpecChange[]
      /** 页面收紧到「内容外框 + 页边距」：一键排版的结果就是最终那张图（ADR 0199 §五） */
      page: { w: number; h: number }
      /** 自动适应内容后仍超过建议页高时，给出建议值，单位 mm */
      height_advice_mm?: number
      /** 主绘图区过小时，返回最短边实测值，单位 mm */
      small_plot_mm?: number
      /** 上面那个最小绘图区在哪张图里（`panels[].key`） */
      small_plot_ref?: string
      /** 网格（拖分隔线重排用）；后端说不出 = null（图内排版没有网格） */
      grid: QuickLayoutGrid | null
      replay_required: boolean
      /** 每张图里面排完都与原来看不出差别（各处 ≤ 0.3 mm、样式没改）；摆放与序号由前端自己比 */
      unchanged?: boolean
      /** `figure` = 图内排版（只有一张可排的图，含单主轴）；多图排版不带 */
      mode?: 'figure'
      /** 请求带了 `intent` 才有 */
      intent?: QuickLayoutIntentResult
    }
  /** `refs`：是哪几张图造成的（画布对象 id），说不出就是空 / 缺席；`why`：同一个码下的具体原因（图例避让后仍压住数据 / 刻度、没有主坐标轴、退回版面小到看不清） */
  | { ok: false; code: QuickLayoutFailureCode; refs?: string[]; why?: 'legend_overlap' | 'no_axes' | 'unreadable'; replay_required?: boolean }

const isBox = (v: unknown): v is [number, number, number, number] =>
  Array.isArray(v) && v.length === 4 && v.every((n) => typeof n === 'number' && Number.isFinite(n))

const QUICK_LAYOUT_FAILURES: ReadonlySet<string> = new Set([
  'not_licensed',
  'unavailable',
  'too_few',
  'invalid_plan',
  'not_converged',
  'render_failed',
  'page_too_small',
  'pro_outdated',
  'figure_obstacle',
  'expired',
  'cancelled',
])
const QUICK_LAYOUT_NOTES: ReadonlySet<string> = new Set(['equal_aspect', 'spec_not_fixed', 'in_figure', 'label_offset_varied', 'columns_reduced', 'crowded'])
const QUICK_LAYOUT_SPEC_CHANGES: ReadonlySet<string> = new Set([
  'font_family',
  'font_size',
  'line_width',
  'tick_direction',
  'legend_frame',
  'text_weight',
  'other',
])

const isCount = (v: unknown): v is number => typeof v === 'number' && Number.isInteger(v) && v >= 1
const isWeights = (v: unknown, n: number): boolean =>
  Array.isArray(v) && v.length === n && v.every((x) => typeof x === 'number' && Number.isFinite(x) && x > 0)

/** `grid`：null / 缺席都行（后端说不出网格）；给了就必须自洽，否则整份当形状不对 */
function isQuickLayoutGrid(g: unknown): boolean {
  if (g === null || g === undefined) return true
  if (!isRec(g) || !isCount(g.rows) || !isCount(g.cols) || !isRec(g.cells)) return false
  const rows = g.rows
  const cols = g.cols
  const spansOk =
    g.spans === undefined ||
    (isRec(g.spans) &&
      Object.values(g.spans).every(
        (rc) =>
          Array.isArray(rc) && rc.length === 2 && Number.isInteger(rc[0]) && rc[0] >= 1 && rc[0] <= rows && Number.isInteger(rc[1]) && rc[1] >= 1 && rc[1] <= cols,
      ))
  const perRowOk = g.per_row === undefined || (Array.isArray(g.per_row) && g.per_row.length === rows && g.per_row.every(isCount))
  return (
    spansOk &&
    perRowOk &&
    isWeights(g.col_ratios, cols) &&
    isWeights(g.row_ratios, rows) &&
    Object.values(g.cells).every(
      (rc) =>
        Array.isArray(rc) &&
        rc.length === 2 &&
        Number.isInteger(rc[0]) && rc[0] >= 0 && rc[0] < rows &&
        Number.isInteger(rc[1]) && rc[1] >= 0 && rc[1] < cols,
    )
  )
}

const isLetterIndex = (v: unknown): boolean => v === undefined || (typeof v === 'number' && Number.isInteger(v) && v >= 0 && v < 26)

/** 成功体 / 失败体的形状核对：形状不对 = 没拿到，不是「排好了」 */
function isQuickLayoutResponse(body: Record<string, unknown>): boolean {
  if (body.replay_required !== undefined && typeof body.replay_required !== 'boolean') return false
  if (body.ok === false)
    return (
      isStr(body.code) &&
      QUICK_LAYOUT_FAILURES.has(body.code) &&
      (body.refs === undefined || (Array.isArray(body.refs) && body.refs.every(isStr))) &&
      (body.why === undefined || body.why === 'legend_overlap' || body.why === 'no_axes' || body.why === 'unreadable')
    )
  return (
    body.ok === true &&
    (body.mode === undefined || body.mode === 'figure') &&
    (body.unchanged === undefined || typeof body.unchanged === 'boolean') &&
    (body.intent === undefined || (isRec(body.intent) && typeof body.intent.applied === 'boolean')) &&
    (body.height_advice_mm === undefined ||
      (typeof body.height_advice_mm === 'number' && Number.isFinite(body.height_advice_mm) && body.height_advice_mm > 0)) &&
    (body.small_plot_mm === undefined ||
      (typeof body.small_plot_mm === 'number' && Number.isFinite(body.small_plot_mm) && body.small_plot_mm > 0)) &&
    (body.small_plot_ref === undefined || typeof body.small_plot_ref === 'string') &&
    isQuickLayoutGrid(body.grid) &&
    Array.isArray(body.panels) &&
    body.panels.every(
      (p) =>
        isRec(p) &&
        isStr(p.key) &&
        isBox(p.box) &&
        isLetterIndex(p.index) &&
        (p.layout_aspects === undefined || (Array.isArray(p.layout_aspects) && p.layout_aspects.every(isStr))) &&
        Array.isArray(p.patches) &&
        p.patches.every((x) => isRec(x) && isStr(x.gid) && isStr(x.prop) && 'value' in x),
    ) &&
    Array.isArray(body.labels) &&
    body.labels.every(
      (l) => isRec(l) && isStr(l.key) && isLetterIndex(l.index) && typeof l.x === 'number' && Number.isFinite(l.x) && typeof l.y === 'number' && Number.isFinite(l.y),
    ) &&
    isRec(body.page) &&
    typeof body.page.w === 'number' && Number.isFinite(body.page.w) && body.page.w > 0 &&
    typeof body.page.h === 'number' && Number.isFinite(body.page.h) && body.page.h > 0 &&
    Array.isArray(body.notes) &&
    body.notes.every((n) => isRec(n) && isStr(n.code) && QUICK_LAYOUT_NOTES.has(n.code) && isStr(n.ref)) &&
    Array.isArray(body.spec_changes) &&
    body.spec_changes.every((c) => isStr(c) && QUICK_LAYOUT_SPEC_CHANGES.has(c))
  )
}

/**
 * 一键排版的方案（ADR 0199）：**只算不写**，回每张图最终的全量覆盖、新摆放与标签位置，由前端一次 commit。
 * 失败体（`ok: false`）是正常返回；传输 / 形状不对才抛（调用方当「不知道」处理并重放）。
 */
export async function quickLayoutPlan(body: QuickLayoutRequest): Promise<QuickLayoutResponse> {
  const claim = projectClaim()
  const res = await fetch(apiUrl('/api/pro/quick-layout/plan'), withProject({
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body),
  }))
  const out = await res.json().catch(() => ({}) as Record<string, unknown>)
  if (!res.ok) {
    noteProjectGone(res.status, out, claim)
    throw new EngineError(
      (out.error as string) || t('render.failed', { ns: 'errors', status: res.status }),
      (out.traceback as string) || '',
      (out.code as string) || '',
      (out.module as string) || '',
      undefined,
      undefined,
      { params: out.params as Record<string, unknown> | undefined },
    )
  }
  if (!isQuickLayoutResponse(out)) {
    throw new EngineError(t('render.failed', { ns: 'errors', status: res.status }), '', 'bad_shape', '')
  }
  if (out.ok === true && out.grid === undefined) out.grid = null
  return out as unknown as QuickLayoutResponse
}

// --- 一键排版格子版：先列候选（只算几何），再逐个渲染核验；都只算不写 ---

export interface QuickLayoutGridRequest extends QuickLayoutRequest {
  options: { same_size: boolean; group_adjacent: boolean; inner_reorder: boolean }
}

export interface QuickLayoutCandidateMeta {
  id: string
  /** 不认识的代号照收：界面不给它起名 */
  name_code: string
  recommended: boolean
  renumber: boolean
  page: { w: number; h: number }
  columns: number
  rows: number
}

export type QuickLayoutGridList =
  | { ok: true; job: string; candidates: QuickLayoutCandidateMeta[]; ignored_options: string[]; reason: 'no_fit' | 'no_fit_width' | null }
  | Extract<QuickLayoutResponse, { ok: false }>

export type QuickLayoutGridResult =
  | { ok: true; candidate: QuickLayoutCandidateMeta; result: Extract<QuickLayoutResponse, { ok: true }> }
  | Extract<QuickLayoutResponse, { ok: false }>

/** 任务过期 / 被取消：非 200 也按普通回包交给面板处理，不当请求出错 */
const QUICK_LAYOUT_GONE: ReadonlySet<string> = new Set(['expired', 'cancelled'])

const isPage = (v: unknown): boolean =>
  isRec(v) && typeof v.w === 'number' && Number.isFinite(v.w) && v.w > 0 && typeof v.h === 'number' && Number.isFinite(v.h) && v.h > 0

const isCandidate = (c: unknown): boolean =>
  isRec(c) &&
  isStr(c.id) &&
  isStr(c.name_code) &&
  typeof c.recommended === 'boolean' &&
  typeof c.renumber === 'boolean' &&
  isPage(c.page) &&
  isCount(c.columns) &&
  isCount(c.rows)

export async function quickLayoutGridAvailable(): Promise<boolean> {
  const res = await fetch(apiUrl('/api/pro/quick-layout/grid/available'), withProject({}))
  const out = (await res.json().catch(() => ({}))) as Record<string, unknown>
  return res.ok && out.available === true
}

async function postQuickLayoutGrid(path: string, body: unknown, signal: AbortSignal): Promise<Record<string, unknown>> {
  const claim = projectClaim(currentProjectId(), signal)
  const res = await fetch(apiUrl(path), withProject({
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    ...(body === undefined ? {} : { body: JSON.stringify(body) }),
    signal,
  }))
  const out = (await res.json().catch(() => ({}))) as Record<string, unknown>
  if (!res.ok) noteProjectGone(res.status, out, claim)
  if (out.ok === false && isStr(out.code) && QUICK_LAYOUT_GONE.has(out.code)) return { ok: false, code: out.code }
  if (!res.ok) throw new EngineError(t('render.failed', { ns: 'errors', status: res.status }), '', (out.code as string) || '', '')
  return out
}

const badShape = () => new EngineError(t('render.failed', { ns: 'errors', status: 200 }), '', 'bad_shape', '')

export async function quickLayoutGridList(body: QuickLayoutGridRequest, signal: AbortSignal): Promise<QuickLayoutGridList> {
  const out = await postQuickLayoutGrid('/api/pro/quick-layout/grid', body, signal)
  const good =
    out.ok === true
      ? isStr(out.job) &&
        Array.isArray(out.candidates) &&
        out.candidates.every(isCandidate) &&
        Array.isArray(out.ignored_options) &&
        out.ignored_options.every(isStr)
      : isStr(out.code)
  if (!good) throw badShape()
  return out as unknown as QuickLayoutGridList
}

export async function quickLayoutGridCandidate(job: string, id: string, signal: AbortSignal): Promise<QuickLayoutGridResult> {
  const out = await postQuickLayoutGrid(
    `/api/pro/quick-layout/grid/${encodeURIComponent(job)}/candidates/${encodeURIComponent(id)}`,
    undefined,
    signal,
  )
  const good =
    out.ok === true
      ? isCandidate(out.candidate) && isRec(out.result) && out.result.ok === true && isQuickLayoutResponse(out.result)
      : isStr(out.code)
  if (!good) throw badShape()
  if (out.ok === true) (out.result as Record<string, unknown>).grid ??= null
  return out as unknown as QuickLayoutGridResult
}

/** 丢掉一个任务（幂等）；发不出去就算了，服务端闲置会过期 */
export function quickLayoutGridCancel(job: string): void {
  void fetch(apiUrl(`/api/pro/quick-layout/grid/${encodeURIComponent(job)}`), withProject({ method: 'DELETE' })).catch(() => undefined)
}

// --- 投稿核对（ADR 0216，高级功能 `submission-pack`）：后端只算不写，前端逐块画布 commit ---

export interface SubmissionCheckCanvasText {
  /** 页面上的字号（pt） */
  size_pt: number
  /** 字体名；只有泛称（serif / sans-serif）时不给，后端按「没量到」处理 */
  family: string | null
  panel_label: boolean
  /** 只有 Tavotto 自己的子图编号带：它写成什么、是否加粗（ADR 0218，编号写法只在本机比） */
  label?: string
  bold?: boolean
}

export interface SubmissionCheckRequest {
  journal_id: string
  /** 这本期刊的完整规范（与问题面板同一份），免费预检与 specfix 都按它 */
  profile: PublicationProfile
  /** 用户点过的要求：稳定 id = 所有画布；`<稳定 id>@<画布 id>` = 只在那块画布上 */
  accept: string[]
  canvases: {
    key: string
    page: { w: number; h: number }
    canvas_texts: SubmissionCheckCanvasText[]
    /** 画布上每个像子图标签的字都认得出（`isSubLabel`）；拿不准 = false */
    canvas_labels_known: boolean
    /** 画布上除了这张图没有别的对象（改图宽的前提） */
    only_figure: boolean
    panels: { key: string; id: string; patches: PanelOverride[]; box: [number, number, number, number] }[]
  }[]
}

export type SubmissionCheckState = 'pass' | 'choose' | 'fixable' | 'confirm' | 'not_applicable' | 'fixed'

export type SubmissionCheckTarget =
  | { op: 'canvas.width'; width_mm: number }
  | { op: 'text.size'; size_pt: number }
  | { op: 'text.family'; family: string }
  | { op: 'line.width'; width_pt: number }

export interface SubmissionCheckRequirement {
  /** 稳定 id（`v2:<fact_id>` / `v1:<路径>[#<栏>]`）：「逐条一键改」就是把它放进 `accept` 再算一次 */
  id: string
  aliases: string[]
  /** 闭集检查项；null = 只是展示项（色彩模式、文件格式……），只进「需要你确认」 */
  check: string | null
  relation: string | null
  value: unknown
  unit: string | null
  strength: string
  stage: string
  /** 只有 preflight 的行能说「判过」 */
  source_state: 'preflight' | 'advice' | 'confirm'
  conditions: Record<string, unknown>
  /** 出处：v1 带 `path`，v2 带 `fact_id`；原文、截图、链接只在本机 */
  origin: Record<string, unknown>
  /** 文件格式的名单（不带条件的）里本应用导得出的几种；其余要求是空数组 */
  formats?: string[]
  /** 保存时转为 CMYK（前端按这次的保存选择写，ADR 0256） */
  will_convert?: boolean
  /** 保存后按成品量出来的结论：全部是 CMYK / 有图仍为 RGB（前端写） */
  saved_color?: 'cmyk' | 'rgb'
  /** 色彩模式要求的归类（后端 `color_modes`）；判不了、不是色彩模式 = null */
  color_mode?: 'rgb' | 'cmyk' | 'print_cmyk' | null
  /** 单个图文件大小上限的两条字节线（后端 `file_size_cap`）；别的行 = null */
  file_size?: { pass_max: number; over_above: number } | null
  /** 前端按这次保存下的结论：期刊要 CMYK，导出的是 RGB */
  needs_conversion?: boolean
  state: SubmissionCheckState
  per_canvas: { canvas: string; state: SubmissionCheckState; target?: SubmissionCheckTarget; /** 量到的值超过了这条上限（最大高度） */ over?: boolean; /** 量到的值小于这条下限（最小宽度） */ under?: boolean; /** 写出的 PDF 里有字体没嵌入（字体嵌入） */ unembedded?: boolean; /** 子图编号写法与这条不一致 */ mismatch?: boolean; /** 成品量出来仍是 RGB（色彩模式） */ rgb?: boolean }[]
}

export type SubmissionCheckFailure =
  | 'not_licensed'
  | 'unavailable'
  | 'invalid_plan'
  | 'render_failed'
  | 'journal_unknown'

export type SubmissionCheckResponse =
  | {
      ok: true
      canvases: { key: string; page: { w: number; h: number }; figures: { key: string; patches: PanelOverride[]; box: [number, number, number, number] }[] }[]
      requirements: SubmissionCheckRequirement[]
      skipped: { key: string; reason: string }[]
      replay_required?: boolean
    }
  | { ok: false; code: SubmissionCheckFailure; replay_required?: boolean }

const SUBMISSION_STATES: ReadonlySet<string> = new Set(['pass', 'choose', 'fixable', 'confirm', 'not_applicable', 'fixed'])
const SUBMISSION_FAILURES: ReadonlySet<string> = new Set(['not_licensed', 'unavailable', 'invalid_plan', 'render_failed', 'journal_unknown'])
const isNum = (v: unknown): v is number => typeof v === 'number' && Number.isFinite(v)

function isSubmissionTarget(t: unknown): boolean {
  if (t === undefined) return true
  if (!isRec(t)) return false
  if (t.op === 'canvas.width') return isNum(t.width_mm) && t.width_mm > 0
  if (t.op === 'text.size') return isNum(t.size_pt) && t.size_pt > 0
  if (t.op === 'text.family') return isStr(t.family) && t.family.length > 0
  if (t.op === 'line.width') return isNum(t.width_pt) && t.width_pt > 0
  return false
}

/** 成功体 / 失败体的形状核对：形状不对 = 没拿到，按「不知道」处理（重放、文档不动） */
function isSubmissionCheckResponse(body: Record<string, unknown>): boolean {
  if (body.replay_required !== undefined && typeof body.replay_required !== 'boolean') return false
  if (body.ok === false) return isStr(body.code) && SUBMISSION_FAILURES.has(body.code)
  return (
    body.ok === true &&
    Array.isArray(body.canvases) &&
    body.canvases.every(
      (c) =>
        isRec(c) &&
        isStr(c.key) &&
        isRec(c.page) &&
        isNum(c.page.w) && c.page.w > 0 &&
        isNum(c.page.h) && c.page.h > 0 &&
        Array.isArray(c.figures) &&
        c.figures.every(
          (f) =>
            isRec(f) &&
            isStr(f.key) &&
            isBox(f.box) &&
            Array.isArray(f.patches) &&
            f.patches.every((x) => isRec(x) && isStr(x.gid) && isStr(x.prop) && 'value' in x),
        ),
    ) &&
    Array.isArray(body.requirements) &&
    body.requirements.every(
      (r) =>
        isRec(r) &&
        isStr(r.id) &&
        Array.isArray(r.aliases) &&
        r.aliases.every(isStr) &&
        (r.check === null || isStr(r.check)) &&
        isStr(r.state) && SUBMISSION_STATES.has(r.state) &&
        isStr(r.source_state) &&
        isRec(r.origin) &&
        isRec(r.conditions) &&
        Array.isArray(r.per_canvas) &&
        r.per_canvas.every(
          (pc) => isRec(pc) && isStr(pc.canvas) && isStr(pc.state) && SUBMISSION_STATES.has(pc.state) && isSubmissionTarget(pc.target),
        ),
    ) &&
    Array.isArray(body.skipped) &&
    body.skipped.every((x) => isRec(x) && isStr(x.key) && isStr(x.reason))
  )
}

/**
 * 投稿核对的一次计算（ADR 0216 §八.2）：**只算不写**，回每块画布每张图的最终全量覆盖与逐条要求的状态，
 * 由前端逐块画布 commit。失败体（`ok: false`）是正常返回；传输 / 形状不对才抛（调用方当「不知道」处理并重放）。
 */
export async function submissionCheckPlan(body: SubmissionCheckRequest): Promise<SubmissionCheckResponse> {
  const claim = projectClaim()
  const res = await fetch(apiUrl('/api/pro/submission-check/plan'), withProject({
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body),
  }))
  const out = await res.json().catch(() => ({}) as Record<string, unknown>)
  if (!res.ok) {
    noteProjectGone(res.status, out, claim)
    throw new EngineError(
      (out.error as string) || t('render.failed', { ns: 'errors', status: res.status }),
      (out.traceback as string) || '',
      (out.code as string) || '',
      (out.module as string) || '',
    )
  }
  if (!isSubmissionCheckResponse(out)) {
    throw new EngineError(t('render.failed', { ns: 'errors', status: res.status }), '', 'bad_shape', '')
  }
  return out as unknown as SubmissionCheckResponse
}

/** 投稿核对「保存到文件夹」（ADR 0216 §八.5）：同一个导出服务，目标目录换成投稿文件夹。没授权 / 文件夹不对回 `{ok: false, code}` */
export type SubmissionExportStart = (ExportJob & { folder: string }) | { ok: false; code: string }

export async function submissionCheckExportStart(
  folder: string,
  req: ExportRequest,
  /** 成品转成 CMYK 再落盘（ADR 0256）；不传 = 请求与从前相同 */
  cmyk = false,
): Promise<SubmissionExportStart> {
  const pj = currentProjectId()
  await requireExportArtifactAck(req, pj)
  return jsonFetch<SubmissionExportStart>(
    '/api/pro/submission-check/export/start',
    {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ folder, request: req, ...(cmyk ? { cmyk: true } : {}) }),
    },
    pj,
  )
}

/** 起步页问一次这本刊的色彩模式归类（与结果页那一行同一处算出来） */
export async function submissionCheckColorMode(journalId: string): Promise<SubmissionCheckRequirement['color_mode']> {
  const res = await jsonFetch<{ color_mode: SubmissionCheckRequirement['color_mode'] }>(
    '/api/pro/submission-check/color-mode',
    { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ journal_id: journalId }) },
    currentProjectId(),
  )
  return res.color_mode ?? null
}

/** 保存前问一次投稿文件夹：这几个文件名里哪些已经在了（撞名一次问全，不写到一半才停） */
export type SubmissionFolderCheck = { ok: true; folder: string; existing: string[] } | { ok: false; code: string }

export async function submissionCheckFolder(folder: string, names: readonly string[]): Promise<SubmissionFolderCheck> {
  const res = await fetch(apiUrl('/api/pro/submission-check/folder'), withProject({
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ folder, names }),
  }))
  const out = (await res.json().catch(() => ({}))) as Record<string, unknown>
  if (out.ok === true && Array.isArray(out.existing)) return out as unknown as SubmissionFolderCheck
  return { ok: false, code: typeof out.code === 'string' ? out.code : 'failed' }
}

/** 核对报告的内容：每一格文字由界面按语言写好，后端只排版（`engine/submissionreport.normalize`） */
export interface SubmissionReportDoc {
  kicker: string
  title: string
  meta: string
  files: { head: [string, string, string]; rows: [string, string, string][] }
  items: { name: string; want: string; result: string; quote: string; source: string; snapshot: string | null }[]
  footer: string
  folio: string
}

export type SubmissionReportResult = { ok: true; name: string; folder: string; pages: number } | { ok: false; code: string }

export async function submissionCheckReport(body: {
  folder: string
  filename: string
  overwrite: 'ask' | 'replace'
  report: SubmissionReportDoc
}): Promise<SubmissionReportResult> {
  const res = await fetch(apiUrl('/api/pro/submission-check/report'), withProject({
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body),
  }))
  const out = (await res.json().catch(() => ({}))) as Record<string, unknown>
  if (out.ok === true && typeof out.name === 'string') return out as unknown as SubmissionReportResult
  return { ok: false, code: typeof out.code === 'string' ? out.code : 'report_failed' }
}

// --- 修改方案（ADR 0206 §一）：后端只算不写；这里只有类型与薄封装，界面在后续 PR ---

export type ChangePlanSource = 'review' | 'quick_layout' | 'journal_fix' | 'assistant'

/** 没处理的意见的一句话原因（闭集短码；文案归界面） */
export type ChangePlanUnhandledReason =
  | 'needs_script'
  /** 要在画布上新加标注（外框 / 子图编号 / 括号 / 箭头 / 星号）：助手来源的卡给「改在画布上加」（ADR 0208 第 ③ 期 3c） */
  | 'needs_canvas_annotation'
  | 'unclear'
  | 'out_of_scope'
  | 'no_change_needed'
  | 'unknown_element'
  | 'not_editable'
  | 'bad_value'
  | 'over_limit'
  | 'conflict'
  | 'not_applied'
  | 'no_effect'
  | 'not_addressed'
  | 'merged_log'
  | 'hides_data'
  | 'size_locked' | 'dense_curve'
  /** 这处改动渲染时引出了新的 warning，从候选里拿掉了（其余照常出卡） */
  | 'render_warning'
  /** 只在前端出现（后端不发）：用户对「对数轴下限一起改吗」答了「不改」，这一组整组没动 */
  | 'log_limit_declined'

export interface ChangePlanBox {
  gid: string
  /** 图分数坐标 [x, y, 宽, 高]，y 向下 */
  box: [number, number, number, number]
}

/** 一条 override 条目（规范化之后的形状） */
export interface ChangePlanPatch {
  gid: string
  prop: string
  value: unknown
  identity?: string
}

export interface ChangePlanChange {
  target_gid: string
  prop: string
  /** manifest 的展示值（格式可能与 override 的值不同，只用来显示） */
  before: unknown
  after: unknown
  /** 后端自动补的改动（不是模型提的）：`room` = 改完有元素探出图幅，把子图往里挪腾出边距；跟着造成出界的那一组走 */
  auto?: 'room'
  /**
   * 改图联动（ADR 0219 §五）：这一行是跟着 `from` 那个系列的 `prop` 一起改的。`via`：`legend` 图例示意、`errorbar` 误差线、
   * `same_name` 另一子图的同名系列（只按名字对上，`certain: false`）。联动行有自己的勾选 `key`（`g1.l1`），组与它都勾上才写；
   * `default_off` 的默认不勾（不在 `candidate_patches` 里）。
   */
  link?: { from: string; prop: string; via: 'legend' | 'errorbar' | 'same_name'; certain: boolean }
  key?: string
  default_off?: boolean
  /** 应用时写进文档的那条 override（进入候选列表、规范化之后） */
  patch: ChangePlanPatch
}

/** 脚本修改组的内容（ADR 0206 PR 6）：unified diff 与前后摘要；应用 / 撤销只认后端存的候选字节 */
export interface ChangePlanScriptInfo {
  rel: string
  base_sha256: string
  new_sha256: string
  diff: string
  added: number
  removed: number
}

export interface ChangePlanGroup {
  key: string
  /** `script` = 脚本修改组（没有图内改动，`script` 里是 diff） */
  kind?: 'script'
  script?: ChangePlanScriptInfo
  label: string
  comment_id?: string
  note_id?: string
  /** 续改出的版本才有：这一组是按审阅意见改的（`review`）还是按用户在上一版上写的批注改的（`note`） */
  origin?: 'review' | 'note'
  atomic: boolean
  changes: ChangePlanChange[]
  boxes: { before?: ChangePlanBox[]; after: ChangePlanBox[] }
  /**
   * 这一组要先问用户：把一根轴改成对数，但它的下限 ≤ 0，方案里已经带上了一条把下限改成正数的改动（`to`）。
   * 卡片问「一起改吗」，回答前不给「查看 / 应用」；`from` 是改前的下限。
   */
  confirm?: ChangePlanConfirm
}

/**
 * 脚本方案候选的数据指纹变了（用户要的改动本身会改数据，如换算单位）：脚本组上挂这个，卡片先问「确定要这样改吗」，
 * 应用时 `applyChangePlanScript` 要带显式确认，后端没带就拒（ADR 0206 修订 2026-11-27）。
 * `items` 是受影响的数据元素（至多 8 个，`reason`：数据不同 / 元素没了 / 名字对调），`total` 是真实个数；不含任何提示句。
 */
export interface ScriptDataChangedConfirm {
  kind: 'script_data_changed'
  items: { stem: string; gid: string; reason: 'data_changed' | 'subject_removed' | 'label_swapped' }[]
  total: number
}

export type ChangePlanConfirm = { kind: 'log_lower_limit'; axis: 'x' | 'y'; gid: string; from: number; to: number } | ScriptDataChangedConfirm

/** 建议待办（ADR 0214）：卡上的一行；顺序 = 模型给的优先级 */
export interface ChangePlanTodo {
  key: string
  /** 一句话「做什么」（≤ 60 字） */
  label: string
  /** 一个短分句「为什么」（≤ 40 字） */
  why?: string
  /** `figure` = 图内修改（`group_key` 指 `groups` 里的那一组）；`script` = 要改脚本（`comment_id` 指 `unhandled` 里 `needs_script` 的那条）；`layout` = 版面层面的建议（ADR 0235），只是一行提示：不可勾选、不会被执行 */
  kind: 'figure' | 'script' | 'layout'
  group_key?: string
  comment_id?: string
  /** 「再加一条」新加的（直到下一次改完）：行尾标「新加」 */
  added?: boolean
}

/** 批量改动（「所有字号改 7」）的覆盖率（后端 `bulk_coverage`，ADR 0206 修订 2026-12-15）：规则选中 `matched` 个元素，改后真实渲染里有 `reached` 个达到目标值；`reached < matched` = 有没改到的 */
export interface ChangePlanCoverage {
  comment_id: string
  prop: string
  value: unknown
  matched: number
  reached: number
  /** 没全达到时：没达到的那些在规则自己的选择范围里的分布（role 名 / 子图 gid（图级 = ''）→ 个数）；脚本核对的覆盖率不带 */
  gaps?: { roles: Record<string, number>; axes: Record<string, number> }
}

export interface ChangePlanAnswerField {
  label: string
  options: string[]
  initial: string
}

/** 回答里的第几个方案（`plan_id` = 那份回答的方案 id） */
export type ChangePlanOptionRef =
  | { plan_id: string; index: number }
  /** 可调数值点「确定」：按顺序带调好的数，改哪些元素取后端存档 */
  | { plan_id: string; values: number[] }

/** 方案 / 配色 / 色带的一项在这张图上的样子（方案缩略图，Desk c-9ae105af32）：后端画好的缩略图地址与这一项的改动，要么每项都有、要么都没有。
 *  `box` = 改到的元素在改完那张图里的框（分数坐标、原点左上，缩略图上圈出来；整套换颜色不圈），`aspect` = 图的宽高比 */
export interface AnswerPreview {
  preview?: string
  changes?: { gid: string; prop: string; value: unknown }[]
  box?: [number, number, number, number]
  aspect?: number
}

/** 提问回答的结构块（ADR 0245）：一句结论 + 至多一块主体 + 下一步 + 出处；可点的东西都只带「替用户说的那句话」 */
export interface ChangePlanAnswer {
  lead: string
  main?:
    /** `live`：程序认领的行（后端 `answerchecks.bind`），图改过之后原样带回去重新量、重新判；界面不解读它 */
    | { kind: 'checks'; items: { label: string; value: string; status?: 'ok' | 'warn' | 'fail'; hint?: string; gid?: string; live?: unknown }[] }
    /** `look`（第三期）：方案左侧的小示意（`answerSketches.tsx` 的 `AnswerLook`）；要么每个方案都有、要么都没有 */
    | { kind: 'options'; items: ({ title: string; detail: string; say: string; recommended?: boolean; gid?: string; look?: ChangePlanAnswerLook } & AnswerPreview)[] }
    | { kind: 'palettes'; series: number; items: ({ id: string; name: string; colors: string[]; why: string; recommended?: boolean } & AnswerPreview)[] }
    /** 第二期色带（ADR 0245，单独开关）：只给色图名，色标前端从 cmap 白名单离线表取 */
    | { kind: 'colormaps'; items: ({ id: string; family: 'sequential' | 'diverging'; why: string; recommended?: boolean } & AnswerPreview)[] }
    | { kind: 'ask'; fields: ChangePlanAnswerField[]; say: string }
    /** 第二期可调数值：建议值可在步进框里再调，旁边是真实大小的样字 / 线 */
    | { kind: 'tune'; items: ChangePlanAnswerTune[]; say: string }
    | { kind: 'text'; text: string }
    /** 第三期（ADR 0245 第七节）：下面三种的数据都是后端 `answerfacts` 算的，模型只挑了种类 */
    | ({ kind: 'vision' } & ChangePlanAnswerVision)
    | ({ kind: 'fit'; target: 'single' | 'double' } & ChangePlanAnswerFit)
    | ({ kind: 'journals' } & ChangePlanAnswerJournals)
    | ({ kind: 'relations' } & ChangePlanAnswerRelations)
    | { kind: 'steps'; items: { text: string; done?: boolean }[] }
  next?: { label: string; say: string }[]
  note?: string
  /** 第二期示意图：概念题解释下面的预画示意（`answerSketches.tsx`） */
  sketch?: 'sd-sem' | 'linear-log' | 'err-styles' | 'sig-styles'
}

export type ChangePlanAnswerLook =
  | 'sig-bracket'
  | 'sig-stars'
  | 'sig-p'
  | 'legend-inside'
  | 'legend-inside-tl'
  | 'legend-inside-tr'
  | 'legend-inside-bl'
  | 'legend-inside-br'
  | 'legend-outside'
  | 'legend-top'
  | 'err-bar'
  | 'err-band'
  | 'err-points'

/** 色觉对照：各系列在四种色觉下的色值；`pairs` = 几乎分不开的两两组合（下标指 `series`） */
export interface ChangePlanAnswerVision {
  series: { name: string; color: string }[]
  rows: { mode: 'normal' | 'deutan' | 'protan' | 'gray'; colors: string[]; pairs: [number, number][] }[]
}

/** 印刷尺寸：图宽与规范栏宽；`font_pt` = 图里最小的字（各栏里是缩放后的） */
export interface ChangePlanAnswerFit {
  width_mm: number
  columns: { id: 'single' | 'double'; mm: number; scale: number; font_pt?: number }[]
  font_pt?: number
  limit_pt?: number
  journal?: string
}

/** 期刊对照：值取期刊规范库；`null` = 没规定 */
export interface ChangePlanAnswerJournals {
  journals: { id: string; label: string }[]
  rows: { id: 'single_mm' | 'double_mm' | 'min_font_pt' | 'fonts' | 'min_dpi'; values: (number | string | null)[]; differs: boolean }[]
  rev: number
}

/** 对应关系核对的一端：按元素当前样式画的小示意 */
export interface ChangePlanRelationSample {
  shape: 'line' | 'mark' | 'bar' | 'err' | 'axis'
  color?: string | null
  ls?: '--' | ':' | '-.'
  marker?: string
  /** 名字画不出的标记：引擎量好的几何（`marker_current`） */
  path?: MarkerShape
}
export interface ChangePlanRelationRow {
  type: 'legend' | 'errorbar' | 'condition' | 'axis'
  /** 所属数据的名字；`with` = 被误用了颜色的那一条 */
  name: string
  with?: string
  props: ('color' | 'linestyle' | 'marker' | 'style')[]
  /** 同名系列：[对不上的那个子图, 对照的那个子图] */
  panels?: [number, number]
  side?: 'left' | 'right' | 'top' | 'bottom'
  gid: string
  a: ChangePlanRelationSample
  b: ChangePlanRelationSample
}
export interface ChangePlanAnswerRelations {
  rows: ChangePlanRelationRow[]
  /** 全部比过且一致的 */
  ok: { type: 'legend' | 'errorbar' | 'colorbar'; count: number }[]
  more?: number
}

/** 检查清单重新量过的结果，逐行对应：`{}` = 与原来一样；`ok` 缺席 = 没有判据，只有新数值；null = 这一行没认领或已量不出来 */
export interface ChangePlanAnswerCheckRows {
  rows: ({ value?: string; ok?: boolean } | null)[]
}

export interface ChangePlanAnswerTune {
  label: string
  to: number
  from?: number
  unit: 'pt' | 'mm' | ''
  sample?: 'text' | 'line'
  /** 这个数值管到的元素（后端核过）；有它才能在画布上预览、直接套用 */
  targets?: { gid: string; prop: string }[]
  min?: number
  max?: number
}

export interface ChangePlan {
  id: string
  version: number
  /** 插件里的 Agent 经绑定会话出的建议（ADR 0217 §五）：它的子图与排版；没有 = 窗口里自己出的方案 */
  agent?: { session?: string; panel?: string; layout?: string; stem?: string; at?: number; host?: AgentHost }
  /** 助手来源给建议时的一到三句话回答（≤ 600 字）；没有 = 普通方案 */
  reply?: string
  /** 提问回答的结构块（ADR 0245，后端 `answerblocks.clean` 规整过）；有它时 `reply` 是由它生成的等价 Markdown */
  answer?: ChangePlanAnswer
  /** 助手把建议列成的待办；没有 = 普通方案（与以前一样只看 `groups` / `unhandled`） */
  todos?: ChangePlanTodo[]
  /** 批注重改的版本才有：它是从哪一版续改来的（每一版是自己的方案，各有 `id` 与两张图） */
  parent?: string
  source: ChangePlanSource
  base: { target: string; fingerprint: string; script_sha256?: string }
  /** `script` = 脚本修改方案（一张卡只含一类）；缺省 = 图内修改 */
  kind?: 'script'
  /** 接力停下时只做完了一部分（ADR 0243 §四 14）：半成品当候选出的方案；`reason` = 最后一轮停下的原因（如 `agent_budget`）。没有 = 完整方案 */
  incomplete?: { reason: string }
  /** 脚本方案已应用时：那份备份的 id 与应用之后的脚本摘要（后端记，重启后仍认）；没应用 / 已撤销 = null */
  applied?: { backup: string; after_sha256: string } | null
  /** 请求时的 B0 全量 override（规范化后） */
  base_patches: ChangePlanPatch[]
  /** B0 ⊕ 全部组的 `patch`（规范化后）：「全部应用」直接写它；逐组取消勾选时前端用 `base_patches` ⊕ 勾选组的 `patch` 重算（与后端 `changeplan.apply_groups` 同源） */
  candidate_patches: ChangePlanPatch[]
  groups: ChangePlanGroup[]
  /** `note = 'partial_series'`：服务端判定图内覆盖改不全这个系列（点层 / 代理图例不跟着变），整条意见已改走脚本（`reason` 仍是 `needs_script`） */
  unhandled: { comment_id?: string; reason: ChangePlanUnhandledReason; note?: 'partial_series' }[]
  /** 方案里有批量改动时才有（全达到的也带）；没有 = 没有批量规则 */
  coverage?: ChangePlanCoverage[]
  /** 审阅来源的方案里后端存的意见原文（`{id, text}` 之外还有锚点）：「改脚本做剩下的」按它取，前端只传 id */
  comments?: { id: string; text: string }[]
  /**
   * 两张图的地址（`GET /api/change-plans/<id>/<before|after>.png`，带项目头 / `pj`）。脚本方案另有 `manifest`：「修改后」那张图自己的元素表
   * （`GET /api/change-plans/<id>/manifest`，与 `after.png` 同一次渲染；批注点选用，ADR 0206 修订 2026-11-28）；旧方案没有这一项
   */
  preview: { before: string; after: string; manifest?: string }
}

/** `POST /api/change-plans` 的回包：任务已受理，轮询 `getChangePlan` */
export interface ChangePlanTask {
  plan_id: string
  /** 新任务恒为 running；同一 `client_request_id` 重发时回它此刻的状态 */
  state: 'running' | 'ready' | 'failed'
  phase?: string
}

/** `GET /api/change-plans/<id>`：终态也是 200 + 稳定 code（`failed`、或 `ready` 但没有一条能落成修改的 `change_plan_empty`） */
export type ChangePlanView =
  | { plan_id: string; state: 'running'; phase: string }
  | { plan_id: string; state: 'failed'; code: string; error: string; detail?: string; params?: Record<string, unknown> }
  | { plan_id: string; state: 'ready'; plan: ChangePlan; code?: 'change_plan_empty'; error?: string }

export interface CreateChangePlanBody {
  /** 单图面板 id */
  id: string
  /** 这张图此刻的全量 override 列表（B0） */
  patches: unknown[]
  /** `review` 带意见；`assistant` 带用户在改图助手里的原话（`instruction`）与可选的选中元素（`target`） */
  source: 'review' | 'assistant'
  /** 审阅意见（只取未处理的）；与 `share_id` 二选一 */
  comments?: ReviewComment[]
  /** 本机分享记录 id：后端取最新版本的未处理意见；与 `comments` 二选一 */
  share_id?: string
  /** `source: 'assistant'`：用户的指令原文 */
  instruction?: string
  /** `source: 'assistant'`：用户选中的元素 gid（没有 = 整张图） */
  target?: string
  /** `script`：脚本修改（必须带 `connection`；ADR 0206 PR 6）。审阅来源只接用户点「改脚本做剩下的」那条路：带 `from_plan` + `comment_ids`，不带意见文字 */
  mode?: 'script'
  /** `source: 'review'` + `mode: 'script'`：来源（审阅 / 助手建议待办）方案 id；意见原文后端取自这份存档 */
  from_plan?: string
  /** 同上：要转给脚本方案的意见 id（须在来源方案的 `unhandled` 里、原因 `needs_script`） */
  comment_ids?: string[]
  /** `source: 'assistant'`：回答下方「把这些建议写成待办」——不带 `instruction`，必须带 `previous_turn`（ADR 0214） */
  intent?: 'todos'
  /** `source: 'assistant'` + `from_plan`：待办卡上「再加一条」的那句话（≤ 300 字）；新一版并进同一张卡 */
  add_todo?: string
  /** `source: 'assistant'` 的图内方案：本图对话的上一轮（ADR 0214 §二；只用来理解指代，后端再截断）。脚本方案不带 */
  previous_turn?: { user: string; assistant: string }
  /** `source: 'assistant'`：这份排版当前的出版标准（选了期刊 = 期刊名）、关键规则与「问题」里的发现；审阅来源不带 */
  standard?: ChangePlanStandard
  /** 「图文件与脚本当前的输出不一致」的选择卡上选了「按脚本当前输出修改」：后端失败时回的 `file` / `script` 两个摘要原样带回；只图内方案 */
  accept_source_differs?: { file: string; script: string }
  /** `source: 'assistant'` + `mode: 'script'`：输入框附的参考图的暂存 id（与 `/api/ai/run` 同一套；首轮移进这份方案的私有目录，之后各轮从那里取） */
  attachments?: string[]
  /** 同上：沿用同一项目里上一份方案私有目录里的那几张（「重新生成」/ 失败卡转脚本方案；暂存的原件首轮已经移走）。与 `attachments` 不同时给 */
  attachments_from?: string
  client_request_id?: string
  /** 助手来源（ADR 0245）：要提问回答的结构块；只有开关开着时桌面端才带，插件 / 其它调用方不带 */
  answer_blocks?: boolean
  /** 点了带缩略图的方案（ADR 0245 方案缩略图）：改动取自这份回答的存档，不再问模型 */
  from_option?: ChangePlanOptionRef
}

/** 助手来源方案请求里的出版标准（后端上限：名 ≤ 80、规则 ≤ 30 键、问题 ≤ 20 条 × ≤ 200 字） */
export interface ChangePlanStandard {
  name: string
  /** true = 用户选过期刊（`journal_id` 在）；false = 只是默认 / 通用规范 */
  chosen: boolean
  journal_id?: string | null
  rules: Record<string, number | string | string[]>
  issues: { severity: 'error' | 'warn' | 'info'; text: string }[]
}

async function changePlanFetch(path: string, init?: RequestInit): Promise<Record<string, unknown>> {
  const claim = projectClaim(undefined, init?.signal)
  const res = await fetch(apiUrl(path), withProject(init ?? {}))
  const out = await res.json().catch(() => ({}) as Record<string, unknown>)
  if (!res.ok) {
    noteProjectGone(res.status, out, claim)
    throw new EngineError(
      (out.error as string) || t('render.failed', { ns: 'errors', status: res.status }),
      (out.traceback as string) || '',
      (out.code as string) || '',
      (out.module as string) || '',
      undefined,
      undefined,
      { params: out.params as Record<string, unknown> | undefined },
    )
  }
  return out
}

/** 回答卡跟着图走（ADR 0245）：按画布上此刻那一版的元素表在本机重算色觉 / 印刷尺寸 / 对应关系，不问模型；算不出来 = null */
export async function refreshAnswerFacts(body: {
  kind: 'vision' | 'fit' | 'relations' | 'checks'
  elements: readonly unknown[]
  relations?: FigureRelations
  standard?: ChangePlanStandard
  rows?: readonly { live?: unknown; value: string; status?: string }[]
}): Promise<ChangePlanAnswerVision | ChangePlanAnswerFit | ChangePlanAnswerRelations | ChangePlanAnswerCheckRows | null> {
  const out = await changePlanFetch('/api/change-plans/answer-facts', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body),
  })
  return out.data && typeof out.data === 'object' ? (out.data as ChangePlanAnswerVision | ChangePlanAnswerFit | ChangePlanAnswerRelations | ChangePlanAnswerCheckRows) : null
}

/** 生成一份修改方案：立刻回任务（202）；同一 `client_request_id` 回同一个任务。失败（native / 没连 AI / 同图忙…）抛带稳定 code 的 `EngineError`。 */
export async function createChangePlan(body: CreateChangePlanBody): Promise<ChangePlanTask> {
  const out = await changePlanFetch('/api/change-plans', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body),
  })
  if (!isStr(out.plan_id) || (out.state !== 'running' && out.state !== 'ready' && out.state !== 'failed')) {
    throw new EngineError(t('render.failed', { ns: 'errors', status: 200 }), '', 'bad_shape', '')
  }
  return out as unknown as ChangePlanTask
}

/**
 * 新手引导结束 / 离开时关掉并删掉引导的示例副本（ADR 0229 §3a，`POST /api/onboarding-stage/close`）：只关 `copies` 点名的那几份
 * （舞台报上来的副本短 id；几个引导窗口 / 标签页各用各的副本，不关别人的）。没有要关的就不发。副本与用户的项目无关，
 * 不带项目头；不等结果、失败静默（后端启动时还会再清扫一次）。
 */
const ONBOARDING_STAGE_CLOSE = '/api/onboarding-stage/close'
export function closeOnboardingStage(copies: readonly string[]): void {
  if (!copies.length) return
  try {
    void fetch(ONBOARDING_STAGE_CLOSE, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ copies }) }).catch(() => undefined)
  } catch {
    /* 没有 fetch 的环境：交给后端启动清扫 */
  }
}

/** 页面卸载（`pagehide`）时尽力关一次副本：卸载中的页面只能用 `sendBeacon`，发不出去就算了 */
export function closeOnboardingStageOnUnload(copies: readonly string[]): void {
  if (!copies.length) return
  try {
    navigator.sendBeacon?.(ONBOARDING_STAGE_CLOSE, new Blob([JSON.stringify({ copies })], { type: 'application/json' }))
  } catch {
    /* 同上 */
  }
}

/**
 * 矢量编辑方案卡和透明导出预览（走导出管线，不登记不提交）：一份画布描述 → 一张 PNG。
 * 失败抛带稳定 code 的 `EngineError`（`change_plan_render_failed` 等）；调用方一律兜底，不卡住。
 */
export async function fetchLayoutPreviewPng(
  canvas: { page_w_mm: number; page_h_mm: number; objects: unknown[] },
  signal?: AbortSignal,
  options?: { background: 'transparent'; pj: string | null },
  /** PNG 长边像素（后端夹在 400–2400；不给 = 1600） */
  longEdge?: number,
): Promise<Blob> {
  const pj = options ? options.pj : currentProjectId()
  const claim = projectClaim(pj, signal)
  const res = await fetch(
    apiUrlFor('/api/change-plans/layout-preview', pj),
    withProjectFor({
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ canvas, background: options?.background, long_edge: longEdge }), signal,
    }, pj),
  )
  if (!res.ok) {
    const out = (await res.json().catch(() => ({}))) as Record<string, unknown>
    noteProjectGone(res.status, out, claim)
    throw new EngineError((out.error as string) || t('render.failed', { ns: 'errors', status: res.status }), '', (out.code as string) || '', '')
  }
  return res.blob()
}

/** 改图助手改画布矢量对象（ADR 0212 第 6 期）：一条补丁没能照做的原因（`code` 是后端 `vectoredit.ERROR_CODES` 的闭集；模型自己写的只有 `reason`） */
export interface VectorEditUnhandled {
  reason: string
  code?: string
  /** `too_many_steps`：没收下的步数与上限；`selection_too_large`：选中但没处理的对象数 */
  count?: number
  max?: number
  /** `detail_missing`：没画出来的部件名 */
  names?: string[]
  /** `add` 的错误：需要确认 / 不收的那个条目名（卡上「按我说的加」点名它）与被丢掉的整条补丁（点了之后补进补丁再算） */
  field?: string
  op?: unknown
  /** 已经照做，只是提醒用户核对的一句（一句话改整张图）：不算「没改」 */
  done?: boolean
}

/** `/api/vector-edit/plan` 回的方案（`engine/vectorplan.plan` + 指令模式多出的 `ops` / `unhandled`）；全部是后端算好的，前端只翻译与落位 */
export interface VectorEditResult {
  ok: boolean
  errors: { code: string; index?: number; field?: string }[]
  /** 改后被动到的对象（含新生成的）；补丁不合格（`ok: false` 且有 `errors`）时没有 */
  objects?: CanvasObject[]
  deleted?: string[]
  order?: string[]
  reordered?: boolean
  echo?: string[]
  changes?: { id: string; field?: string; before?: unknown; after?: unknown; deleted?: boolean; added?: boolean; replaced?: boolean; op?: number; depends_on?: string[] }[]
  checks?: { check: string; status: string; item?: string }[]
  layout_groups?: LayoutGroup[] | null
  ops?: unknown[]
  unhandled?: VectorEditUnhandled[]
  /** 没量到的子图：短号（P1、P2…）→ 原因码（后端 `vectormeasure`）；没有 = 都量到了 / 老后端 */
  unmeasured?: Record<string, string>
  /** 这次生成里真的把画布截图发给了用户连的 AI（后端只在真发了才给 true；没有 = 没发 / 老后端）：卡上据此提示一次 */
  screenshots_sent?: boolean
  /** 这次会话挂着参考图、且参考图也真的发给了用户连的 AI（只在真发了才给 true；复刻，ADR 0223 §4.3）：卡上换成带「参考图」的那句灰字 */
  reference_sent?: boolean
  /** 参考图没能给到模型（后端只在附了图而没发成时给）：unsupported = 订阅登录 / 不收图的型号，rejected = 带图请求被拒后无图重发，too_large / unreadable = 图没接收下来；方案照常出，卡上说一句 */
  reference_unseen?: 'unsupported' | 'rejected' | 'too_large' | 'unreadable'
  /** 从零画的整张图：图中的关系（模型列、后端量），卡上「查看关系」逐条核对；没有清单 = 不给 */
  links?: DrawingLink[]
}

/** 图中的一条关系：`from` / `to` 空串 = 图外；`issue` 是后端量出的疑点；`boxes` 是箭头占的地方（页面毫米 `[x, y, w, h]`） */
export interface DrawingLink {
  n: number
  from: string
  to: string
  what: string
  /** 清单中明示的关系符号，省略时为单向箭头（兼容旧方案） */
  symbol?: '↔' | '⇌' | '⊣' | '—'
  issue: 'missing' | 'headless' | 'reversed' | 'far' | 'terminal' | null
  boxes: [number, number, number, number][]
}

export interface VectorEditBody {
  canvas: { id: string; page: unknown; objects: unknown[]; layoutGroups?: unknown[] }
  instruction: string
  selection: string[]
  connection?: string
  model?: string
  effort?: string
  /** 界面语言：模型写的没能照做的原因跟着它走 */
  locale?: string
  /** 参考图复刻（ADR 0223 §四）：图的 base64。只放进这一次请求的内存里，不走暂存端点（那条会落盘）；不附 = 普通指令 */
  reference?: { data_base64: string }
  client_request_id: string
}

/** 出矢量编辑方案（指令模式，**不写盘**）：立刻回任务；失败（没连 AI / 同时只能一份 / 请求形状不对）抛带稳定 code 的 `EngineError`。 */
export async function createVectorEditPlan(body: VectorEditBody & Record<string, unknown>, signal?: AbortSignal): Promise<{ plan_id: string; state: string; phase?: string }> {
  const out = await changePlanFetch('/api/vector-edit/plan', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body),
    signal,
  })
  if (!isStr(out.plan_id) || (out.state !== 'running' && out.state !== 'ready' && out.state !== 'failed')) {
    throw new EngineError(t('render.failed', { ns: 'errors', status: 200 }), '', 'bad_shape', '')
  }
  return out as unknown as { plan_id: string; state: string; phase?: string }
}

/** 补丁模式（同一份内存快照 + 一份 ops，**同步**回方案）：方案卡里取消勾选某几步后，用剩下的 ops 重算（ADR 0212 第 6c 期） */
/**
 * `context` = 出发时那份：用户原话（`instruction_text`）与用户在卡上点过「按我说的加」的条目名（`confirmed`）。统计标注（星号 / n.s. / p 值）的来源核对要它们，
 * 重算不带的话原本按原话收下的标注会变成 `needs_confirmation` 被自动取消。
 */
export async function planVectorEditOps(
  canvas: VectorEditBody['canvas'],
  ops: unknown[],
  context?: { instruction_text?: string; confirmed?: string[]; locale?: string },
  signal?: AbortSignal,
): Promise<VectorEditResult> {
  const out = await changePlanFetch('/api/vector-edit/plan', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ canvas, ops, ...(context?.instruction_text ? { instruction_text: context.instruction_text } : {}), ...(context?.confirmed?.length ? { confirmed: context.confirmed } : {}), ...(context?.locale ? { locale: context.locale } : {}) }),
    signal,
  })
  if (typeof out.ok !== 'boolean' || !Array.isArray(out.errors)) {
    throw new EngineError(t('render.failed', { ns: 'errors', status: 200 }), '', 'bad_shape', '')
  }
  return out as unknown as VectorEditResult
}

export type VectorEditView =
  | { plan_id: string; state: 'running'; phase?: string }
  | { plan_id: string; state: 'failed'; code: string; error?: string; detail?: string }
  | { plan_id: string; state: 'ready'; plan: VectorEditResult }

export async function getVectorEditPlan(planId: string, signal?: AbortSignal): Promise<VectorEditView> {
  const out = await changePlanFetch(`/api/vector-edit/plan/${encodeURIComponent(planId)}`, { signal })
  if (
    !isStr(out.plan_id) ||
    (out.state === 'ready' ? !isRec(out.plan) : out.state !== 'running' && !(out.state === 'failed' && isStr(out.code)))
  ) {
    throw new EngineError(t('render.failed', { ns: 'errors', status: 200 }), '', 'bad_shape', '')
  }
  return out as unknown as VectorEditView
}

/** `/api/layout-arrange/plan` 的待办（ADR 0235）：`figure` 带 `panel_id` 与可直接发给那张图的 `instruction`；`layout` 是版面层面的，只列出来 */
export interface LayoutArrangeTodo {
  label: string
  why?: string
  kind: 'layout' | 'figure'
  ref?: string
  panel_id?: string
  instruction?: string
}

export interface LayoutArrangeIntent {
  order: string[]
  compare: string[][]
  emphasis: string | null
  /** 用户说了主图大小 / 方位才有（ADR 0235 2026-12-09 修订） */
  span?: [number, number]
  placement?: LayoutPlacement
  rationale: string
}

/** 画布级方案（后端 `layoutarrange`）：回答 / 排版建议文字、待办、选择题、逐图修改；全部是后端核对过的 */
export interface LayoutArrangeResult {
  intent: 'question' | 'arrange' | 'edit'
  reply: string
  choices?: { question: string; options: string[] }[]
  todos: LayoutArrangeTodo[]
  layout_intent?: LayoutArrangeIntent | null
  edits: { ref: string; panel_id: string; instruction: string }[]
  /** 超出上限没出卡的图数；0 = 没超 */
  over_limit: number
  unhandled: { reason: string }[]
  /** 排版意图不合规被整份丢弃时的原因码（闭集，不回显模型原文） */
  intent_dropped?: string
  refs: Record<string, string>
}

export interface LayoutArrangeBody {
  canvas: { id: string; page: unknown; objects: unknown[] }
  instruction: string
  scope: string[]
  standard?: unknown
  grid?: { rows: number; cols: number; cells: Record<string, [number, number]> }
  connection?: string
  model?: string
  effort?: string
  locale?: string
  client_request_id: string
}

export async function createLayoutArrangePlan(body: LayoutArrangeBody & Record<string, unknown>, signal?: AbortSignal): Promise<{ plan_id: string; state: string; phase?: string }> {
  const out = await changePlanFetch('/api/layout-arrange/plan', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body),
    signal,
  })
  if (!isStr(out.plan_id) || (out.state !== 'running' && out.state !== 'ready' && out.state !== 'failed')) {
    throw new EngineError(t('render.failed', { ns: 'errors', status: 200 }), '', 'bad_shape', '')
  }
  return out as unknown as { plan_id: string; state: string; phase?: string }
}

export type LayoutArrangeView =
  | { plan_id: string; state: 'running'; phase?: string }
  | { plan_id: string; state: 'failed'; code: string; error?: string; detail?: string }
  | { plan_id: string; state: 'ready'; plan: LayoutArrangeResult }

export async function getLayoutArrangePlan(planId: string, signal?: AbortSignal): Promise<LayoutArrangeView> {
  const out = await changePlanFetch(`/api/layout-arrange/plan/${encodeURIComponent(planId)}`, { signal })
  if (
    !isStr(out.plan_id) ||
    (out.state === 'ready' ? !isRec(out.plan) || !Array.isArray((out.plan as Record<string, unknown>).edits) : out.state !== 'running' && !(out.state === 'failed' && isStr(out.code)))
  ) {
    throw new EngineError(t('render.failed', { ns: 'errors', status: 200 }), '', 'bad_shape', '')
  }
  return out as unknown as LayoutArrangeView
}

/** 批注重改的一条批注（高级版 `change-plan-rerun`）：锚点与审阅意见同形，元素锚带画面框 */
export interface ChangePlanNoteBody {
  id: string
  anchor: ReviewAnchor
  text: string
}

/**
 * 按批注重改（ADR 0206 §五）：在 `planId` 那一版的「修改后」上写的批注 → 同一张卡的下一版（新的 `plan_id`，轮询同 `getChangePlan`）。
 * `continue: true` 的「继续完成」不要求高级版。没解锁回 `{ ok: false, code: 'not_licensed' }`（与一键排版同口径）；其余失败抛带稳定 code 的 `EngineError`。
 */
export async function reviseChangePlan(
  planId: string,
  /** 脚本方案的重改必须带 `connection`（改脚本 Agent 走哪条路由，与创建脚本方案同一条）；图内方案可不带 */
  body: { notes?: ChangePlanNoteBody[]; /** 未完成脚本方案上的「继续完成」：不带批注，后端按上一版存着的原话再跑（ADR 0243 §四 15） */ continue?: true; client_request_id?: string; connection?: string; model?: string; effort?: string; standard?: ChangePlanStandard },
): Promise<ChangePlanTask | { ok: false; code: 'not_licensed' }> {
  const out = await changePlanFetch(`/api/change-plans/${encodeURIComponent(planId)}/revise`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body),
  })
  if (out.ok === false && out.code === 'not_licensed') return { ok: false, code: 'not_licensed' }
  if (!isStr(out.plan_id) || (out.state !== 'running' && out.state !== 'ready' && out.state !== 'failed')) {
    throw new EngineError(t('render.failed', { ns: 'errors', status: 200 }), '', 'bad_shape', '')
  }
  return out as unknown as ChangePlanTask
}

/**
 * 脚本方案「修改后」那张图自己的元素表（`plan.preview.manifest` 给的地址；按发起时的项目 `pj` 取，与两张图同一做法）。
 * 没有 / 取不到抛错（调用方当 null：悬停点选不出，框选 / 整体批注照旧）。
 */
export async function fetchChangePlanManifest(path: string, pj: string | null, signal?: AbortSignal): Promise<Manifest> {
  const res = await fetch(apiUrlFor(path, pj), withProjectFor({ signal }, pj))
  const out = (await res.json().catch(() => ({}))) as { manifest?: unknown }
  const man = out.manifest as Manifest | undefined
  if (!res.ok || !man || !Array.isArray((man as { elements?: unknown }).elements)) {
    throw new EngineError(t('render.failed', { ns: 'errors', status: res.status }), '', 'change_plan_unknown', '')
  }
  return man
}

/**
 * 「改脚本来做」要不要也先出方案卡（ADR 0243 §七）：自动接力已由服务器打开、且这次选的是内置 AI 才是 true。
 * 读不到（老后端 / 断线 / 形状不对）一律当 false——回到今天直接改脚本的行为，不报错、不阻塞。
 */
export async function getChangePlanRelayOpen(connection: string | undefined): Promise<boolean> {
  if (!connection) return false
  try {
    const out = await changePlanFetch(`/api/change-plans/relay?connection=${encodeURIComponent(connection)}`)
    return out.open === true
  } catch {
    return false
  }
}

/** 轮询 / 读取一份方案。 */
export async function getChangePlan(planId: string): Promise<ChangePlanView> {
  const out = await changePlanFetch(`/api/change-plans/${encodeURIComponent(planId)}`)
  if (
    !isStr(out.plan_id) ||
    (out.state === 'ready' ? !isRec(out.plan) : out.state !== 'running' && !(out.state === 'failed' && isStr(out.code)))
  ) {
    throw new EngineError(t('render.failed', { ns: 'errors', status: 200 }), '', 'bad_shape', '')
  }
  return out as unknown as ChangePlanView
}

/** 出方案的宿主（后端闭集；其它 / 缺省都当 `other`） */
export type AgentHost = 'codex' | 'claude_code' | 'other' | 'builtin'

/** 桌面发现的 Agent 建议（`GET /api/change-plans?agent=1` 的一行，最小字段） */
export interface AgentPlanRef {
  id: string
  /** 桌面口径的图标识（面板的 `fileId`） */
  target: string
  panel: string
  layout?: string | null
  host?: AgentHost
  created: number
  todos: number
}

/** 这个项目里 Agent 经绑定会话出的、没过期没落定的建议（ADR 0217 §五）。 */
export async function listAgentChangePlans(): Promise<AgentPlanRef[]> {
  const out = await changePlanFetch('/api/change-plans?agent=1')
  if (!Array.isArray(out.plans)) {
    throw new EngineError(t('render.failed', { ns: 'errors', status: 200 }), '', 'bad_shape', '')
  }
  return (out.plans as unknown[]).filter((p): p is AgentPlanRef => isRec(p) && isStr(p.id) && isStr(p.target) && isStr(p.panel))
}

/** 用户在窗口里应用了 Agent 的建议卡：记下勾了哪几项（图内的已写进文档，脚本的交回 Agent）。先落定的赢：插件那边先应用过抛 `change_plan_agent_settled`。 */
export async function reportAgentPlanApplied(planId: string, keys: string[]): Promise<void> {
  await changePlanFetch(`/api/change-plans/${encodeURIComponent(planId)}/agent-applied`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ keys }),
  })
}

/** 应用一份脚本修改方案：后端锁内核「脚本还是生成方案时那一版」→ 两处备份 → 原子替换；对不上抛 `change_plan_figure_changed`。 */
export async function applyChangePlanScript(planId: string, opts?: { confirmDataChange?: boolean }): Promise<{ backup: string; after_sha256: string }> {
  // 数据会变的方案（`group.confirm.kind === 'script_data_changed'`）要带用户点过「就这样改」的确认；后端没带就拒（`change_plan_script_data_unconfirmed`）
  const out = await changePlanFetch(
    `/api/change-plans/${encodeURIComponent(planId)}/apply-script`,
    opts?.confirmDataChange
      ? { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ confirm_data_change: true }) }
      : { method: 'POST' },
  )
  const applied = out.applied as { backup?: unknown; after_sha256?: unknown } | undefined
  if (!applied || !isStr(applied.backup) || !isStr(applied.after_sha256)) {
    throw new EngineError(t('render.failed', { ns: 'errors', status: 200 }), '', 'bad_shape', '')
  }
  return { backup: applied.backup, after_sha256: applied.after_sha256 }
}

/** 撤销一份已应用的脚本修改（按备份还原）；脚本在应用之后又被改过抛 `change_plan_script_undo_conflict`。 */
export async function undoChangePlanScript(planId: string): Promise<void> {
  await changePlanFetch(`/api/change-plans/${encodeURIComponent(planId)}/undo-script`, { method: 'POST' })
}

/** 脚本方案生成期间脚本被改过（冲突）之后，「恢复到开始前的版本」：按起跑快照那份备份还原；脚本此刻不再是冲突时看到的那一版就抛 `change_plan_script_restore_conflict`。 */
export async function restoreChangePlanScript(body: { backup: string; script: string; expect_sha256: string }): Promise<void> {
  await changePlanFetch('/api/change-plans/restore-script', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body),
  })
}

/**
 * 脚本方案生成中再说一句（ADR 0243 §六 24）：后端把正在运行的 `planId` 标为已替代，新一代接手它的半成品与已用预算，原请求与这句补充一起交给 Agent。
 * 回新的 `plan_id`（轮询同 `getChangePlan`，同一张卡）；不是运行中的脚本方案 / 已结束 → `change_plan_unknown`，已被替代 / 脚本上有别的会话 → `change_plan_busy`。
 */
export async function supersedeChangePlan(
  planId: string,
  body: { instruction: string; id?: string; connection?: string; model?: string; effort?: string; attachments?: string[]; client_request_id?: string },
): Promise<ChangePlanTask> {
  const out = await changePlanFetch(`/api/change-plans/${encodeURIComponent(planId)}/supersede`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body),
  })
  if (!isStr(out.plan_id) || (out.state !== 'running' && out.state !== 'ready' && out.state !== 'failed')) {
    throw new EngineError(t('render.failed', { ns: 'errors', status: 200 }), '', 'bad_shape', '')
  }
  return out as unknown as ChangePlanTask
}

/**
 * 停止一份生成中的脚本方案（ADR 0243 §六 24）：同一个 `plan_id` 继续轮询，直到终态——留下了已改好的部分 = `ready` + `incomplete`，没有改动 = `failed` `change_plan_stopped`。
 * 幂等；已结束 / 不是脚本方案 → `change_plan_unknown`。
 */
export async function stopChangePlan(planId: string): Promise<void> {
  await changePlanFetch(`/api/change-plans/${encodeURIComponent(planId)}/stop`, { method: 'POST' })
}

/** 把方案私有目录里的参考图复制回暂存区（原件不动）：带图的方案落回直接改脚本时用；回的 id 可交给 `/api/ai/run`。没有附件 = 空数组。 */
export async function restageChangePlanAttachments(planId: string): Promise<{ id: string; kind: 'image' | 'file'; name: string }[]> {
  const out = await changePlanFetch(`/api/change-plans/${encodeURIComponent(planId)}/restage-attachments`, { method: 'POST' })
  const list = Array.isArray(out.attachments) ? out.attachments : []
  return list.filter((x): x is { id: string; kind: 'image' | 'file'; name: string } => !!x && isStr((x as { id?: unknown }).id) && isStr((x as { name?: unknown }).name))
}

/** 放弃一份方案（幂等）。 */
export async function discardChangePlan(planId: string): Promise<{ discarded: boolean }> {
  const out = await changePlanFetch(`/api/change-plans/${encodeURIComponent(planId)}/discard`, {
    method: 'POST',
  })
  return { discarded: out.discarded === true }
}

/**
 * 停止这张图正在进行的构建 / 渲染（画布角标「停止」）：后端当场硬杀这份配置的工作进程，
 * 并作废此前发起而还在准备阶段的渲染请求。`stopped: false` 是诚实的降级（native 会话不杀、
 * 或没有会话可杀）——调用方的「已停止」仍成立：本地在途请求已经丢弃。
 */
export async function engineStop(id: string): Promise<{ stopped: boolean; reason?: string }> {
  const claim = projectClaim()
  const res = await fetch(apiUrl('/api/engine/stop'), withProject({
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ id }),
  }))
  const body = await res.json().catch(() => ({}) as Record<string, unknown>)
  if (!res.ok) {
    noteProjectGone(res.status, body, claim)
    throw new Error(
      (body.error as string) || t('render.failed', { ns: 'errors', status: res.status }),
    )
  }
  return { stopped: body.stopped === true, reason: body.reason as string | undefined }
}

/**
 * 作废这张图的热会话（QuickEdit「重新构建」）：下一次 `engineRender` 从头跑
 * 脚本。后端只让会话过期——不起 worker、不动源脚本、不写回、不清 override。
 * `invalidated: false` 是诚实的降级（native 会话是用户自己终端里的进程，不杀），
 * 调用方照常重新渲染，但要说出「源脚本没有重跑」。
 */
export async function engineInvalidate(
  id: string,
): Promise<{ invalidated: boolean; reason?: string }> {
  const claim = projectClaim()
  const res = await fetch(apiUrl('/api/engine/invalidate'), withProject({
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ id }),
  }))
  const body = await res.json().catch(() => ({}) as Record<string, unknown>)
  if (!res.ok) {
    noteProjectGone(res.status, body, claim)
    throw new Error(
      (body.error as string) || t('render.failed', { ns: 'errors', status: res.status }),
    )
  }
  return { invalidated: body.invalidated === true, reason: body.reason as string | undefined }
}

/**
 * 高清位图预览：含 imshow 的面板用 SVG 显示会糊，退出编辑态后走这个。
 *
 * **按 patches 出图**，与热会话当前是哪个变体无关——旧的 `/api/engine/png`
 * 从 live figure 直接 savefig，同文件多变体时后渲染的那个会把像素喂给别人
 * （「一个面板显示了另一个面板的图」）。返回 Blob 而不是 URL：`<img src>`
 * 只能发 GET，而这里要把整份 patches 带上去。
 */
export async function enginePreviewPng(
  id: string,
  patches: unknown[],
  bucket: number,
  signal?: AbortSignal,
  source: EnginePngOptions = {},
  pj: string | null = currentProjectId(),
): Promise<Blob> {
  const archived = source.figure_snapshot !== undefined
  if (source.chart) {
    const snapshot = await enginePreviewPngSnapshot(id, patches, bucket, signal, source, pj)
    const png = snapshot.url.slice(snapshot.url.indexOf(',') + 1)
    return new Blob([Uint8Array.from(atob(png), c => c.charCodeAt(0))], { type: 'image/png' })
  }
  if (archived) {
    // 既有快照由服务端直接读取。正在执行用户脚本的预览仍只请求一次。
    const input = structuredClone({ patches, source })
    return readPreview(async (requestSignal, send) => {
      const res = await previewPngResponse(id, input.patches, bucket, requestSignal, false, input.source, pj, send)
      const blob = await res.blob()
      if (!blob.size) throw invalidFigureSnapshotPreview()
      return blob
    }, signal)
  }
  const blob = await (await previewPngResponse(id, patches, bucket, signal, false, source, pj)).blob()
  if (source.figure_origin !== undefined && !blob.size) throw invalidFigureSnapshotPreview()
  return blob
}

export interface EnginePngOptions extends ArtifactRequestFields {
  figure_origin?: FigureOrigin
  chart?: PanelChartState
  chart_source?: ChartSourceRef
  /** 计算图表的坐标合同（仅 /2 面板携带；见 EngineRenderOptions.render_profile）。 */
  render_profile?: 'native-manifest/1' | 'native-manifest/2'
  /** Immutable archived pixels only; never a live editable manifest. */
  figure_snapshot?: FigureSnapshot
}

export interface FigureSnapshotPreview {
  preview_source: 'figure_snapshot'
  figure_snapshot: FigureSnapshot
  svg: string
  size_mm: [number, number]
}

const invalidFigureSnapshotPreview = () => new EngineError('The archived Figure preview could not be verified.', '', 'figure_snapshot_preview_invalid')

export async function fetchFigureSnapshotPreview(
  id: string, patches: unknown[], reference: FigureSnapshot, signal?: AbortSignal,
  pj: string | null = currentProjectId(),
): Promise<FigureSnapshotPreview> {
  if (!validFigureSnapshot(reference, id) || figureSnapshotPreviewIdentity(reference) === null) throw invalidFigureSnapshotPreview()
  const frozen = structuredClone(reference)
  const payload = JSON.stringify({ id, patches, figure_snapshot: frozen })
  return readPreview(async (requestSignal, send) => {
    const claim = projectClaim(pj, requestSignal)
    const res = await send(apiUrlFor('/api/figure-preview', pj), withProjectFor({
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: payload, signal: requestSignal,
    }, pj))
    if (!res.ok) {
      const body = await errorBody(res)
      noteProjectGone(res.status, body, claim)
      throw new EngineError((body.error as string) || t('render.previewPngFailed', { ns: 'errors', status: res.status }),
        (body.traceback as string) || '', (body.code as string) || '', (body.module as string) || '',
        body.project_env as ProjectEnvFailure | undefined, body.dependency_repair as DependencyRepairOffer | undefined,
        { params: body.params as Record<string, unknown> | undefined })
    }
    const value = await res.json().catch((err: unknown) => {
      if (isConnectFailure(err)) throw err
      return null
    }) as FigureSnapshotPreview | null
    if (!value || value.preview_source !== 'figure_snapshot' || typeof value.svg !== 'string' || !value.svg.trim()
      || !Array.isArray(value.size_mm) || value.size_mm.length !== 2
      || !value.size_mm.every(size => typeof size === 'number' && Number.isFinite(size) && size > 0)
      || !sameFigureSnapshotReference(frozen, value.figure_snapshot)) throw invalidFigureSnapshotPreview()
    return value
  }, signal)
}

export async function enginePreviewPngSnapshot(
  id: string, patches: unknown[], bucket: number, signal?: AbortSignal, source: EnginePngOptions = {},
  pj: string | null = currentProjectId(),
): Promise<{ url: string; manifest: Manifest; sourceBacked?: unknown; chartRevision?: string; figureOrigin?: FigureOrigin }> {
  const origin = checkedFigureOrigin(id, source.figure_origin, source)
  const res = await previewPngResponse(id, patches, bucket, signal, true, source, pj)
  const frame = await res.json() as { png: string; manifest: Manifest; artifact_source?: unknown; source_backed?: unknown; chart_revision?: string; figure_origin?: FigureOrigin }
  if (origin !== undefined && (!frame || !sameFigureOrigin(origin, frame.figure_origin) || !frame.manifest || !frame.png)) {
    throw new EngineError('The historical Figure response has no matching pixels and geometry.', '', 'svg_source_unavailable')
  }
  if (source.chart && (typeof frame.chart_revision !== 'string' || !frame.chart_revision || !frame.manifest || !frame.png)) {
    throw new EngineError('The chart response has no paired pixels and geometry.', '', 'chart_render_pair_missing')
  }
  if (source.source_policy) {
    const g = verifiedSource(frame.artifact_source, id, source.source_policy)
    if (!source.expected_source || g.bytesSha256 !== source.expected_source.bytes_sha256 || g.sizeBytes !== source.expected_source.size_bytes) throw new ArtifactValidationError('source_changed')
  }
  // 来源驱动策略：这次响应自己的准入结论（对照确认绑定的是**显示给用户的这一份**，不是更早那次 render 的）
  return { url: `data:image/png;base64,${frame.png}`, manifest: frame.manifest, sourceBacked: frame.source_backed,
    ...(origin !== undefined ? { figureOrigin: frame.figure_origin } : {}),
    ...(source.chart ? { chartRevision: frame.chart_revision } : {}) }
}

async function previewPngResponse(
  id: string, patches: unknown[], bucket: number, signal?: AbortSignal, withManifest = false, source: EnginePngOptions = {},
  pj: string | null = currentProjectId(), send: typeof fetch = fetch,
): Promise<Response> {
  const origin = checkedFigureOrigin(id, source.figure_origin, source)
  const archived = source.figure_snapshot !== undefined
  const reference = archived ? structuredClone(source.figure_snapshot) : undefined
  if (archived && (withManifest || source.chart !== undefined || source.chart_source !== undefined
    || !validFigureSnapshot(reference, id) || figureSnapshotPreviewIdentity(reference) === null)) throw invalidFigureSnapshotPreview()
  const claim = projectClaim(pj, signal)
  const res = await send(apiUrlFor('/api/engine/preview_png', pj), withProjectFor({
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ id, patches, w: bucket, ...source, ...(origin === undefined ? {} : { figure_origin: origin }), ...(withManifest ? { with_manifest: true } : {}) }),
    signal,
  }, pj))
  if (!res.ok) {
    const body = await errorBody(res)
    noteProjectGone(res.status, body, claim)
    throw new EngineError(
      (body.error as string) || t('render.previewPngFailed', { ns: 'errors', status: res.status }),
      (body.traceback as string) || '',
      (body.code as string) || '',
      (body.module as string) || '',
      body.project_env as ProjectEnvFailure | undefined,
      body.dependency_repair as DependencyRepairOffer | undefined,
      { params: body.params as Record<string, unknown> | undefined, retryable: body.retryable as boolean | undefined, installRoute: body.install_route as string | undefined },
    )
  }
  if (archived) {
    let echoed: unknown
    try { echoed = JSON.parse(res.headers.get('X-Tavotto-Figure-Snapshot') ?? '') }
    catch { throw invalidFigureSnapshotPreview() }
    if (res.headers.get('Content-Type')?.split(';')[0].trim() !== 'image/png'
      || !sameFigureSnapshotReference(reference, echoed)) throw invalidFigureSnapshotPreview()
  }
  if (origin !== undefined && !withManifest) {
    let echoed: unknown
    try { echoed = JSON.parse(res.headers.get(`X-${PRODUCT_NAME}-Figure-Origin`) ?? '') }
    catch { throw new EngineError('Missing historical Figure identity.', '', 'svg_source_unavailable') }
    if (res.headers.get('Content-Type')?.split(';')[0].trim() !== 'image/png' || !sameFigureOrigin(origin, echoed)) {
      throw new EngineError('Mismatched historical Figure identity.', '', 'svg_source_unavailable')
    }
  }
  return res
}

/**
 * 写回事务的成功响应（update_source 与 history/restore 同构）。
 *
 * 写回是覆盖用户原始文件的一步，后端把它做成了 prepare → verify → commit 的
 * 事务：前置校验（素材 mtime / 脚本 sha1）、干净重放校验（全新 worker 全量重放
 * 一遍，与热态 manifest 逐元素比几何）、提交（备份 + 原子替换 + 尺寸自检）。
 * 任一环不过一律 409 且原文件零改动，所以成功路径上 `warnings` 恒为空。
 */
export interface WriteBackResponse {
  figure_origin?: FigureOrigin
  updated: string[]
  backup_dir: string
  warnings: string[]
  /** patchspec 权威哈希，与 baked 版本条目里的同源 */
  patch_hash: string
  /** 写回后各文件的新 sha1 */
  source_sha1: Record<string, string>
  /** 干净重放出的 manifest 的内容指纹 */
  manifest_hash: string
  verification: {
    /** ok = 与热态逐元素比过且一致；fresh_only = 热态不是这组 patches，无从对照 */
    replay: 'ok' | 'fresh_only'
    /** 逐项比对过的元素数 */
    elements: number
    reason?: string
    /**
     * 像素门（ADR 0049）：ok = 热态与重放的探针图比过且一致；
     * hot_rebuilt = 热会话在探针中途被重开，本次像素比对作废（如实报告）。
     * replay 为 fresh_only 时该键不出现。
     */
    pixels?: 'ok' | 'hot_rebuilt'
  }
  /** 落盘后页面尺寸与 manifest 对不上（文件已替换，备份仍在） */
  post_check?: 'size_mismatch'
}

/** 写回被阻断时后端给的 code（全部 409，原文件一个字节都没动） */
export interface WriteBackDiff {
  gid: string
  field: string
  hot: unknown
  fresh: unknown
  /** field === 'pixels'（像素门，ADR 0049）时的指标 / 越界项 / 阈值 */
  metrics?: Record<string, number | string | boolean>
  exceeded?: Record<string, number>
  tolerance?: Record<string, number>
}

/** 用当前 overrides 全质量重出该 stem 的 PDF+PNG，原子替换 figures 里的原文件。
 *  annotations 非空 = 顺带把画布标注烙进原图（坐标已换算成该图自身的 mm）。
 *  expectedMtime = 前端手里这份素材的 mtime，与磁盘对不上后端回 409
 *  source_changed（素材被工具之外改过，按旧状态覆盖会吃掉别人的改动）。 */
export const updateSourceFiles = async (
  id: string,
  patches: unknown[],
  annotations?: ExportObject[],
  expectedMtime?: number,
  source: Pick<EngineRenderOptions, 'figure_origin'> = {},
  pj?: string | null,
) => {
  const origin = checkedFigureOrigin(id, source.figure_origin, source)
  const response = await jsonFetch<WriteBackResponse & { baked: boolean }>('/api/engine/update_source', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({
      id, patches,
      ...(annotations?.length ? { annotations } : {}),
      ...(expectedMtime ? { expected_mtime: expectedMtime } : {}),
      ...(origin === undefined ? {} : { figure_origin: origin }),
    }),
  }, pj)
  verifyFigureOriginEcho(origin, response)
  return response
}

/* -------------------------------- AI 桥 ----------------------------------- */

/**
 * 编码 Agent 的 id。**故意是 string 而不是联合类型**：注册表在后端
 * （`engine/ai_agents.py`），前端加一个 `'codex' | 'claude'` 就等于第二份
 * 权威——后端加了第三个 Agent，前端的类型系统会把它判成非法值。
 * 所有 id 一律拿后端返回的 `agents[]` 校验，见 `agentById` / `usableAgents`。
 */
export type AiAgentId = string

/**
 * Agent 的界面状态。语义（以及为什么不是一个 `installed: boolean`）见
 * `docs/adr/0015-coding-agent-registry-and-settings.md`。
 * `detecting` 是**前端本地**的加载态，后端不会返回它。
 */
export type AiAgentState =
  | 'ready'
  | 'installed'
  | 'needs_auth'
  | 'broken'
  | 'not_installed'
  | 'disabled'

export type AiAgentUiState = AiAgentState | 'detecting'

/** 详情页折叠区里的诊断材料；一级列表不显示它们 */
export interface AiAgentDiagnostics {
  /** 后端找过哪些目录（比干甩一句「未安装」有用得多） */
  searched: string[]
  /** 找到了却启动不了的候选（典型：WindowsApps 里坏掉的商店版执行别名） */
  broken_path: string | null
  /** 无副作用就绪检查的结论 */
  readiness: 'ready' | 'needs_auth' | 'unknown'
  /** 稳定诊断串（不含任何账号信息） */
  readiness_detail: string | null
}

export interface AiModelDetail {
  id: string
  display_name: string
  description: string
  /** 型号自己的档位。`efforts_known` 不为 true 时空只表示“不知道”，回落到 Agent 级 `efforts` */
  efforts: string[]
  /** 加字段：true = 目录明确给了该型号，`efforts` 空 = 明确没有档位（不显示强度选择、不传 effort）；缺省 / false = 未知 */
  efforts_known?: boolean
  default_effort: string | null
}

export interface AiAgentCaps {
  id: AiAgentId
  display_name: string
  /** 稳定图标键（不是路径、不是远程地址）；前端 AgentIcon 按它画本地 SVG */
  icon_key: string

  state: AiAgentState
  installed: boolean
  /** 用户是否允许 Tavotto 使用它（没表过态时跟着「装没装」走） */
  enabled: boolean
  /** 现在能不能真的派活给它 = enabled && installed && 状态不是坏/未装/需登录 */
  usable: boolean

  version: string | null
  /** 实际生效的可执行文件（自动探测或自定义路径解析后的那一个） */
  executable_path: string | null
  /** 用户设过的自定义可执行文件；null = 自动检测 */
  path_override: string | null
  /** 从哪儿找到的：path / homebrew / npm_global / chatgpt_bundle / codex_desktop_bundled …（闭集是后端 ai_agents.SOURCES） */
  detection_source: string | null
  /**
   * 模型清单来自比这份 CLI 新的版本（新型号可能用不了）时：怎么更新。没这回事 / 老后端 = 缺省或 null。
   * `switch` = 本机已有更新的一份、改用它；`install` = 应用内装一份新的；`manual` = 只能自己更新（`source` 决定怎么说）。
   */
  cli_update?: AiCliUpdate | null

  models: string[]
  default_model: string | null
  /**
   * 与 `models` 并行的型号详情（显示名 / 说明 / 该型号自己支持的强度档位）。
   * 加字段协议：旧后端不带（缺省 = 只有 id），第三方接口接管时为空。
   */
  model_details?: AiModelDetail[]
  /** 确定只吃文字、看不了参考图的型号（后端 `ai_attachments.known_text_only`，ADR 0175）；没有 / 老后端 = 都不知道，照常发送 */
  no_vision?: string[]
  efforts: string[]
  default_effort: string | null

  /** 当前接管这家 CLI 的第三方接口；null = 用 CLI 自己的登录态 */
  endpoint: AiEndpoint | null
  active_endpoint_id: string | null

  features: {
    third_party_endpoints: boolean
    model_selection: boolean
    effort_selection: boolean
    /** 第三方接口属 OpenAI 族（Codex，只认 Responses 协议，界面不再让选协议） */
    wire_api_selection: boolean
    readiness_probe: boolean
    /** 有官方登录命令（设置页在 needs_auth 时给「登录 …」按钮） */
    login: boolean
  }
  /** 登录按钮上的账号名（「登录 ChatGPT」）；不支持登录 = null */
  login_account: string | null

  diagnostics: AiAgentDiagnostics

  /** 有一键安装规格时才有；没有就不显示安装入口 */
  install?: AiInstallState & { method: 'npm'; package: string | null; available: boolean }
}

/** `npm install -g` 的进度（后台线程，前端轮询） */
export interface AiInstallState {
  status: 'idle' | 'running' | 'done' | 'error'
  code?:
    | 'npm_missing'
    | 'npm_failed'
    | 'installed_but_not_found'
    | 'timeout'
    | 'spawn_failed'
    | 'managed_cli_offline'
    | 'managed_cli_tls'
    | 'managed_cli_source_unavailable'
    | 'managed_cli_hash_mismatch'
    | 'managed_cli_unsupported_platform'
    | 'managed_cli_disk_full'
    | 'managed_cli_invalid_archive'
    | 'managed_cli_write_failed'
    | 'managed_cli_launch_failed'
    | 'managed_cli_cancelled'
  log?: string
  /** 应用内下载安装的进度 0–1；没有就只显示「正在安装…」 */
  progress?: number
}

/** 第三方 API 接入。密钥永远不回传，只给「有没有」和尾四位。 */
export interface AiEndpoint {
  id: string
  label: string
  agent: AiAgentId
  base_url: string
  models: string[]
  default_model: string | null
  wire_api: 'responses'
  has_key: boolean
  key_hint: string
  /** 后端判定这条记录现在不能用（唯一判据在 `ai_providers.incompatibility`）；null = 可用 */
  incompatible: 'codex_chat_removed' | null
  /** 不能用、且能对上已知厂商 → 可一步迁移：`codex_responses` = 该厂商支持 Responses，原地改协议；
   *  `claude` = 只有 Anthropic 端点，改由 Claude Code 接入；null = 对不上，只能手动编辑 */
  migratable: 'codex_responses' | 'claude' | null
  /** 图标键：地址对上厂商目录某一行就是那家，否则 'custom'（通用图标）；老后端缺省 */
  icon_key?: string
  /** 账号登录（设备码 OAuth）的记录：只有这些字段，令牌一个字节都不回传 */
  auth?: 'oauth'
  signed_in?: boolean
  oauth_expires_ms?: number | null
  oauth_provider?: string | null
  oauth_region?: string | null
}

/** 一家支持账号登录的厂商。`oauth_available=false`（Tavotto 还没有它的 client_id）时界面不出现入口 */
export interface AiOauthProvider {
  label: string
  oauth_available: boolean
  regions: string[]
  default_region: string
}

export type AiOauthFlowState = 'waiting' | 'signed_in' | 'expired' | 'denied' | 'cancelled' | 'failed'

export interface AiOauthFlow {
  flow_id: string
  provider: string
  region: string
  state: AiOauthFlowState
  user_code: string
  verification_uri_complete: string
  /** 绝对毫秒 */
  expires_at: number
  /** 轮询间隔（秒） */
  interval: number
  endpoint_id?: string
}

export interface AiEndpointPreset {
  id: string
  /** 品牌名（存成接口时的默认名）；界面显示的名字走 `label_key`（`dialogs:settings.agents.<label_key>`） */
  label: string
  /** 厂商目录（`engine/ai_catalog.json`）的 i18n 键；老后端 / 测试夹具可缺省 → 回退 `label` */
  label_key?: string
  /** 厂商图标键（`VendorIcon`）；表外 / 缺省 = 通用图标 */
  icon_key?: string
  agent: AiAgentId
  /** 'custom' = 官方登录态 / 自定义两类「用户自填」行；老后端缺省 → 不分组 */
  region?: 'cn' | 'global' | 'custom'
  base_url: string
  /** 申请 Key 的页面（https）；空 = 没有 */
  key_url?: string
  /** 申请 Key 的补充一句话（i18n 键，同 `label_key` 的解析方式） */
  key_hint_key?: string
  models: string[]
  wire_api?: 'responses'
  note?: string
}

export type AiModelsFetchReason =
  | 'no_key'
  | 'key_origin_mismatch'
  | 'insecure_url'
  | 'timeout'
  | 'unauthorized'
  | 'bad_response'
  | 'network'

export interface AiModelsFetchResult {
  models: string[]
  /** 'none' = 没取到（看 `reason`），界面保持预设 / 手填的列表不变 */
  source: 'live' | 'cache' | 'none'
  reason: AiModelsFetchReason | null
}

export interface AiCapabilities {
  /** 顺序即界面顺序，由后端注册表决定 */
  agents: AiAgentCaps[]
  endpoints: AiEndpoint[]
  presets: AiEndpointPreset[]
  /** 账号登录：厂商 id → 可用性；老后端没有，缺省 = 没有入口 */
  oauth?: Record<string, AiOauthProvider>
  /** 上次探测完成的时刻（毫秒；与 AiHistoryEntry 的 *_ms 同一约定） */
  checked_at_ms: number
  /** TAF 实验开关（`ai.taf.enabled`）是否开着；老后端没有，缺省 = 关。助手面板的「从数据出图」只在它为真时出现 */
  taf_enabled?: boolean
  /** 「从数据到图」v2 的开关（`ai.data_figure.enabled`，缺省跟随 `ai.taf.enabled`）；首页 / 工作台的数据入口只认它。老后端没有，缺省 = 关 */
  data_figure_enabled?: boolean
  /** 数据页的「反馈绘图问题」入口（`ai.data_figure.feedback`，默认关；ADR 0231）；老后端没有，缺省 = 关 */
  data_feedback_available?: boolean
  /** 「改图助手 / 一键排版先出修改方案卡」的开关（`ai.change_plan.enabled`，默认开）；老后端没有 = 当开着（但方案路径本身要新后端，老后端会回 invalid_change_plan 落到旧路径） */
  change_plan_enabled?: boolean
  /** 从零绘制机理图：`early_access` = Pro 超前体验，`open` = 人人可用；老后端没有 = 入口不出现 */
  mechanism_draw?: 'early_access' | 'open'
  /** 提问回答用结构块（ADR 0245，`ai.answer_blocks.enabled`，默认关）；老后端没有这一键 */
  answer_blocks_enabled?: boolean
  /**
   * 「使用你的 AI 来修复」的 AI 环境修复任务后端能不能真跑（ADR 0148 / 0149）。老后端没有；`false` = 没有内置执行器能用的 API 连接
   * （只连了命令行 AI 时也是 false）：按钮照常出现（每次失败都出），点击走「这个问题 AI 暂时还不会修」降级
   */
  ai_fix_available?: boolean
  /**
   * 「转换时允许 AI 不受沙盒限制」（Windows 专属开关，默认关）。**只有 Windows 后端才给这一键**：缺省（别的平台 / 老后端）= 设置里不出现该行
   */
  convert_unsandboxed_windows?: boolean
  /** 「连接 AI」视图（老后端没有 → 退回 `agents` 的旧界面） */
  vendors?: AiVendor[]
  connections?: AiConnection[]
  /** 后端按系统语言给的排序提示；前端以界面语言为准 */
  locale_region?: 'cn' | 'global'
}

/* --- 「连接 AI」：厂商目录与连接视图（接口约定见 docs/implementation 的连接 AI 方案；旧后端没有这些字段 → 沿用旧界面） --- */

/** 一家厂商的一种连接方式（同一厂商的 API Key 与订阅登录合并成一个厂商时有多种） */
export interface AiVendorMethod {
  id: string
  /** siwc = Sign in with ChatGPT（浏览器授权、我们自己保存令牌，只走内置；ADR 0209）；hosted = 「Tavotto Agent」内置 AI（ADR 0200） */
  kind: 'key' | 'login' | 'oauth' | 'siwc' | 'hosted'
  /** 方式名的 i18n 键（`method.subscription` / `method.apiKey` / `method.kimiCode` / `method.codingPlan` / `method.account`） */
  label_key?: string | null
  /** key 类：对应的目录行 id（保存连接时作为厂商 id） */
  catalog_id?: string
  /** login 类：登录用的家族（codex / claude） */
  agent?: string
  /** login / oauth 类：这种方式对应的连接 id（`sub:codex` / `sub:claude` / `minimax-oauth`） */
  connection_id?: string
  key_url?: string
  key_hint_key?: string
  needs_base_url?: boolean
  available: boolean
  /** 「Tavotto Agent」没有授权时的开通入口（ADR 0200 §一 修订）：只是展示，没有对应连接、不可选 */
  locked?: boolean
}

/** 可连接的厂商（设置页 / 连接弹窗的一行）。`connect`：key = 填 API Key；login = 订阅登录；oauth = 账号登录（设备码） */
export interface AiVendor {
  id: string
  /** 英文品牌名兜底；界面显示名走 `label_key`（`dialogs:settings.agents.<label_key>`），订阅类 / 自定义为 null */
  label: string
  label_key?: string | null
  /** Key 提示的 i18n 键（同 `label_key` 的解析方式） */
  key_hint_key?: string
  /** 只有自定义为 true */
  needs_base_url?: boolean
  /** 这家厂商的连接方式；缺省（老后端）= 只有 `connect` 那一种 */
  methods?: AiVendorMethod[]
  /** 彩色标志的键（`BrandLogo`）；表外 = 通用图标 */
  logo: string
  region: 'cn' | 'global' | 'custom'
  connect: 'key' | 'login' | 'oauth' | 'siwc' | 'hosted'
  /** 「去申请 Key」页面（https） */
  key_url?: string
  /** login 类：对应 CLI 已安装才 true；oauth 类：client_id 已配置才出现 */
  available: boolean
  /** `connect: 'hosted'` 且没有授权：这一行只是「开通 Pro 以启用」的入口，不是连接（`connections` 里没有它） */
  locked?: boolean
}

/** 已连接 / 需要重新登录的连接（模型选择器的一级）。订阅类 id = `sub:codex` / `sub:claude`；Key / OAuth 类 = provider id */
export interface AiCliUpdate {
  current: string
  seen: string
  source: string | null
  action: 'switch' | 'install' | 'manual'
}

export interface AiConnection {
  id: string
  vendor: string
  label: string
  logo: string
  state: 'ready' | 'needs_auth' | 'error'
  models: string[]
  model_details?: AiModelDetail[]
  /** 同 `AiAgentCaps.no_vision` */
  no_vision?: string[]
  default_model: string | null
  efforts?: string[]
  default_effort?: string | null
  /** key 类连接对应的连接方式 id（`AiVendorMethod.id`，如 `openai-api:key`）；老后端没有，前端按 catalog_id / vendor + 类型推断 */
  method?: string
  /** key 类连接对应的目录行 id（同 `AiVendorMethod.catalog_id`） */
  catalog_id?: string
  /** 连的是明文 http 的局域网模型服务器（只放行、界面提示一句） */
  insecure_lan?: boolean
  /** state=error 时的原因码（unauthorized / network / timeout / endpoint_unusable / builtin_only / …） */
  error?: string
  /** error=endpoint_unusable 时探测给出的主要原因（闭集，见 `AiProbeReason`） */
  error_reason?: AiProbeReason
  /** 内置循环说的对话协议；老后端没有 */
  protocol?: AiWireProtocol | null
  /** 保存 / 重新检查时真发过对话请求、地址与型号至今没变 */
  protocol_checked?: boolean
  /** 只给诊断 / 测试看，界面不显示 */
  route?: 'cli:codex' | 'cli:claude' | 'builtin'
  /** 订阅类连接：背后那份 CLI 比它的模型清单旧时怎么更新（同 `AiAgentCaps.cli_update`） */
  cli_update?: AiCliUpdate | null
  /** 「Tavotto Agent」（内置 AI，ADR 0200）：没有 Key、不能检查 / 编辑 / 断开，选中即用 */
  hosted?: boolean
  /** SIWC 连接（`siwc:chatgpt`）：登录的 ChatGPT 账号邮箱，只作显示 */
  account_email?: string
}

/** 对话协议（后端 `ai_providers.protocol_of`） */
export type AiWireProtocol = 'anthropic' | 'openai-responses' | 'openai-chat'

/** 协议探测的失败原因闭集（后端 `ai_probe.REASONS`）；`ok` 只出现在逐协议的结论里 */
export type AiProbeReason =
  | 'ok'
  | 'unauthorized'
  | 'quota'
  | 'no_model'
  | 'wrong_protocol'
  | 'network'
  | 'web_page'
  | 'bad_reply'

/** 保存 / 重新检查后后端给的探测摘要（没有响应体） */
export interface AiProbeSummary {
  /** 拿到了结论（false = 断网 / 缺型号，记录没动） */
  checked: boolean
  protocol: AiWireProtocol | null
  requested: AiWireProtocol | null
  switched: boolean
  /** 全不通时的主要原因；通了 / 没结论 = null */
  reason: AiProbeReason | null
  reasons: Record<string, AiProbeReason>
}

export interface AiConnectBody {
  /** 带已有连接 id = 换 Key / 换型号 */
  id?: string
  /** 带 `id` 时可省：按已存记录自己的连接方式处理 */
  vendor?: string
  /** 带 `id`（换已存连接）时可省：沿用已存的 Key */
  api_key?: string
  base_url?: string
  model?: string
  /** 用户自己填的全部型号（后端去重、至多 50 项）；`model` 仍给默认的那一个 */
  models?: string[]
  label?: string
  /** 缺省或 'auto' = 保存时自动探测协议；界面不让用户选 */
  wire?: 'auto' | AiWireProtocol
}

export interface AiConnectResult {
  ok: boolean
  connection?: AiConnection
  /** 稳定原因码（ok=false 或保存了但试取型号失败时） */
  reason?: string
  probe?: AiProbeSummary | null
}

/** 连接一个 Key 类厂商（保存前后端会试取一次型号清单） */
export const connectAi = (body: AiConnectBody) =>
  jsonFetch<AiConnectResult>('/api/ai/connections', jsonPost(body))

/** 重新探测一条 Key 连接的对话协议（会联网，最长约 30 秒）；订阅 / 账号登录类 404 */
export const checkAiConnection = (id: string) =>
  jsonFetch<AiConnectResult>(`/api/ai/connections/${encodeURIComponent(id)}/check`, jsonPost())

/** 断开一个连接（订阅类不可删，只能在命令行里退出登录） */
export const disconnectAi = (id: string) =>
  jsonFetch<{ ok: boolean; revoked?: boolean }>(`/api/ai/connections/${encodeURIComponent(id)}`, { method: 'DELETE' })

/** Sign in with ChatGPT 的一次登录（ADR 0209）。`state` 闭集；`reason` 只在 failed 时有（后端 `siwc_login.REASONS`） */
export interface AiSiwcFlow {
  flow_id: string
  state: 'waiting' | 'exchanging' | 'signed_in' | 'plan_disabled' | 'denied' | 'cancelled' | 'expired' | 'failed'
  authorize_url: string
  reason?: string
}

/** 发起 ChatGPT 登录：返回授权地址（用系统浏览器打开），之后轮询 `fetchSiwcFlow` */
export const startSiwcLogin = (newAccount = false) =>
  jsonFetch<{ ok: boolean; flow_id: string; flow: AiSiwcFlow }>('/api/ai/siwc/login', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(newAccount ? { new_account: true } : {}),
  })

export const fetchSiwcFlow = (flowId: string) => jsonFetch<AiSiwcFlow>(`/api/ai/siwc/flows/${encodeURIComponent(flowId)}`)

/** 失败选择题里选了「改用 Codex 登录」：后端记下来，之后列出 Codex 登录与 sub:codex 连接（登录本身仍走 `startAiLogin('codex')`） */
export const siwcCodexFallback = () => jsonFetch<{ ok: boolean }>('/api/ai/siwc/codex-fallback', { method: 'POST' })

export const cancelSiwcFlow = (flowId: string) =>
  jsonFetch<AiSiwcFlow>(`/api/ai/siwc/flows/${encodeURIComponent(flowId)}/cancel`, { method: 'POST' })

/** 订阅类 / 账号登录类连接发起登录；进度沿用 `fetchAiLoginStatus` / 设备码流程的轮询 */
export const loginAiConnection = (id: string) =>
  jsonFetch<{ ok?: boolean; flow_id?: string }>(`/api/ai/connections/${encodeURIComponent(id)}/login`, jsonPost())

/** 后端是否已给出连接视图（旧后端没有 → 界面退回旧的执行器清单） */
export const hasConnectionView = (caps: AiCapabilities | null | undefined): boolean =>
  !!caps && Array.isArray(caps.vendors) && Array.isArray(caps.connections)

/** 可以派活的连接（state=ready），顺序沿用后端 */
export const readyConnections = (caps: AiCapabilities | null | undefined): AiConnection[] =>
  caps?.connections?.filter((c) => c.state === 'ready') ?? []

/** 此刻有没有任何能用的 AI：有连接视图看连接，否则看旧的可用执行器 */
export const hasUsableAi = (caps: AiCapabilities | null | undefined): boolean =>
  hasConnectionView(caps) ? readyConnections(caps).length > 0 : usableAgents(caps ?? null).length > 0

/** 这一刻该用哪个连接：首选仍 ready 就用它，否则第一个 ready；不改用户存着的首选值 */
export const effectiveConnection = (
  preferred: string | null | undefined,
  caps: AiCapabilities | null | undefined,
): AiConnection | null => {
  const list = readyConnections(caps)
  // 没有（可用的）首选时，「Tavotto Agent」（内置 AI）排第一（维护者 2026-11-21），再是后端给的顺序
  return list.find((c) => c.id === preferred) ?? list.find((c) => c.hosted) ?? list[0] ?? null
}

/** 连接对应的内部执行器家族（只用于旧字段 `agent`；builtin 路由没有） */
export const connectionAgent = (c: AiConnection | null | undefined): AiAgentId | null => {
  if (!c) return null
  if (c.route === 'cli:codex') return 'codex'
  if (c.route === 'cli:claude') return 'claude'
  if (c.id.startsWith('sub:')) return c.id.slice(4)
  return null
}

/**
 * 厂商目录的显示顺序：按界面语言分「国内 / 海外」——中文界面国内在前，其余海外在前；
 * 「自定义」类永远最后；组内保持后端给的顺序。已订阅登录类（`login`）在各自分组内不特殊提前。
 */
export const sortVendors = (vendors: AiVendor[], cnFirst: boolean): AiVendor[] => {
  const rank = (v: AiVendor) =>
    v.connect === 'hosted' ? -1 : v.region === 'custom' ? 2 : (v.region === 'cn') === cnFirst ? 0 : 1
  return vendors
    .map((v, i) => ({ v, i }))
    .sort((a, b) => rank(a.v) - rank(b.v) || a.i - b.i)
    .map((x) => x.v)
}

/** `POST /api/ai/fix` 的响应：成功给修复会话 id；`ok: false` + 稳定原因码（`ai_fix_unavailable` 没有可用的 API 连接 / `ai_fix_busy` 已有别的修复在跑） */
export type AiFixResponse =
  | { ok: true; fix_id: string; /** 内置 AI 因额度没开成、静默退到了别的连接（只有这种才带） */ hosted_fallback?: { reason: string; retry_at: number | null; label: string; kind: 'key' | 'subscription' } }
  | { ok: false; reason: string; /** `ai_hosted_unavailable` 时：「Tavotto Agent」没能开任务的闭集原因（`lib/hostedAi.ts`） */ hosted?: { reason: string; retry_at: number | null } }

/** 请求 AI 环境修复（ADR 0148 / 0149）。body：准备会话 id 与脚本（项目相对路径）；带上界面语言，AI 写给用户的话用它 */
export const requestAiFix = (body: { session_id: string; script: string }) =>
  jsonFetch<AiFixResponse>('/api/ai/fix', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ ...body, locale: i18n.language }),
  })

/** R 修复会话发起时带的东西（ADR 0221 修订 §十二）：项目相对的 R 脚本、对话框里选的 Rscript / 包库、失败的稳定码与原文 */
export interface AiFixRRequest {
  script: string
  rscript?: string
  library?: string
  error?: { code?: string; message?: string; params?: Record<string, string> }
}

/** 「用 R 运行」失败后请求 AI 修 R 环境（`POST /api/ai/fix/r`）；响应形状同 `requestAiFix` */
export const requestAiFixR = (body: AiFixRRequest) =>
  jsonFetch<AiFixResponse>('/api/ai/fix/r', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ ...body, locale: i18n.language }),
  })

/**
 * 修复会话等用户点的那张卡（ADR 0149「问与报」）。`kind`：`approve` 一句话方案 + 确认 / `choice` 选择题 / `pick` 选文件或文件夹 /
 * `send` 发送诊断包。内容都是后端已脱敏的文字；`reads` 是主目录写法（`~/…`）的相对路径，不带本机用户名。
 */
export interface AiFixCard {
  id: string
  kind: 'approve' | 'choice' | 'pick' | 'send'
  /** 触发这张卡的工具名（后端已有；`run_command` 的卡按它渲染完整命令） */
  tool?: string
  summary: string
  details?: string
  reads?: string[]
  not_read?: string
  /** `propose_fix` 说明将要安装的包（规范名 + 版本约束）；用户确认后同名的包不再二次确认 */
  packages?: string[]
  options?: { id: string; label: string }[]
  allow_other?: boolean
  pick?: 'file' | 'dir'
  wants_source?: boolean
  /** `run_command` 的卡：完整命令（后端已脱敏）；`danger` = 第②档（沙盒外执行，红色强调）；`reason` 是模型给的理由；
   *  `cwd` 命令的工作目录；`scripts` 第②档会备份的脚本个数 */
  command?: string
  danger?: boolean
  /** `verify_candidate_environment` 的卡（ADR 0221 §四）：标题与按钮用界面文案，不显示后端那句英文 `summary` */
  template?: 'adopt_candidate' | 'env_clear' | 'r_install' | 'r_runtime' | 'r_lock' | 'r_plan'
  reason?: string
  cwd?: 'scratch' | 'project'
  scripts?: number
  /** R 修复会话的两张卡（ADR 0221 修订 §十二-2）：`r_install` 装 R 包（每会话第一次问）、`r_runtime` 记住 Rscript 与包库（每次问）。
   *  标题与正文由前端按语言出；`library` / `rscript` 是主目录写法的路径，`mirror` 是 `cn`（清华 CRAN）或 `global`（cloud.r-project.org） */
  rscript?: string
  library?: string
  mirror?: 'cn' | 'global'
  /** `r_plan`（ADR 0239 D4-2，`propose_fix` 的 `r_plan`）：装 R 包 / 改运行时 / 删锁合成一张「修复计划」卡，只有计划里有的项才出现；
   *  路径都是主目录写法，`locks` 只是锁目录名。批准范围只含卡上列出的这几项（后端各工具执行时逐项再核） */
  plan?: {
    install?: { packages: string[]; library: string; mirror: 'cn' | 'global' }
    runtime?: { rscript: string; library?: string }
    lock?: { library: string; locks: string[] }
  }
  /** `r_lock`（第 15 期 `clear_r_install_lock`）：将要删除的锁目录名（只是名字，`library` 是它们所在的包库） */
  locks?: string[]
  /** `install_packages` 的源码构建卡（ADR 0221 修订 §九-1）：没有现成安装包、要在本机编译；标题由前端按语言出，`packages` 列包名 */
  source_build?: boolean
  /** 系统组件的卡（ADR 0221 §九-3，`install_system_component` / `ask_user_to_install`）：清单里的 id 与按界面语言选好的名称 / 理由 /
   *  来源（地址或说明）；请你来装的卡另有官方链接 `link` 与一条命令或一句说明 `how`（都来自随版本内置的清单，模型写不进去） */
  component?: string
  title?: string
  why?: string
  source?: string
  link?: string
  how?: string
  manual?: boolean
}

export interface AiFixState {
  fix_id: string
  state: 'running' | 'waiting' | 'finished'
  script: string
  session_id: string
  card: AiFixCard | null
  /** 结束后：`fixed | not_fixed`（AI 自己的说法，要由重跑准备会话验证）/ `convert`（交接给「生成可编辑版本」，带 `handoff`）/ `cancelled` / `failed` */
  outcome: 'fixed' | 'not_fixed' | 'convert' | 'cancelled' | 'failed' | null
  /** 仅 `outcome === 'convert'`：要生成可编辑版本的脚本（项目相对路径）、画图用的位图库与报告里的原输出图（项目相对，可缺；ADR 0143 / 0149 §七） */
  handoff?: { kind: 'convert'; script: string; library: string; path: string | null }
  /** 仅 `outcome === 'fixed'` 且 AI 改过运行参数：它定下的参数（填进脚本的「运行参数」再重跑验证；空数组 = 清掉） */
  run_argv?: string[]
  /** 结束了的 R 修复会话、且 AI 记住了另一个 Rscript / 包库（`set_r_runtime`）：改写那张卡的启动参数（`library: null` = R 默认库） */
  r_runtime?: { rscript: string | null; library: string | null }
  summary: string
  /** 没修好、而最后的错误是「项目外文件夹读不了」（仅 Windows）：结果卡上「修复权限」的一次性不透明令牌（ADR 0153 修订）；没有就不出 */
  repair_token?: string
  /** `failed` 时 runner 的闭集原因码（`budget` / `auth` / `quota` / `network` …） */
  reason: string
  steps: number
  seq: number
  /** 最近一次工具活动（界面按 tool 映射成一句话）；还没有 = null。`detail` 只可能是包名 / 模块名 */
  activity?: { tool: string; phase: 'start' | 'end' | 'denied' | 'running' | 'waiting' | 'wait_timeout'; detail: string; at_ms: number } | null
  /** 现在卡住了：`reason` 闭集；没卡住 = null */
  stalled?: { reason: 'cli_waiting_approval' | 'cli_tool_not_delivered' | 'stalled'; detail: string } | null
  /**
   * 任务清单的进度（`fixtools.next_stage`，按工具组归步；2026-11-25）：四步里走到哪一步 + 第几轮（验证没过又回去修 +1）。
   * 还没调过推进步骤的工具 = null；老后端没有这个键
   */
  stage?: { step: 'diagnose' | 'fix' | 'verify' | 'finish'; round: number } | null
}

/** 三个读写都可显式指定项目（`pj`）：切项目之后要取消 / 重读的是发起时那个项目的修复，不是当前项目的 */
export const fetchAiFix = (fixId: string, pj?: string | null) =>
  jsonFetch<AiFixState>(`/api/ai/fix/${encodeURIComponent(fixId)}`, { cache: 'no-store' }, pj)

export const answerAiFix = (fixId: string, body: { card_id: string; answer: string; text?: string }, pj?: string | null) =>
  jsonFetch<AiFixState>(
    `/api/ai/fix/${encodeURIComponent(fixId)}/answer`,
    { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) },
    pj,
  )

export const cancelAiFix = (fixId: string, pj?: string | null) =>
  jsonFetch<AiFixState>(`/api/ai/fix/${encodeURIComponent(fixId)}/cancel`, { method: 'POST' }, pj)

/* --- capabilities 的读取助手（前端只认后端返回的 Agent，不自己列名单）--- */

export const agentById = (
  caps: AiCapabilities | null,
  id: AiAgentId | null | undefined,
): AiAgentCaps | null => (id ? (caps?.agents.find((a) => a.id === id) ?? null) : null)

/** 可以派活的 Agent，顺序沿用后端 */
export const usableAgents = (caps: AiCapabilities | null): AiAgentCaps[] =>
  caps?.agents.filter((a) => a.usable) ?? []

/**
 * 显示名。回退顺序：当前 capabilities → 调用方给的快照 → id。
 *
 * **空串按「没有」处理**：`?? ` 会把 `''` 当成有效值，而这里防的正是
 * 「标签变成一片空白」——旧会话没存过 agentLabel 时它就是空串。
 */
export const agentDisplayName = (
  caps: AiCapabilities | null,
  id: AiAgentId | null | undefined,
  fallback?: string | null,
): string => agentById(caps, id)?.display_name || fallback || id || ''

/**
 * 这一刻实际该用哪个 Agent：首选仍可用就用它，否则落到第一个可用的。
 *
 * **不改用户的首选值**——首选那个只是暂时不可用（没登录 / 关掉了 / CLI 正在
 * 升级），恢复以后它还该是默认项。返回 null = 一个可用的都没有。
 */
export const effectiveAgent = (
  preferred: AiAgentId | null | undefined,
  caps: AiCapabilities | null,
): AiAgentId | null => {
  const list = usableAgents(caps)
  if (preferred && list.some((a) => a.id === preferred)) return preferred
  return list[0]?.id ?? null
}

/** 新增/更新一个第三方接口；api_key 留空 = 保留原值 */
export const saveAiEndpoint = (rec: {
  id?: string
  label: string
  agent: AiAgentId
  base_url: string
  api_key?: string
  models?: string[]
  default_model?: string | null
  wire_api?: 'responses'
}) =>
  jsonFetch<AiCapabilities>('/api/ai/endpoints', {
    method: 'PUT',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(rec),
  })

/** 「从服务商获取」型号：`id` 指向已存接口时缺的地址 / 密钥由后端补；永远 200，拿不到看 `reason` */
export const fetchAiEndpointModels = (rec: {
  id?: string
  base_url?: string
  api_key?: string
  refresh?: boolean
}) =>
  jsonFetch<AiModelsFetchResult>('/api/ai/endpoints/models', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(rec),
  })

/** 旧的不兼容 codex 接口一步迁移（按厂商：原地改 Responses，或改由 Claude Code 接入；保留密钥；不替用户切换执行器） */
export const migrateAiEndpoint = (id: string) =>
  jsonFetch<AiCapabilities>(`/api/ai/endpoints/${encodeURIComponent(id)}/migrate`, { method: 'POST' })

/** 账号登录：发起设备授权（同一厂商同时只有一个流程，重复点击拿回同一个） */
export const startAiOauth = (provider: string, region?: string) =>
  jsonFetch<AiOauthFlow>(`/api/ai/oauth/${encodeURIComponent(provider)}/start`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ region }),
  })

export const fetchAiOauthFlow = (flowId: string) =>
  jsonFetch<AiOauthFlow>(`/api/ai/oauth/flows/${encodeURIComponent(flowId)}`)

export const cancelAiOauthFlow = (flowId: string) =>
  jsonFetch<AiOauthFlow>(`/api/ai/oauth/flows/${encodeURIComponent(flowId)}/cancel`, { method: 'POST' })

/** 退出账号登录：只删这条记录的令牌 */
export const logoutAiEndpoint = (id: string) =>
  jsonFetch<AiCapabilities>(`/api/ai/endpoints/${encodeURIComponent(id)}/logout`, { method: 'POST' })

export const deleteAiEndpoint = (id: string) =>
  jsonFetch<AiCapabilities>(`/api/ai/endpoints/${encodeURIComponent(id)}`, { method: 'DELETE' })

/** 选中某个 Agent 当前使用的接口；id 传 '' = 回到 CLI 自带登录态 */
export const setAiEndpointActive = (agent: AiAgentId, id: string) =>
  jsonFetch<AiCapabilities>('/api/ai/endpoints/active', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ agent, id }),
  })

/** Windows 设置里的开关「转换时允许 AI 不受沙盒限制」；非 Windows 后端会 400 */
export const setConvertUnsandboxedWindows = (enabled: boolean) =>
  jsonFetch<{ convert_unsandboxed_windows: boolean }>('/api/ai/convert-unsandboxed', {
    method: 'PUT',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ enabled }),
  })

/** 设置里的开关「改图前先给我看修改方案」（`ai.change_plan.enabled`，默认开） */
/** 设置里的开关：提问的回答用结构块呈现（ADR 0245） */
export const setAnswerBlocksEnabled = (enabled: boolean) =>
  jsonFetch<{ answer_blocks_enabled: boolean }>('/api/ai/answer-blocks', {
    method: 'PUT',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ enabled }),
  })

export const setChangePlanEnabled = (enabled: boolean) =>
  jsonFetch<{ change_plan_enabled: boolean }>('/api/ai/change-plan', {
    method: 'PUT',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ enabled }),
  })

/** 「记住修好的做法」的一条（ADR 0197 第 3 层·在线；`engine/fixmemory.py`）。`fields` 按 `kind` 取用 */
export interface FixMemoryEntry {
  id: string
  shape: string
  kind: 'run_args' | 'launcher' | 'data_link' | 'execution'
  fields: {
    args?: string[]
    env?: { name: string; value?: string }[]
    text?: string
    asked?: string
    linked?: string
    mode?: string
  }
  script: string
  created: number
  last_used: number
  times: number
}

export interface FixMemoryState {
  enabled: boolean
  entries: FixMemoryEntry[]
}

export const fetchFixMemory = () => jsonFetch<FixMemoryState>('/api/ai/fix-memory')

export const setFixMemoryEnabled = (enabled: boolean) =>
  jsonFetch<FixMemoryState>('/api/ai/fix-memory', {
    method: 'PUT',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ enabled }),
  })

export const deleteFixMemory = (id?: string) =>
  jsonFetch<FixMemoryState>(id ? `/api/ai/fix-memory/${encodeURIComponent(id)}` : '/api/ai/fix-memory', {
    method: 'DELETE',
  })

// 画布和数据出图开关在同一次挂载里都会读能力。WebKit 会把两次 GET 一起送到
// 后端，冷启动时两边都起一轮 CLI。只合并这段同步代码里的普通读取，第一次
// 让出执行权就忘掉请求。设置变更后的读取和「重新检测」必须亲自问后端。
let capsRead: { still: () => boolean; request: Promise<AiCapabilities> } | undefined

export function fetchAiCapabilities(refresh = false): Promise<AiCapabilities> {
  if (refresh) {
    capsRead = undefined
    return jsonFetch<AiCapabilities>('/api/ai/capabilities?refresh=1')
  }
  if (capsRead?.still()) return capsRead.request
  const { still } = captureProjectEpoch()
  const request = jsonFetch<AiCapabilities>('/api/ai/capabilities')
  capsRead = { still, request }
  queueMicrotask(() => {
    if (capsRead?.request === request) capsRead = undefined
  })
  return request
}

/**
 * 通用 Agent 设置。两个字段都可选：
 *   * `enabled` —— Tavotto 用不用它（不卸载 CLI、不动 CLI 自己的配置）；
 *   * `path_override` —— 自定义可执行文件，`''` 表示恢复自动检测。
 * 后端验证不过时抛错，**原来的设置不会被覆盖**。
 */
export const patchAiAgent = (
  agent: AiAgentId,
  patch: { enabled?: boolean; path_override?: string },
) =>
  jsonFetch<AiCapabilities>(`/api/ai/agents/${encodeURIComponent(agent)}`, {
    method: 'PATCH',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(patch),
  })

/** 一键安装 CLI（后台 `npm install -g`）；包名由后端注册表决定，这里不传 */
export const startAiInstall = (agent: AiAgentId) =>
  jsonFetch<AiInstallState>(`/api/ai/agents/${encodeURIComponent(agent)}/install`, {
    method: 'POST',
  })

/** 「更新 Codex」：改用本机更新的那份（立即 done）或应用内装一份（回安装进度，之后轮询 `fetchAiInstallStatus`） */
export const startAiCliUpdate = (agent: AiAgentId) =>
  jsonFetch<AiInstallState>(`/api/ai/agents/${encodeURIComponent(agent)}/update`, {
    method: 'POST',
  })

export const fetchAiInstallStatus = (agent: AiAgentId) =>
  jsonFetch<AiInstallState>(`/api/ai/agents/${encodeURIComponent(agent)}/install`)

/** 官方登录按钮：只启动官方命令，Tavotto 不读不存任何登录凭据 */
export interface AiLoginStart {
  started: boolean
  /** background = 官方命令自己开浏览器；terminal = 在系统终端里交互 */
  mode: 'background' | 'terminal'
  already_running?: boolean
  /** 找不到终端：started=false，界面请用户自己运行 `command` */
  reason?: 'terminal_unavailable'
  command?: string
}

export const startAiLogin = (agent: AiAgentId) =>
  jsonFetch<AiLoginStart>(`/api/ai/agents/${encodeURIComponent(agent)}/login`, { method: 'POST' })

export interface AiLoginStatus {
  status: 'idle' | 'running'
  /** 官方命令打出来的授权地址（只含 state / PKCE，不是凭据）；浏览器没自动打开时给用户点 */
  auth_url?: string
}

export const fetchAiLoginStatus = (agent: AiAgentId) =>
  jsonFetch<AiLoginStatus>(`/api/ai/agents/${encodeURIComponent(agent)}/login`)

export interface AiHistoryEntry {
  id: string
  /** 发起它的请求 id（点发送时生成）；老记录 / 老前端发起的没有 */
  client_request_id?: string | null
  provider: AiAgentId
  model: string | null
  effort: string | null
  scope: string | null
  target: string | null
  script: string | null
  prompt: string
  diff: string
  changed: boolean
  /** 这一轮写过排版文件（脚本可以没动）；老后端没有 */
  layout_written?: boolean
  /** 脚本没动，但这一轮改了它的运行参数且没撤掉 */
  run_settings_written?: boolean
  /** 这一轮导出过的文件；老后端没有 */
  exports?: AiExport[]
  /** 经确认卡做成了的对外动作与写环境变量；没做成 / 老后端没有 */
  outward?: AiOutward[]
  status: string
  error: string | null
  started_ms: number
  ended_ms: number | null
  pinned: boolean
  revert_available: boolean
  /** 用户附了几张参考图（只有张数，图片不进历史；没附 / 老记录 = 空） */
  attachment_count?: number | null
  transcript: { kind: string; text: string }[]
}

/** 历史按项目存；`pj` 是历史视图打开那一刻的项目（#589），它的每一个动作都钉在这个项目上 */
export const fetchAiHistory = (
  opts: {
    q?: string
    status?: string
    pinned?: boolean
    limit?: number
    offset?: number
  },
  pj: string | null,
) => {
  const params = new URLSearchParams()
  if (opts.q) params.set('q', opts.q)
  if (opts.status) params.set('status', opts.status)
  if (opts.pinned) params.set('pinned', '1')
  params.set('limit', String(opts.limit ?? 20))
  params.set('offset', String(opts.offset ?? 0))
  return jsonFetch<{ total: number; sessions: AiHistoryEntry[]; truncated?: boolean }>(
    `/api/ai/history?${params}`,
    undefined,
    pj,
  )
}

/** 之前装在 MSIX 包私有区时的历史里，这个项目还有几条没带过来（#2282 补救 B）。非 Windows / 没有旧库都是 0 */
export const fetchAiHistoryLegacy = (pj: string | null) =>
  jsonFetch<{ missing: number }>('/api/ai/history/legacy', undefined, pj)

/** 用户点「找回」：把旧库里真实库没有的任务补回来。`outcome` 闭集 done / deferred / failed / not_eligible */
export const restoreAiHistoryLegacy = (pj: string | null) =>
  jsonFetch<{ outcome: 'done' | 'deferred' | 'failed' | 'not_eligible'; missing: number }>(
    '/api/ai/history/legacy/restore',
    { method: 'POST' },
    pj,
  )

export const deleteAiHistory = (sid: string, pj: string | null) =>
  jsonFetch<{ ok: boolean }>(
    `/api/ai/history/${encodeURIComponent(sid)}`,
    { method: 'DELETE' },
    pj,
  )

export const pinAiHistory = (sid: string, pinned: boolean, pj: string | null) =>
  jsonFetch<{ ok: boolean }>(
    `/api/ai/history/${encodeURIComponent(sid)}/pin`,
    {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ pinned }),
    },
    pj,
  )

export interface AiRunRequest {
  agent: AiAgentId
  /** 「连接 AI」视图下选中的连接 id（后端以它为准解析家族与接口）；旧后端 / 旧界面不带 */
  connection?: string
  id: string
  prompt: string
  gid?: string | null
  label?: string | null
  overrides?: unknown[]
  /** 发起时那张图的对象 id；内置助手的建议卡出给它 */
  panel?: string
  model?: string | null
  effort?: string | null
  scope?: string
  target?: string
  canvas?: string | null
  /** 项目按期刊检查时的期刊要求摘要（`lib/journalAi`）；后端写成提示词里的一句。没有 = 不带 */
  journal?: import('./journalAi').JournalAiContext
  /** 用户附的参考图：`uploadAiAttachment` 给的暂存 id（最多 4 个）；不附图时不带这个字段（请求逐字节不变） */
  attachments?: string[]
  /**
   * 点「发送」时生成的请求 id（UUID），与后端 `api_ai_run` 的 `client_request_id` 同名同义：
   * 同 (项目, id) 再 POST 后端返回既有会话、不再 spawn。重发「同一条」必须带同一个 id；
   * 用户有意的新任务（含明确失败后的重试）换新 id。
   */
  client_request_id?: string
}

/** 发送请求的等待上限：超时 = 「已发出、未收到确认」，不是失败（后端可能已经接受了） */
export const AI_RUN_TIMEOUT_MS = 30_000

/** 改图助手的确认卡（ADR 0248 §五）。`private`（变量值）只回给发起任务的页面 */
export interface AiConfirmCard {
  id: string
  session: string
  kind: 'share' | 'update' | 'reply' | 'env'
  view: { title?: string; author?: string; body?: string; names?: string[] }
  private?: Record<string, string>
  figure?: { object_id: string; panel_id: string }
  preview: boolean
  needs_preview: boolean
}

const confirmPath = (sid: string, tail = '') => `/api/ai/confirm/${encodeURIComponent(sid)}${tail}`
const confirmPost = (body: unknown): RequestInit => ({
  method: 'POST',
  headers: { 'Content-Type': 'application/json' },
  body: JSON.stringify(body),
})

export const fetchAiConfirm = (sid: string, pj: string | null) =>
  jsonFetch<{ card: AiConfirmCard | null }>(confirmPath(sid), undefined, pj)
export const renderAiConfirm = (sid: string, pj: string | null, body: { card_id: string; render: unknown; line: string }) =>
  jsonFetch<{ ok: boolean }>(confirmPath(sid, '/render'), confirmPost(body), pj)
export const answerAiConfirm = (
  sid: string,
  pj: string | null,
  body: { card_id: string; answer: 'yes' | 'no'; render?: unknown },
) => jsonFetch<{ ok: boolean; outcome?: string }>(confirmPath(sid, '/answer'), confirmPost(body), pj)
export const aiConfirmPreviewUrl = (sid: string, cardId: string, pj: string | null) =>
  apiUrlFor(confirmPath(sid, `/preview?card=${encodeURIComponent(cardId)}`), pj)

/**
 * `pj`：会话**所属**的项目（#589）。发起、撤销、中止都钉在它上面，不跟着「此刻认领的项目」走——
 * 切项目之后还能摸到的旧会话按钮，请求也绝不发往新项目。
 *
 * 带 `AbortController` 超时：超时与网络错误一样抛**非 `ApiError`**——调用方据此区分「后端明确拒绝了」
 * （`ApiError`，一定没执行）与「不知道后端收到没有」（其余，不得静默重发，见 `aiStore.start`）。
 */
export const aiRun = (req: AiRunRequest, pj: string | null, timeoutMs: number = AI_RUN_TIMEOUT_MS) => {
  const ctl = new AbortController()
  const timer = setTimeout(() => ctl.abort(), timeoutMs)
  return jsonFetch<{ session: string; script: string; deduped?: boolean }>(
    '/api/ai/run',
    {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(req),
      signal: ctl.signal,
    },
    pj,
  ).finally(() => clearTimeout(timer))
}

/** 暂存一个用户附的文件（请求体就是文件字节，`name` 是原文件名，ADR 0175）；图片前端先缩到 ≤ 4 MiB 再传 */
export const uploadAiAttachment = (blob: Blob, name: string, pj: string | null) =>
  jsonFetch<{ id: string; kind: 'image' | 'file'; mime: string | null; bytes: number; width: number | null; height: number | null; name: string }>(
    `/api/ai/attachments?name=${encodeURIComponent(name)}`,
    { method: 'POST', headers: { 'Content-Type': blob.type || 'application/octet-stream' }, body: blob },
    pj,
  )

/** 用户把附的文件去掉：删后端的暂存。尽力而为（失败也不影响用户；暂存一小时后自己清） */
export const discardAiAttachment = (id: string, pj: string | null) =>
  jsonFetch<{ ok: boolean }>(`/api/ai/attachments/${encodeURIComponent(id)}`, { method: 'DELETE' }, pj)

/** 后端按请求 id 登记的会话摘要（`GET /api/ai/requests/<id>`） */
export interface AiRequestStatus {
  session: string
  status: string
  changed: boolean
  script: string
}

/**
 * 「这条请求后端到底接受了没有」。404 + `ai_request_not_found` 是**明确结论**（后端没登记过）；
 * 其余失败（网络、老后端没这个端点、5xx）都不是结论——调用方不得把它们当「没发过」。
 */
export const fetchAiRequest = (requestId: string, pj: string | null) =>
  jsonFetch<AiRequestStatus>(`/api/ai/requests/${encodeURIComponent(requestId)}`, undefined, pj)

export const AI_REQUEST_NOT_FOUND = 'ai_request_not_found'

/* ------------------- 助手草稿与待确认账本（ADR 0132：存后端，不存浏览器） ------------------- */

export interface AiDraftDoc {
  draft: { text: string; revision: number; updated_ms: number; stamp: number } | null
  /** 这一行（含墓碑）的写入戳：读到就抬高本页的戳下限 */
  stamp?: number
  /** 未落定的提交（按 rid 一条，由老到新） */
  pendings: { rid: string; text: string; sent: unknown; created_ms: number }[]
}

const JSON_HEADERS = { 'Content-Type': 'application/json' }

export const fetchAiDraft = (file: string, pj: string | null, signal?: AbortSignal) =>
  jsonFetch<AiDraftDoc>(`/api/ai/drafts?file=${encodeURIComponent(file)}`, signal ? { signal } : undefined, pj)

/**
 * 全文覆盖（最后写入为准）；空文本 = 删。`keepalive`：页面正在关 / 刷新（pagehide）时用，浏览器会在
 * 页面销毁后继续把这个请求发完（正文有 64 KB 的 keepalive 上限，草稿 ≤ 20 KB 够用）。
 */
export const putAiDraft = (file: string, text: string, pj: string | null, keepalive = false, stamp?: number) =>
  jsonFetch<{ revision: number; stamp: number; stale?: boolean; text_hash?: string }>(
    '/api/ai/drafts',
    { method: 'PUT', headers: JSON_HEADERS, body: JSON.stringify({ file, text, stamp }), keepalive },
    pj,
  )

/** 条件删除：只有后端的文本仍等于 `ifText` 才删（不删另一个标签页的新稿） */
export const deleteAiDraftIf = (file: string, ifText: string, pj: string | null) =>
  jsonFetch<{ deleted: boolean }>(
    '/api/ai/drafts',
    { method: 'DELETE', headers: JSON_HEADERS, body: JSON.stringify({ file, if_text: ifText }) },
    pj,
  )

export const putAiPending = (
  rid: string,
  file: string,
  text: string,
  sent: unknown,
  pj: string | null,
  script: string | null = null,
  draftStamp: number | null = null,
  supersedes: string[] = [],
) =>
  jsonFetch<{ ok: boolean }>(
    `/api/ai/drafts/pending/${encodeURIComponent(rid)}`,
    {
      method: 'PUT',
      headers: JSON_HEADERS,
      // `supersedes`：放弃的旧等待，后端在写这条的同一个事务里删它们（客户端不单方面 DELETE）
      body: JSON.stringify({ file, text, sent, script, draft_stamp: draftStamp, ...(supersedes.length ? { supersedes } : {}) }),
    },
    pj,
  )

/** 本项目全部未落定的提交（跨面板，带 script）：发起它的面板已不在时也找得回来 */
export const fetchAiPendings = (pj: string | null, signal?: AbortSignal) =>
  jsonFetch<{
    pendings: { file: string; rid: string; text: string; sent: unknown; script: string | null; created_ms: number }[]
  }>('/api/ai/drafts/pending', signal ? { signal } : undefined, pj)

/** 请求已被接受：清这条账本；草稿文本仍等于提交时的原文才一并删（后端一个事务里判与删） */
export const acceptAiPending = (rid: string, file: string, pj: string | null) =>
  jsonFetch<{ cleared: boolean; draft_deleted: boolean }>(
    `/api/ai/drafts/pending/${encodeURIComponent(rid)}/accept`,
    { method: 'POST', headers: JSON_HEADERS, body: JSON.stringify({ file }) },
    pj,
  )

/**
 * 改图任务的结局（TAF，ADR 0138）。**与 `status` 分开记**：`status: 'done'` + `outcome: 'partial' | 'failed'`
 * 是「脚本确实改了，但核对没通过」。前端只翻译这里的值，不判断检查本身。
 * 老后端 / `ai.taf.enabled` 关着时整个字段都没有（`undefined`），界面照旧逻辑。
 */
export type AiOutward = 'review_shared' | 'review_updated' | 'reply_sent' | 'env_set'

/** 改图助手一次整页导出的事实（后端给，不靠模型的回话） */
export interface AiExport {
  dir: string
  files: string[]
  /** 要了但没成功的格式 */
  failed: string[]
  /** 导出前检查的问题类数 */
  errors: number
  warnings: number
  not_verifiable: number
}

export interface AiTaskSummary {
  task_type: string
  outcome: 'completed' | 'partial' | 'needs_input' | 'failed' | 'cancelled' | 'interrupted' | null
  /** 没满足的检查（技术 id + 稳定原因码）；界面只在详情里列 id */
  unmet?: { constraint_id: string; reason_code: string; detail?: string; data?: ConvertDependencyCard }[]
  explain?: { message_key: string; params: Record<string, unknown> }
  /** 进行中的阶段：只在 Agent 正在自动修正上一版时为 `correcting`（有界修正，Phase 4）；终态没有 */
  phase?: 'correcting' | null
  /** 转换进行中的活动（后端闭集）：`writing_long` = 事件流静默已久、模型在生成较长的文件；事件一来后端就不再给。其它任务没有 */
  activity?: 'writing_long' | null
  /**
   * 转换进行中走到哪一步（后端 `ai_bridge._convert_stage`，闭集；用户 2026-11-25）：校验阶段 = verify，否则新脚本已有内容 = write、
   * 还没有 = read；`round` = 1 + 已自动修正的次数。只有进行中的转换会话有；老后端没有
   */
  stage?: { step: 'read' | 'write' | 'verify'; round: number } | null
  /** 这一轮助手写过项目里的排版文件（脚本可以一行没动）；没有写过时没有这个键 */
  layout_written?: boolean
  /** 脚本没动，但这一轮改了它的运行参数且没撤掉 */
  run_settings_written?: boolean
  /** 这一轮导出过的文件；老后端没有 */
  exports?: AiExport[]
  /** 经确认卡做成了的对外动作与写环境变量；没做成 / 老后端没有 */
  outward?: AiOutward[]
  /** 收尾时：自动修正了几轮（0 = 一次就过了检查）；老后端没有 */
  corrections?: number
  /** 收尾时的跟进建议（后端闭集；老后端 / 没有可建议的时候没有这个字段）。只在改图任务成功时才可能有 */
  suggestions?: AiTaskSuggestion[]
  /**
   * 改图任务里“数据没动、只是显式 label 变了”的元素（ADR 0083 §五）：只有身份摘要，没有 label 原文。前端据此把画布上
   * 已有的编辑改写到新身份（`store/aiRenameRebind`）；没有改名（或老后端）时没有这个键。
   */
  renamed?: IdentityRename[]
  /** 数据出图（`data_to_figure`）：新建的脚本（项目相对路径）；没写回（needs_input / failed）时没有 */
  script?: string
  /** 数据出图 needs_input：后端给的中性默认映射（x / y 列名），用来举例，不当结论 */
  preview?: AiDataFigurePreview
}

/**
 * 改图任务的跟进建议：`legend_label` = 刚才没改的曲线（`gid`，在图 `stem` 里）的 `label` 同时是图例里（`legend_gid` 那一项）显示的文字；
 * `to` 是 Agent 试过的新文字、`from` 是现在的原文。形状是闭集，只含这两段已经画在图上的文字。
 */
export interface AiTaskSuggestion {
  kind: 'legend_label'
  stem: string
  /** 曲线（label 的主人）的 gid */
  gid: string
  /** 图例里绑定这条曲线、显示原文的那一项的 gid：按钮写它的 `text`（写曲线 `label` 不会动图例） */
  legend_gid: string
  from: string
  to: string
}

/** 数据出图的默认映射预览（`ai_data_figure.NeedsInput.preview.to_dict()`）；只读展示 */
export interface AiDataFigurePreview {
  x?: string
  y?: string[]
  [k: string]: unknown
}

/** 项目内一份可选的 CSV 数据文件（`GET /api/ai/data-files`） */
export interface AiDataFile {
  /** 项目相对 POSIX 路径 */
  path: string
  size: number
}

/** `POST /api/ai/data-figure` 的回应：`task` 是任务结局（同 `ai.done` 里的 task） */
export interface AiDataFigureResult {
  task: {
    task_id?: string | null
    outcome: AiTaskSummary['outcome']
    verification?: { unmet?: { constraint_id: string; reason_code: string }[]; [k: string]: unknown }
    error?: string | null
    deduped?: boolean
    /** 去重分支回的快照：原任务还在处理中是 false（此时 `outcome` 为 null、`task_id` 可为 null、没有 `script`） */
    final?: boolean | null
    [k: string]: unknown
  }
  script?: string
  stem?: string
  summary?: Record<string, unknown>
  preview?: AiDataFigurePreview
}

/** 项目内的 CSV 列表（只读；开关关着 404 `taf_disabled`）。`pj`：发起那一刻的项目，钉住不跟着此刻的项目走 */
export const aiDataFiles = (pj?: string | null) =>
  jsonFetch<{ files: AiDataFile[]; truncated: boolean }>('/api/ai/data-files', undefined, pj)

/** 从数据出图：同步回任务结局。数据问题 400 + 稳定 code（`ApiError.body.code`），文案走 `backendErrorMsg` */
export const aiDataFigure = (
  body: { data: string; instruction: string; client_request_id?: string },
  pj?: string | null,
) =>
  jsonFetch<AiDataFigureResult>(
    '/api/ai/data-figure',
    { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) },
    pj,
  )

/* ---------------- 数据出图 v2（ADR 0178）：数据清单 / 概览 / 出备选 / 提交 ---------------- */

/** 文本表读得怎么样：`ok` 认得准、`unsure` 能读但哪一行是列名拿不准、`unreadable` 读不了（`code` 稳定码） */
export interface AiDataTable {
  status: 'ok' | 'unsure' | 'unreadable'
  code: string | null
  delimiter: 'comma' | 'tab' | 'semicolon' | 'space' | null
  /** 「每列的名字」所在的物理行号（1 起；`unsure` 时是猜的） */
  header_row: number | null
  columns: number | null
  rows: number | null
  /** 只有 `unsure` 带：文件前若干行原文 */
  preview?: { line: number; text: string }[]
  /** 大表标记（读过之后才有；没读过的靠文件大小判断） */
  large?: boolean
  /** 整份读不成是因为里面放着几块数据：有几块可挑；其余没有这一项 */
  blocks?: number
}

/** XLSX 的一张工作表；行列数 / status / code 全是 null = 没读（超出读取预算），不是读不了 */
export interface AiDataSheet {
  name: string
  hidden: boolean
  rows: number | null
  columns: number | null
  status: 'ok' | 'unreadable' | null
  code: string | null
  /** 读不成是因为里面放着几块数据：有几块可挑；其余没有这一项 */
  blocks?: number
  /** 认不出表头、也没有可挑的块：可以由用户框选一块 */
  selectable?: boolean
}

/** 工作表里可挑的一块（后端 `ai_data_layout.data_blocks`） */
export interface AiDataBlock {
  region: string
  title: string | null
  rows: number
  /** 列名（很多列时只有前几十个） */
  columns: string[]
  /** 实际列数 */
  width: number
}

/** `GET /api/ai/data-files?formats=all` 的一项。`table: null` = 超出读取预算没读；`sheets: null` = 整本没读 / 读不开 */
export interface AiDataFileEntry {
  path: string
  size: number
  table?: AiDataTable | null
  sheets?: AiDataSheet[] | null
}

/** 「读懂数据」用哪个 AI（`/api/ai/data-understanding` 与 `/api/ai/data-files` 共用的对象）：`on` 会用 / `off` 用户关了 / `none` 没有任何可用的 AI / `unavailable` 用户指定的那个此刻用不了（后端不会换别家） */
export interface AiDataUnderstandingChoice {
  state: 'on' | 'off' | 'none' | 'unavailable'
  mode: 'auto' | 'off' | 'connection'
  /** 此刻实际会用的连接 id */
  connection: string | null
  /** 用户指定的连接 id（只在 `mode === 'connection'` 时有；`unavailable` 时它可能已不在 `options` 里） */
  chosen?: string
  options: { id: string; label: string; logo: string; vendor: string; kind: 'hosted' | 'key' | 'subscription'; model: string }[]
  /** 子开关 `ai.data_figure.prepare`（「让 AI 整理数据」）此刻是否开着；只是这一个开关的值，不含总开关与连接条件。旧后端没有这个字段 */
  prepare?: boolean
  /** 此刻有没有「让 AI 整理数据」能用的连接（Key / 账号登录 / 内置 AI / 用户在 AI 菜单里指定的订阅命令行）。后端判断，界面不另写规则；旧后端没有这个字段 */
  prepare_connection?: boolean
  /** 整理会用的连接种类：`hosted` = 内置 AI（Tavotto Agent），`cli` = 订阅登录（Codex / Claude Code），`key` = 自己的 Key / 账号登录，`null` = 没有；隐私说明据此选句。旧后端没有这个字段 */
  prepare_connection_kind?: 'hosted' | 'cli' | 'key' | null
}

/** 项目关联的外部数据文件夹（ADR 0178 修订 2026-12-10）：`valid=false` = 记着、但此刻找不到；`name` 只是文件夹名。关联文件夹里的文件在清单里以 `@data/` 开头 */
export interface DataLinkStatus {
  linked: boolean
  valid: boolean
  name: string | null
  path: string | null
}

/** 清单里关联文件夹里的文件的路径前缀（与后端 `datalink.MOUNT` 同一个字面量） */
export const DATA_LINK_MOUNT = '@data'
export const isLinkedDataPath = (path: string): boolean => path === DATA_LINK_MOUNT || path.startsWith(`${DATA_LINK_MOUNT}/`)

export const aiDataFilesAll = (pj?: string | null) =>
  jsonFetch<{ files: AiDataFileEntry[]; truncated: boolean; link?: DataLinkStatus; understanding_available?: boolean; understanding?: AiDataUnderstandingChoice }>('/api/ai/data-files?formats=all', undefined, pj)

/** 关联（或更换）外部数据文件夹：路径来自界面的选文件夹对话框；只写项目自己的 `tavottofile/`，关联文件夹只读 */
export const aiDataLinkSet = (path: string, pj?: string | null) =>
  jsonFetch<DataLinkStatus>('/api/ai/data-link', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ path }) }, pj)

/** 断开：只删记录，关联文件夹里的东西一概不碰 */
export const aiDataLinkDelete = (pj?: string | null) => jsonFetch<DataLinkStatus>('/api/ai/data-link', { method: 'DELETE' }, pj)

/** 轻量、只读：只回「读懂数据」的选择与可选的 AI，可反复调（不联网、不探测） */
export const aiDataChoiceGet = (pj?: string | null) =>
  jsonFetch<{ understanding: AiDataUnderstandingChoice }>('/api/ai/data-understanding', undefined, pj)

/** 设置：`auto` / `off` / 指定某个连接（id 不在此刻的可选清单里回 400 `understanding_connection_unavailable`）；或 `{ prepare }` = 「让 AI 整理数据」的子开关 */
export const aiDataChoiceSet = (body: { mode: 'auto' | 'off' } | { mode: 'connection'; connection: string } | { prepare: boolean }, pj?: string | null) =>
  jsonFetch<{ understanding: AiDataUnderstandingChoice }>(
    '/api/ai/data-understanding',
    { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) },
    pj,
  )

export interface AiDataOverview {
  path: string
  sheet: string | null
  status: 'ok' | 'unsure' | 'unreadable'
  code: string | null
  delimiter: AiDataTable['delimiter']
  header_row: number | null
  rows: number | null
  columns: number | null
  layout: string | null
  fields: {
    name: string
    kind: 'numeric' | 'date' | 'text' | 'mixed'
    numeric: number
    text: number
    empty: number
    nan: number
    id_like: boolean
  }[]
  preview_rows: { line: number; cells: string[] }[]
  /** 附着在测量值上下、读表时去掉的汇总行（均值 / 标准误 / 样本量……）；行号不知道时为 0；没有就没有这一项 */
  stat_rows?: { name: string; line: number }[]
  /** 预览是分类汇总时的原始表格尺寸 */
  frequency?: { rows: number; columns: number; region?: string }
  /** 大表（流式读 + 缩减）；小表没有这一项 */
  large?: boolean
  truncated: boolean
  lead_lines: { line: number; text: string }[]
  raw_lines: { line: number; text: string }[]
  /** 工作表里放着几块数据（整张读不成，或读得成、其实并排几张表）：可挑的几块；其余没有这一项 */
  blocks?: AiDataBlock[]
  /** 工作表认不出表头、又没有可挑的块（或框选的一块读不成）：整张表原样的格子，给用户框选；整行为空的不在里面 */
  grid?: AiDataGridRow[]
}

export interface AiDataGridRow {
  /** 工作表行号（1 起） */
  line: number
  cells: string[]
}

/** 一个数据文件（或 XLSX 的一张表）的概览；读不了不是 HTTP 错误（200 + `status: "unreadable"`） */
export const aiDataOverview = (
  q: { path: string; sheet?: string | null; headerRow?: number | null; region?: string | null },
  pj?: string | null,
  signal?: AbortSignal,
  requestId?: string,
) => {
  const qs = new URLSearchParams({ path: q.path })
  if (requestId) qs.set('request_id', requestId)
  if (q.sheet) qs.set('sheet', q.sheet)
  if (q.region) qs.set('region', q.region)
  if (q.headerRow != null) qs.set('header_row', String(q.headerRow))
  return jsonFetch<AiDataOverview>(`/api/ai/data-overview?${qs}`, signal ? { signal } : undefined, pj)
}

/** 大表读表 / 出候选的真实进度（`GET /api/ai/data-progress/<请求号>`）：`none` = 还没开始 / 小表 / 不认识；`fraction` 为 null = 说不出比例（indeterminate） */
export interface AiDataProgress {
  state: 'none' | 'running' | 'done' | 'cancelled' | 'failed'
  kind?: 'overview' | 'propose' | 'thumbnail' | 'commit'
  fraction?: number | null
  indeterminate?: boolean
  /** 只有进行中的概览 / 出备选为真；缩略图与提交不可取消 */
  cancellable?: boolean
  elapsed_s?: number
  /** 取消端点专有：这次是否真的把一个进行中的请求标成了取消 */
  cancelled?: boolean
}
export const aiDataProgress = (rid: string, pj?: string | null) => jsonFetch<AiDataProgress>(`/api/ai/data-progress/${encodeURIComponent(rid)}`, undefined, pj)
/** 取消（协作式、幂等）：原请求随后回 409 `propose_cancelled`；赛跑时以原请求的响应为准 */
export const aiDataProgressCancel = (rid: string, pj?: string | null) =>
  jsonFetch<AiDataProgress>(`/api/ai/data-progress/${encodeURIComponent(rid)}/cancel`, { method: 'POST' }, pj)

/** 提问里一个选项：`code` + `params` 给文案，`answer` 原样并进下一次 propose 的 `answers` */
export interface AiDataOption {
  code: string
  params: Record<string, string | number>
  answer: Record<string, unknown>
  free_text?: boolean
}

export interface AiDataMixedColumn {
  column: string
  non_numeric: number
  rows: number
  preview: { row: number; text: string; others: Record<string, string>; extract: number | null }[]
  more: number
  options: AiDataOption[]
}

/** 备选是按哪一种理解画的（后端 `Reading`）：每列是一组 / 第一列是结果 / 换回规则默认 */
export type AiDataReading = { code: 'groups'; answers: { wide: 'groups' } } | { code: 'first_result'; answers: { y: string } } | { code: 'columns'; answers: { sem?: 'measure' } } | { code: 'sem_error'; answers: { sem: 'error' } }

export interface AiDataProposeItem {
  id: string
  title_code: string
  why_code: string
  recommended: boolean
  /** 这张图的配方（族 / 横纵轴 / 分组 / 分面 / 个体 / 各层）：后端总是给；界面只拿它判「刷新后是不是同一张图」（`sameDrawing`），不解读里面的字段 */
  values?: Record<string, unknown>
  coverage?: Record<string, unknown>
  unplotted: { count: number; code: string | null }
  /** 大表（超过 5 MiB / 10 万行的文本表）才有：整表 `rows` 行，这张图实际画的是缩减后的 `kept` 行；小表没有这一项 */
  reduced?: { rows: number; kept: number }
  /** 服务端给的相对路径；加项目标识要经 `aiDataThumbnailUrl` */
  thumbnail_url: string
  /** 懒模式 `pending`（缩略图在取图时才画）；旧模式 `ready` */
  thumbnail_status?: 'pending' | 'ready'
  /** 合画且文件里原本有分组列、文件内有多个取值时，候选成对出现（同一个 `title_code` / `why_code`）：`split` = 再按那一列分开，`by_file` = 只按文件比较；单份响应和没有这种列的合画没有这个键。`column` 是用户数据里的列名：只做文本渲染 */
  variant?: { kind: 'split'; column: string } | { kind: 'by_file' } | null
  /** 横轴 / 纵轴是规则猜的时，按另一种理解画的那一张：点它 = 换成 `answers` 重新出图（`columns` 是换回规则默认）；其余没有这一项 */
  reading?: AiDataReading | null
  /** 几个指标分开画时这一张画的是哪个指标（同一个 `title_code`，靠它分开）；其余没有这个键。表头文字、误差来源或编号范围，只按原文显示 */
  quantity?: string
  /** 这张图是按什么数出来的（「依据」那句话的素材）：表里的行数、画进去的行数、组数、每组观测数范围、不同横轴取值个数；大表 / 把列当分组时没有这一项 */
  facts?: AiDataFacts
  /** 多个 y 的趋势图每条线各自的数（有它时没有 `facts`；单个 y / 大表 / 把列当分组时没有这一项）；旧响应没有 */
  series_facts?: AiDataSeriesFacts
  /** 这张图有误差线 / 误差带时才有：画的是哪一种 */
  error?: AiDataErrorKind
  /** 误差线从哪来：`column` = 表里现成的误差列（`error_column` 是列名），`computed` = 用重复值算的 */
  error_source?: 'column' | 'computed'
  /** 取自表里现成的列时，那一列的名字（用户数据：只当文本渲染） */
  error_column?: string
  /** 与正偏差 error_column 配对的负偏差列，两者都来自原表 */
  error_lower_column?: string
  /** 多个 y、各配各的现成误差列时的逐列事实（这时没有 `error_column` / `error_stated`；顶层 `error` 只在各列种类一致时才有）；单个 y 没有这个键 */
  error_columns?: { y: string; column: string; kind: AiDataErrorKind; stated: boolean }[]
  /** 误差线的种类是列名自己说明的（如列名叫 sd） */
  error_stated?: boolean
  /** 柱上叠了每个原始点（照参考图来画才会有） */
  bar_points?: boolean
  /** 算出来的误差线 / 带里因为只有 1 个值而没有误差线的位置标签（最多 50 个；没有就没有这个键） */
  error_missing_for?: string[]
  /** 比较几组的图才有：能标显著性的位置，与此刻标上了几处 */
  signif?: AiDataSignif
  /** 拟合线（有才有；界面暂不用） */
  fits?: unknown[]
  /** 相对当前看图目的，为什么这张不是推荐（只给非推荐的、且有适用理由的）；`guidance` 是引用的准则编号，界面不显示 */
  why_not?: { code: AiDataWhyNotCode; guidance: string[]; tier: string }
}

export type AiDataPurposeCode = 'compare_groups' | 'trend' | 'relationship' | 'distribution'
export type AiDataWhyNotCode = 'summary_hides_spread' | 'line_needs_order' | 'order_prefers_line' | 'answers_other_purpose'

/** 这批候选是按什么看图目的排的：`user` = 用户点的、`data` = 从数据推出的假设（界面不区分）；`options` 至少两个才给，否则是空数组 */
export interface AiDataPurpose {
  code: AiDataPurposeCode | null
  source: 'user' | 'data'
  options: AiDataPurposeCode[]
}

/** `unknown` = 现成的误差列没说明是哪一种（只出现在 `points_err` / `line_err`） */
export type AiDataErrorKind = 'sd' | 'sem' | 'ci95' | 'unknown'

export interface AiDataFacts {
  rows: number
  drawn: number
  groups: number | null
  n_min: number | null
  n_max: number | null
  x_values: number | null
  /** 没画的行里因缺值没画的行数 / 因那一格不是数没画的行数（两者之和 = `unplotted.count`）；旧响应没有 */
  skipped_missing?: number
  skipped_other?: number
  /** 重复测量的汇总图：均值与误差按哪一列的几个个体算；别的图没有 */
  units?: number
  unit_column?: string
  /** 各种被测物分格显示。组数、样本数、面板数分开报，未用于组间比较的位置列也要说明。 */
  analytes?: {
    id_column: string
    samples: number
    factor: string
    groups: number
    panel: string
    panels: number
    shared_y: boolean
    unused_position: string | null
  }
}

/** 多个 y 的趋势图每条线各自按什么数画的（`series_facts`）：`rows_any` = 至少一条线有值的行数，`rows_all` = 每条线都有值的行数；`series` 与配方的 y 同序，
 *  `err_drawn` / `err_missing` 只有配了现成误差列才有（有中心值且误差可画 / 有中心值但缺误差的个数） */
export interface AiDataSeriesFacts {
  rows: number
  eligible_rows: number
  rows_any: number
  rows_all: number
  skipped_missing?: number
  skipped_other?: number
  series: { y: string; n: number; x_values: number; err_drawn?: number; err_missing?: number }[]
  units?: number
  unit_column?: string
}

/** 分组列的水平很多时的说明（`group_levels`，ADR 0178 修订 2026-12-03）：`subset` = 按子集画（默认峰值最高的前 8 个，用户可改选）；`rejected` = 点名的分组列没法按分组也没法按子集画。
 *  `basis` 是码 + 参数，句子由界面按 `ai:dataFigureV2.groupLevels.<code>` 翻译（后端不写自然语言） */
export interface AiDataGroupLevel {
  name: string
  rows: number
  /** 该水平在 y 上的最大有限值；没有任何有限值 = null */
  peak: number | null
  /** 名字不合格（过长 / 含控制字符）= false：显示出来，但不能选 */
  selectable: boolean
}
export interface AiDataGroupLevelsSubset {
  column: string
  status: 'subset'
  /** `default` = 峰值最高的前几个；`chosen` = 用户选的（`basis.code` 为 `group_subset_chosen`）；`unselected` = 缺省要画的几个水平各用各的单位，先请用户选
   *  （`keep` 为空、`basis.code` 为 `group_subset_unselected`，响应是 `nothing` + `group_units_differ`） */
  mode: 'default' | 'chosen' | 'unselected'
  total: number
  shown: number
  max_shown: number
  /** 横向排序点图（ADR 0178 修订 2026-12-05）：被选的是「每行一个名字」的类别横轴（不是分组列），缺省画数值最高的 `default_shown` 个、最多 `max_shown`（30）个；
   *  分组子集没有这两项（缺省个数就是 `max_shown`） */
  rank?: true
  default_shown?: number
  truncated: boolean
  /** 这次画的水平（按缺省顺序） */
  keep: string[]
  /** 全部水平，按缺省顺序（峰值降序 → 行数降序 → 名字） */
  levels: AiDataGroupLevel[]
  basis: { code: string; params: Record<string, string | number | null> }
}
export interface AiDataGroupLevelsRejected {
  column: string
  status: 'rejected'
  reason: 'too_many_levels' | 'one_row_per_level' | 'large_table' | 'merged_tables' | 'no_values'
  /** 水平数（实测：是一个数，不是清单；大表上是下限 13 且 `levels_exact` 为 false） */
  levels: number | null
  levels_exact?: boolean
  max: number
  basis: { code: string; params: Record<string, string | number | null> }
}
export type AiDataGroupLevels = AiDataGroupLevelsSubset | AiDataGroupLevelsRejected

/** 右栏「数据排布」（外部评审 P7，ADR 0178 修订 2026-12-13）：只由用户点选，不自动生效 */
export type AiDataWide = 'groups' | 'xy_pairs'

/** 懒模式（`render: "lazy"`）响应里说清这次用了什么：列角色与每个角色可换成的列 */
export interface AiDataRoles {
  x: string | null
  y: string[]
  group: string | null
  facet: string | null
  unit: string | null
  /** 真 = 「把列当分组」（宽表每列一个条件 / 一次重复）：`y` 是被当分组的那几列，`x` / `group` 为 null；后端没给 = 不是 */
  stack?: boolean
  /** 有序横轴凭什么定下的码（后端 `X_BASIS`）；没有有序横轴 / 说不出依据 = 没有。点名一律 `picked_user`（界面再按自己记的 AI 套用改成 `picked_ai`） */
  x_basis?: string
  /** 几列被认成重复测量（`Control_1..3`）、合并画成均值 ± 误差时才有：`[[条件名, [列名…]], …]`；用户点「分别绘制各列」= `answers.replicates: 'off'` */
  replicates?: { groups: [string, string[]][] }
  /** 横轴按倍数取值（剂量、稀释倍数）时才有：趋势图此刻用的刻度；`linear` = 用户点了「改用线性刻度」（`answers.x_scale`） */
  x_scale?: 'log' | 'linear'
  /** 纵轴刻度（`answers.y_scale`；模型在 `finish(plot.y_scale)` 里建议对数、或用户在依据行上改过）：趋势图此刻用的刻度；画出来的纵轴含 0 / 负数时回 `linear` 并带 `y_scale_note: 'nonpositive'` */
  y_scale?: 'log' | 'linear'
  y_scale_note?: 'nonpositive'
  /** 备选一张画一列、排不下时：已画几列、共几个数值列 */
  columns_left?: { shown: number; total: number }
  /** 平面分布图（`values.color`）：每个位置的数值量所在的列；`x` / `y[0]` 是两个位置坐标。不是场图 = 没有 */
  color?: string | null
  /** 真 = 此刻这套角色是平面分布图的：右栏多一行「颜色」 */
  field?: boolean
  /** 右栏「数据排布」此刻能选的（`groups` 每列是一组 / `xy_pairs` 每两列是一组 x / y）；都不能选 = 没有 */
  wide_options?: AiDataWide[]
  /** 用户点了且生效的那一种（`answers.wide`）；没点 / 形状不成立 = 没有 */
  wide?: AiDataWide
  /** 每两列是一组 x / y 时每一对的 `[横轴列, 纵轴列]` */
  pairs?: [string, string][]
  options: { x?: string[]; y?: string[]; group?: string[]; color?: string[] }
}

/** 后端按规范实际用的图幅与字号（`figure_style`） */
export interface AiDataFigureStyle {
  width_single_mm: number
  width_double_mm: number
  font_pt: number
  /** 后端接受的字号范围（可能缺：期刊没规定那一端） */
  font_min_pt?: number
  font_max_pt?: number
}

/** 懒模式响应里的公共部分（`candidates` 与 `nothing` 都有） */
export interface AiDataLazyInfo {
  render?: 'lazy'
  /** 看图目的：只在这批有候选且有第一名所属的族时才有 */
  purpose?: AiDataPurpose
  table?: string
  sheet?: string | null
  /** 这次读的数据文件原始字节的 sha256（单份；合画没有；旧后端没有）：图的来历据它判「数据变没变」 */
  data_sha256?: string
  /** 文本表是实际用的物理行号，XLSX 为 null */
  header_row?: number | null
  /** 照参考图来画（请求带了 `answers.look` 才有）：首选是不是同一种图、哪几处没做到 */
  look?: AiDataLookResult
  /** 合画：每份文件一项（后端合同 `sources`）：显示名 `label`（文件名去扩展名）与各自实际用的表头行 / 单位行 */
  sources?: { path: string; sheet: string | null; label: string; header_row: number | null; units_row: boolean }[]
  /** 真 = 表头后紧跟的单位行（`header_row + 1` 那一行）不是数据、已被切掉；缺失按 false */
  units_row?: boolean
  roles?: AiDataRoles | null
  /** 被点名的分组列水平很多（> 8）或被拒绝时才有（候选与 `nothing` 都可能带）；没有 = 没这件事 */
  group_levels?: AiDataGroupLevels | null
  defaults?: { question_code: string; answer?: Record<string, unknown> }[]
  /** 数值列里夹着文字的列：默认不画那几行（`skip`），用户可改成取数字（`extract`） */
  mixed_cells?: { column: string; non_numeric: number; rows: number; mode: 'skip' | 'extract' }[]
  /** 用户点选过误差类型（请求的 `answers.error`）才有；没有 = 误差线画的是哪一种还没被确认 */
  error_confirmed?: boolean
  /** 请求带了出版规范且有效时才有：这批图实际用的栏宽（mm）与正文字号（pt），界面如实显示、不另算 */
  figure_style?: AiDataFigureStyle
  /** 请求带的规范不合法、后端退回了默认规范（此时没有 `figure_style`） */
  spec_fallback?: boolean
  /** 连了自带 Key 的模型时才有（后端「读懂数据」后台任务，ADR 0178 第 1 步）：`pending` 就轮询 `aiDataUnderstanding`；`ready` 时建议内嵌；没有这个键 = 与从前一样 */
  understanding?: AiDataUnderstanding
}

/**
 * 「读懂数据」建议的 `answers`：可原样并进下一次 `propose` 的 `answers` 的补丁。`y` 可以是列名数组（2–3 列 = 有横轴、每列一条线；
 * 2–8 列且 `x == 'none'` = 把列当分组，顺序即类别顺序）；`x_measure` = 规则选作横轴的那一列其实是测量值（不对应任何下拉）。其它键前端不认。
 */
export interface AiDataAnswerPatch {
  x?: string
  y?: string | string[]
  group?: string
  x_measure?: string
  cells?: unknown
  [k: string]: unknown
}

/** 「读懂数据」：`ready` 带模型对各列的判断换算出的建议（`answers`：`x` / `y` / `group` 取列名或 `none`，`y` 可为数组，另可能有 `x_measure` / `cells`）；`failed` 只有闭集 `reason`；`off` = 不存在 / 过期 / 别的项目，不是错误 */
export interface AiDataUnderstanding {
  id: string
  state: 'pending' | 'ready' | 'failed' | 'off'
  answers?: AiDataAnswerPatch
  /** 表（相对路径）→ 表头物理行号 */
  header_rows?: Record<string, number>
  roles?: { column: string; role: string }[]
  dropped?: number
  /** 模型判「写脚本能得到更深结果」（ADR 0215 修订 2026-12-07）；没有这个键 = 不建议（旧缓存 / 旧后端同） */
  script?: { recommended: boolean; reason_code: string }
  reason?: string
}

export const aiDataUnderstanding = (id: string, pj?: string | null) =>
  jsonFetch<AiDataUnderstanding>(`/api/ai/data-figure/understanding/${encodeURIComponent(id)}`, undefined, pj)

/**
 * 响应里一个没能出现的备选 / 没被采用的设定：`reason_code` 是稳定码（文案 `errors:backend.<码>`）。`x_not_usable`（点名的横轴是编号列 / 整列同一个取值，没被采用）多带
 * `params.column`（点名的列）与 `params.why`（`id_like` / `single_valued`）。目前界面没有展示 `dropped` 的位置（数据页只用 `reasons`）
 */
export interface AiDataDropped {
  reason_code: string
  params?: { column?: string; why?: string }
}

export type AiDataProposeResponse =
  | {
      kind: 'ask'
      question_code: string
      /** 选择题的选项 + 可选的「不确定」；`mixed_cells` 没有这两项、给 `columns` */
      options?: AiDataOption[]
      unsure?: AiDataOption | null
      columns?: AiDataMixedColumn[]
    }
  | ({ kind: 'candidates'; session: string; items: AiDataProposeItem[]; dropped: AiDataDropped[]; few_points?: { n: number }; prepared?: AiDataPreparedInfo } & AiDataLazyInfo)
  | ({ kind: 'nothing'; reasons: string[]; dropped?: AiDataDropped[]; params?: { n?: number; max?: number } } & AiDataLazyInfo)

/** 候选读的是「让 AI 整理数据」整理好的表时，响应顶层的 `prepared`（核对档位 B + 来源证明的数；不含文件名 / 列名 / 脚本内容） */
export interface AiDataPreparedInfo {
  tier: 'B'
  session: string
  rows_read: number
  rows_written: number
  rows_dropped: number
  accounting?: string
  determinism?: string
  suggested_roles?: boolean
  /** 采用之后再出备选：读的是项目里已有的那张整理好的表 */
  reused_table?: boolean
}

export interface AiDataProposeBody {
  folder?: string
  /** 读第 1 期整理好的表（会话 sid）；与 `table` / `tables` / `sheet` / `header_rows` 互斥 */
  prepared?: string
  table?: string
  sheet?: string
  /** 只读这张工作表里的一块（`"D1:H80"`） */
  region?: string
  /** 合画一张：≥ 2 份表（每份文件是一组），与 `table` / `sheet` 二选一；其余字段同单份。几份列名不一致回 400 `tables_columns_differ`，份数超上限（最多 8 份）回 400 `tables_limit_exceeded` */
  tables?: { path: string; sheet?: string; header_row?: number }[]
  answers?: Record<string, unknown>
  header_rows?: Record<string, number>
  client_request_id?: string
  /** `lazy` = 文字先到、缩略图取图时才画、不返回选择题（列角色用 `answers.y / x / group`，`none` = 不要） */
  render?: 'lazy'
  /** 已按画布绑定解析好的出版规范全文（`resolveStyleSpec(...).profile`，期刊覆盖已并入）：候选与落盘的图按它的栏宽与字号画；不给 = 默认规范，响应与从前逐字相同。规范不合法后端退回默认并回 `spec_fallback: true` */
  spec?: Record<string, unknown>
  /** 期刊自己规定的字号上下限（pt，只放规定了的那一端；都没规定 / 没有期刊绑定就不带这个键） */
  font_range?: { min_pt?: number; max_pt?: number }
  /** 用户在这份文件的输入框里亲手打的那句话：后端只在本机判「是不是说了同一批对象」（不进模型请求）；插件不传 */
  user_text?: string
  /** `false` = 不起「读懂数据」的后台任务（不是用户在看数据的重出用，如点选误差线换类型：免得悄悄多发一次模型出站）；候选不变。不给 = 照旧 */
  understand?: boolean
}

/** 没做到的几处（后端 `ai_data_look.UNMET`） */
export type AiDataLookUnmet = 'chart' | 'raw_points' | 'error' | 'fit_line' | 'horizontal' | 'log_x' | 'log_y' | 'sorted'
export interface AiDataLookResult {
  matched: boolean
  unmet: AiDataLookUnmet[]
  /** 认得参考图是哪种图（照片、示意图 = false） */
  known: boolean
  /** 用了它的配色 */
  colors: boolean
}

/** 读一张参考图是怎么画的（调一次用户连接的 AI；只发这张图）。`look` 是后端的闭集画法，前端不解释，原样放进 `answers.look` */
export const aiDataFigureLook = (b64: string, pj?: string | null) =>
  jsonFetch<{ look: Record<string, unknown> & { panels?: number } }>(
    '/api/ai/data-figure/look',
    { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ data_base64: b64 }) },
    pj,
  )

export const aiDataFigurePropose = (body: AiDataProposeBody, pj?: string | null, signal?: AbortSignal) =>
  jsonFetch<AiDataProposeResponse>(
    '/api/ai/data-figure/propose',
    { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body), ...(signal ? { signal } : {}) },
    pj,
  )

/** 缩略图是 `<img>` 要直接请求的地址：`<img>` 发不了项目请求头，项目标识走查询串（`apiUrlFor`），钉在发起那一刻 */
export const aiDataThumbnailUrl = (thumbnailUrl: string, pj: string | null) => apiUrlFor(thumbnailUrl, pj)

/** 把缩略图的字节整个取回来（`src` = `aiDataThumbnailUrl` 的结果）：之后会话放掉了图还在。画不出（422）/ 取不到 = null */
export async function aiDataThumbnailBlob(src: string, signal?: AbortSignal): Promise<Blob | null> {
  const res = await fetch(src, signal ? { signal } : {})
  return res.ok ? res.blob() : null
}

/** 缩略图画好之后才有的事实：`glyphs_missing` = 图上还有字形画不出的文字（会显示成方框）。只读已登记的候选，不触发渲染 */
export const aiDataThumbnailFacts = (thumbnailUrl: string, pj?: string | null) =>
  jsonFetch<{ glyphs_missing: boolean }>(`${thumbnailUrl}/facts`, undefined, pj)

export interface AiDataCommitResult {
  task: AiDataFigureResult['task']
  script?: string
  stem?: string
  module?: string
  /** 没有它（去重的回应 / 没落盘）= 没核对过，不得当成已核对 */
  data_check?: 'verified' | 'unverifiable' | 'mismatch' | 'unknown'
  reason_code?: string
  can_delete_script?: boolean
  unplotted?: { count: number; rows: { row: number; column: string; reason: string }[]; code: string | null }
  cells?: unknown
  /** 大表：画出的是缩减后的点（同候选的 `reduced`）；界面不据此弹提示 */
  reduced?: { rows: number; kept: number }
}

export const aiDataFigureCommit = (
  body: { session: string; id: string; client_request_id: string },
  pj?: string | null,
) =>
  jsonFetch<AiDataCommitResult>(
    '/api/ai/data-figure/commit',
    { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) },
    pj,
  )

/** 一份数据文件此刻原始字节的 sha256（`null` = 文件不在 / 读不了 / 太大，不是错误）：核对图的来历里的数据变没变 */
export const aiDataFigureDigest = (table: string, pj?: string | null) =>
  jsonFetch<{ sha256: string | null }>(`/api/ai/data-figure/data-digest?table=${encodeURIComponent(table)}`, {}, pj)

export const aiDataFigureDiscard = (session: string, pj?: string | null) =>
  jsonFetch<{ ok: boolean }>(
    '/api/ai/data-figure/discard',
    { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ session }) },
    pj,
  )

/** 会话详情（转录 + diff）；查询到已登记的会话后补全界面用 */
/** 改图助手改脚本那条路的任务清单进度：读脚本 → 改脚本 → 出图核对；`round` = 第几轮（有界修正 +1） */
export interface AiEditStage {
  step: 'read' | 'edit' | 'verify'
  round: number
}

export interface AiSessionDetail {
  /** 改图会话的任务清单进度（`ai_bridge._EditStage`）；转换 / 修改方案卡的脚本修改 / 老后端没有 */
  stage?: AiEditStage | null
  /** 任务结局；老后端没有 */
  task?: AiTaskSummary
  agent?: string
  /** 文件变了之后项目刷新的结局（`changed:true` + `failed` = 改成了、项目没刷新） */
  refresh?: AiRefreshOutcome | null
  status: string
  /** 后端写下的结束时刻（`_pump` 收尾之后）；`cancelled` 但没有它 = 取消已被接受、结果还没算出来，不是终态快照 */
  ended_ms?: number | null
  /**
   * 后端明确说这是不是终态快照：`_pump` 收尾（changed / diff / refresh 都确定）之后才为 true。
   * `cancel` 之后 status 立刻是 `cancelled`，但 changed / diff / refresh 还没算出来——**不是 final**。
   * 老后端没有这个字段（`undefined`）：退回按 `status !== 'running'` 判。
   */
  final?: boolean
  /** 失败 / 超时的原因（后端给的一句话）；失败的会话没有它，恢复后的失败提示就是空白的 */
  error?: string | null
  changed: boolean | null
  diff: string
  transcript: { kind: string; text: string }[]
}
export const fetchAiSession = (sid: string, pj: string | null) =>
  jsonFetch<AiSessionDetail>(`/api/ai/sessions/${encodeURIComponent(sid)}`, undefined, pj)

/**
 * 增量对账里的一个会话（`GET /api/ai/sessions/changes`）：判终态 + 建只读占位的摘要列，**不含**转录 / diff / refresh——
 * 终态详情仍用 `fetchAiSession`（后端 `CHANGE_DTO_KEYS`，不是第二份 DTO 权威）。
 */
export interface AiSessionChange {
  id: string
  /** 这个会话最后一次写的版本号（全表单调） */
  rev: number
  status: string
  /** 与会话详情同一个判据：`_pump` 收尾（changed / diff / refresh 都确定）之后才为 true */
  final: boolean
  changed: boolean
  error: string | null
  started_ms: number
  ended_ms: number | null
  client_request_id: string | null
  provider: AiAgentId
  scope: string | null
  target: string | null
  /** AI 面板发起的会话都有脚本；没有 = TAF 任务等不进助手面板的会话 */
  script: string | null
  prompt: string
  cancel_requested: boolean
}

/**
 * 项目里版本号 > `since` 的会话（#1115）。`since` 为 `null` = 只要此刻的水位（起点）。
 * 回 `head`：下一次的水位（全局版本号；`more` 为真时只推进到本页最后一行）。
 */
export const fetchAiChanges = (since: number | null, pj: string | null) =>
  jsonFetch<{ head: number; more: boolean; sessions: AiSessionChange[] }>(
    `/api/ai/sessions/changes${since === null ? '' : `?since=${since}`}`,
    undefined,
    pj,
  )

/**
 * 发送失败是不是「后端明确拒绝」：有 HTTP 响应，且 4xx、或 5xx 但带着我们自己的稳定 `code`
 * （后端处理过的失败）。网关式 5xx（502/503/504，没有 code）、超时、断网、200 但读不出体——
 * 都不确定后端收到没有。
 */
export function isDefiniteRunFailure(e: unknown): boolean {
  if (!(e instanceof ApiError)) return false
  // 后端拒绝了、但清它的待确认行也失败了（503 `ai_request_unresolved`）：状态不确定，不是「明确拒绝」——保持同一个 rid
  if (e.body?.code === 'ai_request_unresolved') return false
  if (e.status < 500) return true
  return typeof e.body?.code === 'string' && e.body.code !== ''
}

export const aiRevert = (sid: string, pj?: string | null) =>
  jsonFetch<{ ok: boolean; script: string; renamed?: IdentityRename[] }>(
    `/api/ai/sessions/${sid}/revert`,
    { method: 'POST' },
    pj,
  )

export const aiCancel = (sid: string, pj: string | null) =>
  jsonFetch<{ ok: boolean }>(`/api/ai/sessions/${sid}/cancel`, { method: 'POST' }, pj)

export const resumeAiEditDependencies = (sid: string, pj: string | null, action: 'install' | 'replan', impactDigest?: string) =>
  jsonFetch<{ session: string }>(`/api/ai/sessions/${encodeURIComponent(sid)}/dependencies`, {
    method: 'POST', headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ action, ...(impactDigest ? { impact_digest: impactDigest } : {}) }),
  }, pj)

export const discardAiEditDependencies = (sid: string, pj: string | null) =>
  jsonFetch<{ ok: boolean }>(`/api/ai/sessions/${encodeURIComponent(sid)}/dependencies/discard`, { method: 'POST' }, pj)

/* ----------------- 生成可编辑版本（ADR 0143，`/api/ai/convert*`） ----------------- */

/** 转换清单里的一行：来源脚本里能确定的写出（字面量路径、顶层语句）× 这次校验与项目旧结果的核对；差异只有坐标，没有数据值 */
export interface ConvertOutputFile {
  name: string
  /** 来源脚本里的行号 */
  line: number
  /** `missing` = 校验里没有写出；其余是内容与项目旧结果的核对结论 */
  state: 'missing' | 'match' | 'differs' | 'incomparable'
  /** `incomparable` 的原因 */
  reason?: 'no_previous' | 'stale' | 'format' | 'too_large' | 'inputs_unknown' | 'compare_failed'
  /** `differs`：差异总数与前几处坐标 */
  diff_count?: number
  diffs?: Array<{ sheet?: string; cell?: string; row?: number; col?: number; line?: number; kind?: 'shape' | 'sheets' }>
}

/** 对照数据（`ai_convert.comparison_of`）：不含像素差（`pixel_diff` 恒 null——位图与矢量重画没有可辩护的逐像素差） */
export interface ConvertComparison {
  original: { path: string; bytes: number; sha256: string; width_px: number | null; height_px: number | null } | null
  candidate: { figures: number; width_mm: number | null; height_mm: number | null }
  aspect_delta: number | null
  pixel_diff: null
  /** 参照的原图（项目相对路径）；没有原图 = null（R / MATLAB 来源：Tavotto 不运行它们，没有原图就无从对照）。老后端没有 */
  reference?: string | null
  /** `unknown` = 未对照验证（没有原图）；`side_by_side` = 并排给人看（不是判定）。老后端没有 */
  verification?: 'unknown' | 'side_by_side'
  /** Partial evidence, not a declaration that either script produced these files. */
  output_evidence?: {
    source_references: string[]
    source_truncated: boolean
    write_attempts: string[] | null
    attempts_truncated: boolean
    completeness: 'unknown'
    /** 逐个文件的清单；`[]` / 没有 = 没法判定（动态路径、沙盒回报缺失等），界面退回几行说明。老后端没有 */
    files?: ConvertOutputFile[]
    /** `null` = 没法判定；非空 = 校验里没写出的文件 */
    missing_outputs?: Array<{ name: string; line: number }> | null
    output_check?: 'written' | 'missing' | 'unknown'
    corrected?: boolean
  }
}

/** 「生成可编辑版本」的来源语言（后端 `sourcelang.LANGUAGES`）：`python` = 位图库出的图；`r` / `matlab` = 转写 */
export type ConvertSourceLanguage = 'python' | 'r' | 'matlab'

/**
 * 校验前缺 Python 包、要用户先决定时的卡片事实（后端 `convertdeps` 的 card；任务以 `needs_input` 终局，候选留着等用户）。
 * `ask_once` = 这个环境第一次要装（主按钮：装，以后这个环境都自动装）；`uncommon` = 名单外的包，点名；
 * `system` = 系统自带 Python，不装（主按钮：打开「选择运行环境」）。内置 runtime 不再出这张卡：它是 `ask_once` +
 * `install_managed`（给本项目准备受管环境并装上，必要时先下私有 Python）。没有机器路径。
 */
export interface ConvertDependencyCard {
  kind: 'ask_once' | 'uncommon' | 'system'
  packages: string[]
  outside_list: string[]
  /** 环境的种类 + 可读名（`conda: myenv`）；不含路径 */
  env: { kind: 'project_venv' | 'managed' | 'builtin' | 'system' | 'conda' | 'other'; name: string }
  action: 'install' | 'install_managed' | 'choose_env'
  /** 用户点主按钮时要原样回传的影响摘要（前端回显它看到的） */
  impact_digest: string
  target: string
  creates_environment: boolean
  downloads_python: boolean
  /** 要下载的私有 Python 的字节数（授权要说出大小）；安装包自带 / 已缓存 / 不下载为 0；老后端没有 */
  download_bytes?: number
  modifies_user_environment: boolean
  /** 上一次点击时摘要对不上（环境在期间变了），这是换新的卡片 */
  notice?: string
}

export interface ConvertStatus {
  session: string
  state: 'ready' | 'adopted' | 'discarded' | 'awaiting_dependencies' | 'resuming' | 'failed' | 'deps_installed'
  /** `state === 'awaiting_dependencies'` 时的卡片事实 */
  dependency_card?: ConvertDependencyCard | null
  /** `state === 'failed'`（续跑失败）时的原因 */
  failure?: { reason: string; installer_code?: string; packages?: string[]; code?: string; files?: string[]; total?: number; sync_folder?: boolean } | null
  script: string
  target_name: string
  /** 位图库名；R / MATLAB 来源没有（null） */
  library: string | null
  /** 老后端没有这个字段（= python） */
  source_language?: ConvertSourceLanguage
  /** 校验前自动装进用户环境的 Python 包 */
  installed?: string[]
  comparison: ConvertComparison | null
  has_preview: boolean
  adopted_script?: string | null
  /** `state === 'ready'`：采用会在项目里新增的文件（项目相对路径，原脚本不动）；老后端没有 */
  adopt_adds?: string[]
  /** 「让 AI 再对一次」正在跑：候选在变，采用先禁用 */
  realigning?: boolean
}

const jsonPost = (body?: unknown): RequestInit => ({
  method: 'POST',
  headers: { 'Content-Type': 'application/json' },
  body: body === undefined ? undefined : JSON.stringify(body),
})

export const startConvert = (
  req: {
    script: string
    /** Python 来源必填；R / MATLAB 来源必须缺省 */
    library?: string
    /** 缺省 = python */
    source_language?: Exclude<ConvertSourceLanguage, 'python'>
    reference_files?: string[]
    path?: string | null
    /** 连接 id：后端直接解析到这条连接，优先于旧的 `agent` */
    connection?: string
    agent?: string
    model?: string | null
    effort?: string | null
    client_request_id?: string
  },
  pj: string | null,
) => jsonFetch<{ session: string; script: string; deduped?: boolean }>('/api/ai/convert', jsonPost(req), pj)

export const fetchConvert = (sid: string, pj: string | null) =>
  jsonFetch<ConvertStatus>(`/api/ai/convert/${encodeURIComponent(sid)}`, undefined, pj)

/** `specified`：用户为清单里没写出的文件指定的本机文件（只登记进这次采用的回执，文件不动；只送文件名，不送目录） */
export const adoptConvert = (sid: string, pj: string | null, specified?: Array<{ name: string; file: string }>) =>
  jsonFetch<{ script: string; name: string; specified_outputs?: Array<{ name: string; file: string }> }>(
    `/api/ai/convert/${encodeURIComponent(sid)}/adopt`,
    jsonPost(specified && specified.length > 0 ? { specified_outputs: specified } : undefined),
    pj,
  )

/** 「让 AI 再对一次」：只对清单里「不同」的文件有界修正一次；前端轮询 `fetchConvert` 看 `realigning` 与新的 `comparison` */
export const realignConvert = (sid: string, pj: string | null) =>
  jsonFetch<{ session: string; realigning: boolean }>(`/api/ai/convert/${encodeURIComponent(sid)}/realign`, jsonPost(), pj)

export const discardConvert = (sid: string, pj: string | null) =>
  jsonFetch<{ ok: boolean }>(`/api/ai/convert/${encodeURIComponent(sid)}/discard`, jsonPost(), pj)

/** 依赖卡片的主按钮：`impact_digest` 是前端回显它看到的卡片摘要；后端起作业（装 + 接着校验同一个候选），前端轮询 `fetchConvert` */
export const resolveConvertDependencies = (sid: string, impactDigest: string, pj: string | null) =>
  jsonFetch<{ session: string; state: 'resuming' }>(
    `/api/ai/convert/${encodeURIComponent(sid)}/dependencies`,
    jsonPost({ action: 'install', impact_digest: impactDigest }),
    pj,
  )

/** 换了环境后：按此刻的项目解释器重新判定**同一个**候选（不带摘要、不重跑 Agent）；后端起作业，前端轮询 `fetchConvert` */
export const replanConvertDependencies = (sid: string, pj: string | null) =>
  jsonFetch<{ session: string; state: 'resuming' }>(
    `/api/ai/convert/${encodeURIComponent(sid)}/dependencies`,
    jsonPost({ action: 'replan' }),
    pj,
  )

/** 设置页：已允许自动装包的环境（种类 + 名字 + 键，没有路径） */
export interface ConvertAutoInstallEnv {
  key: string
  kind: string
  name: string
}
export const fetchConvertAutoInstallEnvs = () =>
  jsonFetch<{ envs: ConvertAutoInstallEnv[] }>('/api/ai/convert/auto-install-envs')
export const revokeConvertAutoInstallEnv = (key: string) =>
  jsonFetch<{ envs: ConvertAutoInstallEnv[] }>('/api/ai/convert/auto-install-envs/revoke', jsonPost({ key }))

/** 新版的 SVG 预览（只给 `<img>`：后端回沙盒 CSP） */
export const convertPreviewUrl = (sid: string) => apiUrl(`/api/ai/convert/${encodeURIComponent(sid)}/preview.svg`)

/** 原输出图的原字节（项目相对路径，与 `/api/file` 同一个出口） */
export const convertOriginalUrl = (path: string) => fileUrl(path)

/* ------------------------- 项目刷新（统一入口） ---------------------------- */

/**
 * 刷新的来由。**闭集**，与后端 `engine/project_refresh.REASONS` 同源——它进
 * 日志、进事件、以后还会进遥测维度，后端对表外的值一律归成 `manual`。
 */
export type RefreshReason =
  | 'manual'
  | 'watcher'
  | 'registry'
  | 'probe'
  | 'codex'
  | 'ai'
  | 'open'
  | 'external'

export interface ProjectRefreshResult {
  reason: RefreshReason
  registry: {
    added_scripts: string[]
    removed_scripts: string[]
    changed_scripts: string[]
    /** 脚本 → 变了哪几个字段（entry / cost / notes / stems） */
    script_changes: Record<string, string[]>
    added_stems: string[]
    removed_stems: string[]
    moved_stems: { stem: string; from: string; to: string }[]
    /** `null` = 这一轮没跑静态扫描，**不是**"没有冲突" */
    conflicts: Record<string, string[]> | null
    conflicts_changed: boolean
  }
  assets: {
    added: string[]
    removed: string[]
    changed: string[]
    /** true = 这一轮在**建基线**（项目刚打开），不是"什么都没变" */
    baseline: boolean
  }
  scripts: Record<string, RegistryEntry>
  changed_paths: string[]
  /** 本次实际发出的事件名；无差异时是空数组 */
  published: string[]
}

/** 显式刷新当前项目的派生事实。**绝不执行用户脚本**（要跑脚本走 probe）。 */
export const refreshProject = (reason: RefreshReason = 'manual') =>
  jsonFetch<ProjectRefreshResult>('/api/project/refresh', {
    method: 'POST',
    body: JSON.stringify({ reason }),
  })

/* ------------------------------ SSE 事件 ---------------------------------- */

/** ai.delta 的内容分类：流式增量 / 正文终稿 / 思考 / 动作 */
export type AiDeltaKind = 'delta' | 'message' | 'thinking' | 'action'

/** 事件所属项目（后端一个进程同时端着多个图库）；缺省 = 与项目无关的全局事件 */
interface ProjectScoped {
  pj?: string
}

/** 取会话的阶段（后端 `engine.pool.ACQUIRE_STAGE_OF`）：找运行环境 → 启动 Python */
export type PreparingStage = 'environment' | 'starting'

export type ServerEvent =
  | ({ kind: 'figure.snapshot_invalidated'; pj: string } & FigureSnapshotInvalidation)
  /** `stage`：取会话里走到哪一步（#479）；第一条不带，只前进不后退 */
  | ({ kind: 'render.preparing'; id: string; stage?: PreparingStage } & ProjectScoped)
  | ({ kind: 'render.progress'; id: string } & ProjectScoped)
  | ({ kind: 'render.started'; id: string; cost?: string; cold?: boolean } & ProjectScoped)
  | ({ kind: 'render.done'; id: string; rev?: number } & ProjectScoped)
  | ({ kind: 'render.failed'; id: string; error?: string } & ProjectScoped)
  /**
   * 已登记脚本的**内容**变了。`reason` 说谁先看到的：`watcher`（默认，缺省同义）
   * 或 `ai`——后者紧跟着一条 `ai.done` 在说同一件事，界面只提示一次。
   */
  | ({
      kind: 'panel.file_changed'
      scripts?: string[]
      stems?: string[]
      /**
       * 受影响的**磁盘素材文件 id**（与 `/api/panels` 的 `id` 相同；后端 `Registry.artifact_stem` 算出，#1251）。
       * 有它就按 fileId 精确匹配非 runtime 面板，不依赖素材清单；老后端没有 = 退回按文件名 stem。
       */
      files?: string[]
      reason?: 'watcher' | 'ai' | 'script_input'
    } & ProjectScoped)
  /**
   * 脚本里的 `input()` 在等作答（ADR 0099）。`prompt` / `stdout_tail` 是用户脚本的文字——**只能**当纯文本渲染。
   * `input_kind` 不叫 `kind`：载荷里的 kind 会与事件名冲突（见 `subscribeEvents`）。
   */
  | ({ kind: 'script.input_requested' } & ScriptInputRequest & ProjectScoped)
  /** 那一问不再等了：`answered` / `stopped` / `timed_out`（worker 等到超时、按 EOF 往下跑了）/ `finished`（build 结束）。 */
  | ({ kind: 'script.input_closed'; id: string; reason?: string } & ProjectScoped)
  /** 能答题的事件流（`answers=1`）连上时报的流 id：界面据此报「我此刻在看哪个项目」（`listenScriptInput`）。 */
  | { kind: 'stream.hello'; stream_id: string }
  /** 改指表换代了（ADR 0106 §五）：同项目的每个窗口都据此作废按旧表画的渲染 / 素材判定 / 试运行结果 */
  | ({ kind: 'input_remap_changed'; generation: number; reason: 'added' | 'removed' | string } & ProjectScoped)
  /** 用记住的答案自动回填了一问：界面给一条「已用上次的答案（修改）」的轻提示。 */
  | ({
      kind: 'script.input_autofilled'
      script: string
      index: number
      prompt: string
      /** 敏感运行 / 口令：后端不带答案明文（`null`），界面只说「已自动回填」 */
      answer: string | null
    } & ProjectScoped)
  /**
   * 注册表变了。**一次刷新一条事件**（后端统一刷新服务批量发布，不为十几个
   * 脚本发十几条）：`scripts` / `stems` 是本次全部受影响的；`script` 只在
   * **恰好一个脚本变**时才有——那正是 probe 与手工登记这两条老路径的形状，
   * 保留它是为了老客户端。`conflicts` 缺席 = 这一轮没跑静态扫描，
   * **不是**"没有冲突"。
   */
  | ({
      kind: 'registry.changed'
      reason?: RefreshReason
      scripts?: string[]
      stems?: string[]
      added_scripts?: string[]
      removed_scripts?: string[]
      changed_scripts?: string[]
      conflicts?: Record<string, string[]>
      script?: string
    } & ProjectScoped)
  /** 导入即扫描有进展 / 到终局：只是「重新读一遍快照」的提示，不带 phase、路径与计数（T02） */
  | ({ kind: 'project.scan'; scan_id: string; epoch: number } & ProjectScoped)
  /** 准备会话可能有新事实：只是「重读报告」的提示，不带 phase 与序号（以 GET 为准，T01 / T09） */
  | ({ kind: 'preparation.session'; session_id: string; config_revision: number } & ProjectScoped)
  /** AI 修复会话状态变了（新卡片 / 步骤 / 结束）：只是「重读」提示，不带内容；状态以 `GET /api/ai/fix/<fix_id>` 为准 */
  | ({ kind: 'ai.fix'; fix_id: string } & ProjectScoped)
  /** 改图助手的确认卡出现 / 收起（`outcome` 只在收起时带）；事实以 `GET /api/ai/confirm/<sid>` 为准 */
  | ({ kind: 'ai.confirm'; session: string; outcome?: string; cardKind?: string } & ProjectScoped)
  /** 改图助手起草了一条期刊线索：打开反馈窗填好草稿，发不发由用户在窗里决定 */
  | ({
      kind: 'ai.journal_tip'
      session: string
      journal: Record<string, unknown>
      body: string
    } & ProjectScoped)
  /** 素材（PDF/PNG/JPG）变了：`ids` = 三类的并集，够用时不必再看细分 */
  | ({
      kind: 'assets.changed'
      reason?: RefreshReason
      ids: string[]
      added: string[]
      removed: string[]
      changed: string[]
    } & ProjectScoped)
  /**
   * 项目级的后台失败（今天只有一个来源：文件 watcher 触发的刷新没成功）。
   *
   * **它是可恢复的**：内存里的注册表原封不动，watcher 线程继续跑，用户把
   * 注册表改回合法 JSON 之后下一轮自动重试。`code` 走 `errors:*` 那张码表
   * （两种语言都有文案），`params` 是它的插值。
   */
  | ({
      kind: 'project.error'
      reason?: RefreshReason
      code: string
      params?: Record<string, string>
      /** 上一次后台刷新失败之后又成功了一次（成功但无差异时 `registry.changed` 不发）：撤掉那条错误提示，`code` 为空 */
      recovered?: boolean
      /** 后端分配的单调序号（失败与恢复同一个计数）：比已见过的更小就是迟到的旧事件，丢弃；老后端没有 */
      seq?: number
    } & ProjectScoped)
  | ({ kind: 'probe.started'; script: string } & ProjectScoped)
  | ({
      kind: 'native.session'
      /** 事件发生那一刻会话的完整状态（后端不发增量，发的是快照） */
      session: NativeSessionInfo
      /** 这一步本身：`{seq, state, at, …}`（时间线用） */
      event: { seq: number; state: NativeSessionState; at: number } & Record<string, unknown>
    } & ProjectScoped)
  | { kind: 'engine.bootstrap'; state: string; log: string; error: string | null; attempt?: number; boot?: string }
  | ({ kind: 'engine.dependency' } & DependencyProgress)
  /** 跑前的门自动改用了用户自己的环境（ADR 0079）；不带路径 */
  | ({
      kind: 'engine.environment_adopted'
      id: string
      source: UserEnvironmentSource
      label: string
      python_version: string
    } & ProjectScoped)
  | ({ kind: 'engine.package' } & PackageProgress)
  /** 导出作业的进度与终局。载荷 = `ExportJob` 的全部字段（不是增量，是快照） */
  | ({ kind: 'export.progress' } & ExportJob)
  | {
      kind: 'ai.delta'
      pj?: string
      /** 发起这次任务的请求 id；老后端 / 老前端发起的没有 */
      client_request_id?: string
      session: string
      text: string
      kindOf?: AiDeltaKind
    }
  /** 改图会话走到哪一步（后端 `ai_bridge._EditStage`，只前进；用户 2026-11-26）；老后端不发 */
  | ({
      kind: 'ai.stage'
      pj?: string
      client_request_id?: string
      session: string
      stage: AiEditStage
    } & ProjectScoped)
  /** 任务进入新阶段（TAF 有界修正：上一版没过写回前检查，Agent 正在副本里修正）；老后端不发 */
  | ({
      kind: 'ai.task'
      pj?: string
      client_request_id?: string
      session: string
      task_type: string
      phase: 'correcting'
    } & ProjectScoped)
  /** CLI 一段时间没有任何输出（`stalled: true`，`idle_s` = 已静默秒数）/ 又有输出了（`stalled: false`）；只提示，后端不杀进程；老后端不发 */
  | ({
      kind: 'ai.stalled'
      pj?: string
      client_request_id?: string
      session: string
      stalled: boolean
      idle_s: number
    } & ProjectScoped)
  | ({
      kind: 'ai.done'
      /** 发起这次任务的项目（#589）；老后端没有这个字段 */
      pj?: string
      client_request_id?: string
      session: string
      status: string
      changed: boolean
      diff: string
      script: string
      error?: string
      /** 文件变了之后后端统一刷新的结局（ADR 0041）；老后端没有这个字段 */
      refresh?: AiRefreshOutcome
      /** 任务结局（TAF）；与 `status` 分开记，老后端没有这个字段 */
      task?: AiTaskSummary
      /** 这条终态事实在历史库里的版本号（#1115）：只是"该去对账了"的提示，事实以 `fetchAiChanges` 为准；老后端没有 */
      rev?: number | null
    } & ProjectScoped)

/**
 * AI 改完代码之后统一刷新的结局。**与代码改动分开记**：`changed: true` +
 * `refresh.status: 'failed'` 是「改成了、但项目没刷新」，界面要把两件事都说出来。
 * `skipped` = 文件没变；`not_wired` = 后端没接刷新（纯引擎侧）；`pending` 只在
 * 会话还没结束时出现。
 */
export interface AiRefreshOutcome {
  status: 'ok' | 'failed' | 'skipped' | 'not_wired' | 'pending'
  /** failed 时的稳定错误码（`errors:backend.*`） */
  code?: string
  registry_changed?: boolean
  assets_changed?: boolean
  published?: string[]
}

const EVENT_KINDS = [
  'figure.snapshot_invalidated',
  'render.preparing',
  'render.progress',
  'render.started',
  'render.done',
  'render.failed',
  'panel.file_changed',
  'registry.changed',
  'assets.changed',
  'project.scan',
  'preparation.session',
  'ai.fix',
  'project.error',
  'probe.started',
  'native.session',
  'engine.bootstrap',
  'engine.dependency',
  'engine.environment_adopted',
  'engine.package',
  'export.progress',
  'ai.delta',
  'ai.task',
  'ai.confirm',
  'ai.journal_tip',
  'ai.stage',
  'ai.stalled',
  'ai.done',
  'script.input_requested',
  'script.input_closed',
  'script.input_autofilled',
  'stream.hello',
  'input_remap_changed',
] as const

/**
 * 事件 → 「这条事件牵涉到哪些东西」的三个纯函数。
 *
 * 有它们的理由是**可选字段**：`registry.changed` 同时带批量的 `scripts` 与
 * 单脚本兼容字段 `script`，`assets.changed` 带一个并集 `ids` 外加三个细分。
 * 不收口的话每个事件处理器都要自己写一遍「先看批量、没有再看单条、都当数组
 * 处理」——写三遍就会有一遍漏掉兼容字段，而那条路径正是 probe 与手工登记
 * （最常见的两条）走的形状。
 *
 * 三个函数都**容忍畸形载荷**：SSE 的 payload 是 `JSON.parse` 出来的，类型
 * 声明是我们对后端的期望，不是运行时保证。非数组、数组里混着非字符串，一律
 * 当作「这一维没有信息」而不是抛异常——一条读不懂的事件不该拖垮整条流。
 */
const strings = (v: unknown): string[] =>
  Array.isArray(v) ? v.filter((x): x is string => typeof x === 'string') : []

const union = (...lists: unknown[]): string[] => {
  const out = new Set<string>()
  for (const list of lists) for (const v of strings(list)) out.add(v)
  return [...out]
}

/** 这条事件牵涉到的**脚本键**（`registry.changed` 的单条兼容字段一并收进来） */
export function affectedScriptsOf(event: ServerEvent): string[] {
  if (event.kind === 'registry.changed') {
    return union(event.scripts, event.script ? [event.script] : [])
  }
  if (event.kind === 'panel.file_changed') return union(event.scripts)
  return []
}

/** 这条事件牵涉到的**图名（stem）** */
export function affectedStemsOf(event: ServerEvent): string[] {
  if (event.kind === 'registry.changed' || event.kind === 'panel.file_changed') {
    return union(event.stems)
  }
  return []
}

/** `panel.file_changed` 直接带的磁盘素材文件 id；没有（老后端 / 后端算不出）= undefined */
export function affectedFilesOf(event: ServerEvent): string[] | undefined {
  return event.kind === 'panel.file_changed' && Array.isArray(event.files) ? event.files : undefined
}

/** 这条事件牵涉到的**素材 id**（新增 / 删除 / 内容变化的并集） */
export function affectedAssetIdsOf(event: ServerEvent): string[] {
  if (event.kind !== 'assets.changed') return []
  return union(event.ids, event.added, event.removed, event.changed)
}

/** 订阅后端事件流；端点缺失时静默关闭，不无限重连刷屏。 */
export function subscribeEvents(
  onEvent: (e: ServerEvent) => void,
  onOpen?: () => void,
): () => void {
  let source: EventSource | null = null
  let closed = false

  try {
    // `answers=1`：这条事件流背后是能答脚本 `input()` 的主界面（ADR 0099 §五）。同一个端点、同一道会话认证
    source = new EventSource(apiUrl('/api/events?answers=1'))
  } catch {
    return () => {}
  }

  for (const kind of EVENT_KINDS) {
    source.addEventListener(kind, (ev) => {
      try {
        const data = JSON.parse((ev as MessageEvent).data)
        // ai.delta 的 payload 里也有个 kind（message/thinking/action），
        // 会和事件名冲突，取出来另存为 kindOf
        const { kind: payloadKind, ...rest } = data
        onEvent({ kind, ...rest, ...(payloadKind ? { kindOf: payloadKind } : {}) } as ServerEvent)
      } catch {
        /* 忽略无法解析的事件体 */
      }
    })
  }
  // EventSource 自带重连；每次连上都回调一次，调用方据此复查构建版本
  source.addEventListener('open', () => onOpen?.())
  source.addEventListener('error', () => {
    if (source?.readyState === EventSource.CLOSED && !closed) {
      closed = true
      source.close()
    }
  })

  return () => {
    closed = true
    source?.close()
  }
}

/* --------------------------- 「写回原始文件」版本历史 --------------------------- */

export interface HistoryVersion {
  n: number
  ts: string
  count: number
  patches: { gid: string; prop: string; value: unknown }[]
}

export const fetchHistory = async (id: string, source: Pick<EngineRenderOptions, 'figure_origin'> = {}, pj?: string | null) => {
  const origin = checkedFigureOrigin(id, source.figure_origin, source)
  const response = origin === undefined
    ? await jsonFetch<{ versions: HistoryVersion[] }>(`/api/engine/history?id=${encodeURIComponent(id)}`, undefined, pj)
    : await jsonFetch<{ versions: HistoryVersion[]; figure_origin?: FigureOrigin }>('/api/engine/history', {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ id, figure_origin: origin }),
    }, pj)
  verifyFigureOriginEcho(origin, response)
  return response
}

/** n = -1 表示脚本原始状态，永远可用作时间线起点 */
export const historyPreviewUrl = (id: string, n: number, w = 400) =>
  apiUrl(`/api/engine/history/preview?id=${encodeURIComponent(id)}&n=${n}&w=${w}`)

export const restoreHistory = async (id: string, n: number, expectedMtime?: number,
  source: Pick<EngineRenderOptions, 'figure_origin'> = {}, pj?: string | null) => {
  const origin = checkedFigureOrigin(id, source.figure_origin, source)
  const response = await jsonFetch<WriteBackResponse & { patches: { gid: string; prop: string; value: unknown; identity?: string }[] }>(
    '/api/engine/history/restore', {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ id, n, ...(expectedMtime ? { expected_mtime: expectedMtime } : {}),
        ...(origin === undefined ? {} : { figure_origin: origin }) }),
    }, pj)
  verifyFigureOriginEcho(origin, response)
  return response
}

/* ------------------------------ 构建版本 ---------------------------------- */

/** 服务器上 dist/index.html 当前引用的 bundle 名（如 index-DaQsrMg2） */
export const fetchBuildVersion = () => jsonFetch<{ build: string; version?: string; app_name?: string }>('/api/version')

/**
 * 「按脚本重画并编辑 PNG」实验开关（ADR 0139 PR2）是否开着：问后端、不缓存（用户改 config.json 后不必重启）。
 * 只认显式 `true`；老后端没有这个端点、请求失败都当关着——此时前端不尝试来源驱动策略，行为与 PR1 一致。
 */
/** 提问回答用结构块（ADR 0245）的开关：问后端、不缓存；只认显式 `true`，老后端 / 失败都当关着（回答照旧是 Markdown） */
export async function fetchAnswerBlocksEnabled(): Promise<boolean> {
  try {
    const v = await jsonFetch<{ answer_blocks?: unknown }>('/api/experiments')
    return v.answer_blocks === true
  } catch {
    return false
  }
}

/** 能不能打开 Origin 工程；没问到 = null */
export async function fetchOriginProjectsEnabled(): Promise<boolean | null> {
  try {
    const v = await jsonFetch<{ origin_projects?: unknown }>('/api/experiments')
    return v.origin_projects === true
  } catch {
    return null
  }
}

export async function fetchScriptBackedEnabled(): Promise<boolean> {
  try {
    const v = await jsonFetch<{ script_backed_figure?: unknown }>('/api/experiments')
    return v.script_backed_figure === true
  } catch {
    return false
  }
}

/**
 * 本页面自己跑的是哪个 bundle——直接从 <script src> 提取，
 * 不走构建期注入：零配置，且天然就是"真正加载的那个文件"。
 */
export function currentBuildId(): string | null {
  const el = document.querySelector<HTMLScriptElement>('script[src*="assets/index-"]')
  const m = el?.src.match(/assets\/(index-[^.]+)\.js/)
  return m ? m[1] : null
}

/* ------------------------- 组图 ↔ 子图 修改同步 ---------------------------- */

export interface SyncPatch {
  gid: string
  prop: string
  value: unknown
  /** 点位越界后被钳进画布，位置可能需要微调 */
  clamped?: boolean
  /**
   * 只在 `skipped` 里出现，稳定原因码：`copy_not_synced` = 图内副本（ADR 0207）不跨图同步；
   * 版面几何类的没有原因码。界面据它把两类分开数，不混成一句。
   */
  skip_reason?: string
}

export interface SyncResult {
  source_figure_origin?: FigureOrigin
  target_figure_origin?: FigureOrigin
  mapped: SyncPatch[]
  /** 版面几何类（axes position / size_mm），不可跨图搬运 */
  skipped: SyncPatch[]
  /** 目标图里找不到对应元素 */
  unmatched: SyncPatch[]
}

export const syncOverrides = async (fromId: string, toId: string, patches: unknown[],
  source: { source_figure_origin?: FigureOrigin; target_figure_origin?: FigureOrigin; target_patches?: unknown[] } = {},
  pj?: string | null) => {
  const from = checkedFigureOrigin(fromId, source.source_figure_origin)
  const to = checkedFigureOrigin(toId, source.target_figure_origin)
  const response = await jsonFetch<SyncResult>('/api/engine/sync_overrides', {
    method: 'POST', headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ from_id: fromId, to_id: toId, patches,
      ...(from === undefined ? {} : { source_figure_origin: from }),
      ...(to === undefined ? {} : { target_figure_origin: to, ...(source.target_patches === undefined ? {} : { target_patches: source.target_patches }) }),
    }),
  }, pj)
  verifyFigureOriginEcho(from, { figure_origin: response?.source_figure_origin })
  verifyFigureOriginEcho(to, { figure_origin: response?.target_figure_origin })
  return response
}

// ---------------------------------------------------------------------------
// 检查更新
// ---------------------------------------------------------------------------
export interface UpdateStatus {
  /** 正在跑的版本 */
  current: string
  /** 产品通道（ADR 0234）：构建时写进产物，前端只从后端拿、不自己猜；老后端没有 = 正式版 */
  channel?: 'stable' | 'beta'
  /** 应用自己的名字（测试版 `Tavotto Beta`）；只用在应用名出现处，老后端没有就用 `PRODUCT_NAME` */
  app_name?: string
  /** 桌面模式：Python updater 停用，升级归安装包；界面只给 Releases 链接 */
  desktop?: boolean
  /** GitHub Releases 上的最新 tag（离线或从未检查过时缺席） */
  latest?: string
  update_available?: boolean
  notes?: string
  published_at?: string | null
  html_url?: string
  /** 安装方式决定能不能代劳升级：source 检出只提示 git pull；桌面模式缺席 */
  method?: 'pip' | 'pipx' | 'source'
  can_self_update?: boolean
  upgrade_command?: string
  auto_check: boolean
  /** 桌面版：查到新版后台静默下载（默认开）。偏好存在用户配置里（`updates.auto_download`），不在 localStorage */
  auto_download?: boolean
  /** true = 这次没联网，回的是上次的结果 */
  cached?: boolean
  checked_at_ms?: number
  repo_url: string
  releases_url: string
  error?: string
  /** 稳定 code + params（issue #30）：前端据此按界面语言渲染，error 是回退 */
  code?: string
  params?: Record<string, unknown>
}

export interface UpdateApplyResult {
  ok: boolean
  command: string
  log: string
  /** 升级成功后进程仍是旧代码，必须重启 */
  restart_required: boolean
}

export const checkUpdate = (force = false) =>
  jsonFetch<UpdateStatus>(`/api/update/check${force ? '?force=1' : ''}`)

export const patchUpdateSettings = (patch: { auto_check?: boolean; auto_download?: boolean }) =>
  jsonFetch<{ auto_check: boolean; auto_download: boolean }>('/api/update/settings', {
    method: 'PATCH',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(patch),
  })

export const applyUpdate = () =>
  jsonFetch<UpdateApplyResult>('/api/update/apply', { method: 'POST' })

// ---------------------------------------------------------------------------
// 匿名用量统计
//
// **后端刻意不回 install_id**：界面只需要知道「现在发不发」。把假名标识交给
// 前端只会让它出现在截图、localStorage 与前端日志里，而界面拿它没有任何用处。
// ---------------------------------------------------------------------------
export type TelemetryConsent = 'unset' | 'enabled' | 'disabled'

export interface TelemetrySettings {
  consent: TelemetryConsent
  /** 现在到底发不发（consent=enabled 且没被硬开关关掉） */
  enabled: boolean
  /** `TAVOTTO_NO_TELEMETRY=1`：管理员/CI 关的，界面要说清楚不是用户自己关的 */
  hard_disabled: boolean
  consent_version: number
  saved_consent_version: number
  /**
   * 同意过，但同意的是**上一版采集范围**（后端升了 CONSENT_VERSION）。
   * 与 `consent === 'unset'`（从没问过）分开：两种都要再问一次，但这一种
   * 不是新用户——重新同意不换 install_id、也不再发 telemetry_enabled。
   */
  needs_reconsent: boolean
}

/**
 * Windows 卸载后重装的记号（NSIS 卸载器写、后端读，ADR 0136 修订 2026-10-21）。GET 只回布尔；
 * 前端把 onboarding 迁回新手态之后再 ack 让后端删记号（读不删，处理失败下次启动接着来）。
 */
export const fetchReinstallMarker = () =>
  jsonFetch<{ reinstalled: boolean }>('/api/onboarding/reinstall')

export const ackReinstallMarker = () =>
  jsonFetch<{ consumed: boolean }>('/api/onboarding/reinstall/ack', { method: 'POST' })

export const fetchTelemetrySettings = () =>
  jsonFetch<TelemetrySettings>('/api/telemetry/settings')

export const patchTelemetryConsent = (
  consent: TelemetryConsent,
  source: 'first_run' | 'settings',
) =>
  jsonFetch<TelemetrySettings>('/api/telemetry/settings', {
    method: 'PATCH',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ consent, source }),
  })

/**
 * 语义事件（服务端推断不出来的那几个）。属性经过与后端**同一份**白名单校验，
 * 白名单外的一律 400——前端这一侧没有「想发什么就发什么」的通路。
 */
export const postTelemetryEvent = (event: string, properties: Record<string, unknown>) =>
  jsonFetch<{ accepted: boolean }>('/api/telemetry/event', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ event, properties }),
  })

// ---------------------------------------------------------------------------
// 渲染环境（缺 matplotlib 时的自助安装）
// ---------------------------------------------------------------------------
/** 渲染解释器是从哪来的——同一条路径，来源不同排障含义完全不同 */
export type EngineSource =
  | 'env_override'    // 环境变量 TAVOTTO_WORKER_PYTHON
  | 'configured'      // 用户在设置里指定的
  | 'managed_venv'    // Tavotto 在源码模式下自建的 venv
  | 'bundled'         // Windows 桌面版随包附带的内置环境
  | 'current_process' // Tavotto 自身的解释器（pip install tavotto[worker]）
  | 'system'          // 探测到的系统 Python / Conda
  | 'project_venv'    // 项目自带的 .venv（内置缺依赖时自动接手，ADR 0018）
  | 'managed_project_env' // Tavotto 替这个项目建的隔离环境（ADR 0019）
  | ''

/** 内置渲染环境（Windows 桌面版随包附带）的现状 */
export interface BundledRuntime {
  present: boolean
  valid: boolean
  /** 这个安装形态**本该**带内置环境吗——false 时缺失是正常的，不该报错 */
  expected: boolean
  python: string | null
  packages: Record<string, string>
  build: Record<string, unknown>
  code: string
  error: string | null
}

/**
 * 当前项目的渲染环境（ADR 0018）。全局环境之外**每个项目还有自己的一份**：
 * 项目自带 `.venv` 时 Tavotto 会自动换过去，用户也可以只为这个项目指定。
 */
/**
 * safe worker 的工作目录模式（ADR 0047）。`project` = 脚本在自己的目录里跑：
 * 它用相对路径读的数据（exists / glob / C++ 读取器）都能找到；它用相对路径
 * **写**的中间文件会像终端里一样落进项目目录。守卫、savefig 捕获、解释器链不变。
 */
/**
 * safe worker 的工作目录三档（ADR 0047 / 0057）：沙盒（默认）/ 脚本目录 / 项目根。
 * `project` 过去是、现在也是脚本目录；`project_root` 是 U03 加的第三档。
 */
export type WorkdirMode = 'sandbox' | 'project' | 'project_root'
export interface WorkdirGrant {
  cwd_write: { granted: boolean; granted_at: number | null; mode: WorkdirMode | null }
  /** 这个项目决定过没有（选沙盒也算决定过，只是没有授权） */
  decided: boolean
  /** 没决定过而默认不是沙盒时的理由：用户自己的 Python（ADR 0107 §二）或运行时证据说数据在脚本目录里（ADR 0047 修订）→ 默认脚本目录 */
  implied_by?: 'user_interpreter' | 'runtime_evidence' | 'probe_tiebreak' | null
}
export interface WorkdirState {
  mode: WorkdirMode
  modes: string[]
  decided?: boolean
  /** 同 `WorkdirGrant.implied_by`：界面据此说「跟随你自己的 Python」 */
  implied_by?: 'user_interpreter' | 'runtime_evidence' | 'probe_tiebreak' | null
  grant?: WorkdirGrant
}

/**
 * 首开需要用户先选运行目录（U03，ADR 0057 §三）：后端起第一个 worker 之前按脚本的静态证据
 * 判出「数据只有项目根找得到」「两处同名不同值」或「脚本用 glob / listdir / exists 找数据、
 * 只有脚本目录找得到」（ADR 0084），抛这份结构化的「需要输入」。三个选项各带该目录下找得到的
 * 字面量；`recommended` 只在证据唯一指向一个目录时给（项目根 / 脚本目录），歧义时 `null`——
 * 界面不预选，机器不裁决。
 */
export const WORKDIR_CONFIRMATION_CODE = 'workdir_confirmation_required'
export interface WorkdirConfirmationOption {
  mode: WorkdirMode
  cwd_origin: string
  write_mode: string
  found: string[]
  recommended: boolean
}
export interface WorkdirConfirmation {
  kind: 'workdir'
  code: typeof WORKDIR_CONFIRMATION_CODE
  /** 项目相对 POSIX 路径 */
  script: string
  reason: 'project_root_evidence' | 'ambiguous_data' | 'script_dir_evidence'
  recommended: WorkdirMode | null
  options: WorkdirConfirmationOption[]
  conflicts: string[]
  reads: string[]
  /** 探路调用的目标（glob 模式 / 列的目录 / 问的路径，ADR 0084）；老后端没有这个字段 */
  probes?: string[]
  /** `runtime` = 运行时证据（#1254，`workdir_hint`）；首开的确认框载荷没有这个字段 */
  source?: 'runtime'
}

/**
 * 显式选择的解释器失效（U03，FO15 / FO16）：后端**不静默换一个能 import 的**，说清是哪一条、为什么。
 * `source`：`env_override`（环境变量）/ `configured`（设置里指定的）/ `project`（为这个项目挑的）。
 */
export interface ExplicitInterpreterFailure {
  source: 'env_override' | 'configured' | 'project' | string
  reason: 'missing' | 'no_matplotlib' | string
  trigger?: string
  /** 项目内的显示成项目相对路径 */
  python?: string
}

/**
 * 「脚本跑完没出图」——多半是沙盒 cwd 下相对路径找不到数据，给「在脚本目录里运行」的出口；
 * 「需要先选运行目录」——换了工作目录模式之后同样要重跑。
 */
export const WORKDIR_CODES = [
  'no_figures_captured',
  'no_figures_captured_silent',
  WORKDIR_CONFIRMATION_CODE,
] as const

/**
 * 环境建议里一个候选的证据层次（后端 `envadvice.LABELS`，顺序即推荐顺序，ADR 0114）。
 * 前端只读它做展示，不据此自算「能不能跑」。
 */
export type EnvCandidateLabel =
  | 'selected'
  | 'auto_detected'
  | 'remembered_legacy'
  | 'project_hint'
  | 'checked_compatible'
  | 'machine_hint'
  | 'bundled'

export type EnvCandidateStatus =
  | 'unchecked'
  | 'healthy'
  | 'unsupported_python'
  | 'no_matplotlib'
  | 'worker_import_failed'
  | 'unusable'
  | 'missing'
  | 'changed'

/**
 * 覆盖度（脚本要的 import 在某个环境里装齐了没有）的闭集——后端 `envadvice.MODULE_STATES` / `COVERAGE_STATES` /
 * `DETAIL_CODES` 的镜像（Import Origin PR3；`tests/test_environment_coverage.py` 钉两侧相等，顺序也比）。
 * 它们是**结构化 detail**，不是发布的错误码；前端只读它们做展示，不据此自算「能不能跑」。
 */
export const ENV_MODULE_STATES = [
  'found',
  'not_found',
  'import_error',
  'deferred',
  'unknown',
] as const
export type EnvModuleState = (typeof ENV_MODULE_STATES)[number]

export const ENV_COVERAGE_STATES = [
  'covered',
  'partial',
  'missing',
  'unusable',
  'not_checked',
] as const
export type EnvCoverageState = (typeof ENV_COVERAGE_STATES)[number]

export const ENV_COVERAGE_DETAIL_CODES = [
  'module_not_found_in_user_environment',
  'module_import_failed_in_user_environment',
  'module_missing_in_target_environment',
  'module_import_failed_in_target_environment',
  'environment_not_checked',
  'environment_unusable',
] as const
export type EnvCoverageDetailCode = (typeof ENV_COVERAGE_DETAIL_CODES)[number]

export interface EnvCoverageDetail {
  code: EnvCoverageDetailCode
  /** 模块级 detail 带出问题的 import 名；环境级（`environment_*`）没有 */
  module?: string
  /** 模块级：`not_found` / `import_error`；`environment_unusable`：体检状态（`unsupported_python` …）；`environment_not_checked`：为什么没量 */
  reason: string
}

/**
 * 一个候选环境对「这个脚本要的 import」的覆盖度（后端 `envadvice.coverage_of`）。只有请求带了 `modules` / `coverage`
 * 才出现。`versions_checked` 恒为 false：覆盖度只回答「导入得到吗」，已装版本满不满足项目声明归元数据解析（distmeta）。
 */
export interface EnvCoverage {
  state: EnvCoverageState
  /** `target` = 正要跑脚本的那个环境；`user` = 用户的候选环境 */
  role: 'user' | 'target'
  modules: Record<string, EnvModuleState>
  detail: EnvCoverageDetail[]
  /** 这份结论来自真 import（执行过用户包的 `__init__`），不是只读观察 */
  executed_user_code: boolean
  versions_checked: false
}

export interface EnvCandidate {
  /** 不透明身份（`userenvs.env_id`）；内置 / 默认链条固定为 `builtin` */
  id: string
  label: EnvCandidateLabel
  name: string
  sources: string[]
  scope: 'project' | 'machine'
  /** 项目内的解释器给相对路径；项目外的永远是 null（机器路径不出后端） */
  python_relative: string | null
  /** 环境代：采用时原样交回 `expected_generation`，环境在这期间被重建就会被拒 */
  generation: string
  status: EnvCandidateStatus
  checked: boolean
  health: {
    ok: boolean
    code: string
    support: string
    python_version: string
    matplotlib_version: string
    checked_at: number
  } | null
  current: boolean
  read_only?: boolean
  /** 脚本所需 import 的覆盖度（仅在请求带 `modules` / `coverage` 时出现；只读缓存里已有的，没量过 = `not_checked`） */
  coverage?: EnvCoverage
}

/** 后端 `envadvice.recommend()` 的公开投影：纯读线索，没被明确检查过的候选一律 `unchecked` */
export interface EnvRecommendation {
  version: number
  decision: {
    /**
     * 环境采用模式（ADR 0114 §六）：`detect`（默认）= 准备 / 运行时自动检测、不问用户；`confirm` = T05 的确认模式；
     * `legacy` = 旧三处静默采用。老后端没有这个字段（它们是确认模式）
     */
    mode?: 'detect' | 'confirm' | 'legacy'
    consent: 'none' | 'confirmed' | 'auto_detected' | 'legacy_auto' | 'builtin'
    /** 全局显式解释器压着时：谁锁的（采用不会生效，后端会 409 `environment_locked`） */
    locked_by: { source: string } | null
    needs_decision: boolean
    current_id: string | null
  }
  recommended_id: string | null
  candidates: EnvCandidate[]
  python_requirement: {
    supported: { min: string; max_exclusive: string }
    declared: { source: string; value: string } | null
    status: 'unknown'
  }
  check: {
    executes_candidates: boolean
    max_candidates: number
    deadline_s: number
    per_candidate_timeout_s: number
    scopes: string[]
    /** 检查会真起候选、真 import 脚本要的包（执行它们的 `__init__`）：不是只读观察，不宣称无副作用 */
    executes_user_code?: boolean
    side_effect_free?: false
  }
}

export interface ProjectEnvironment {
  open: boolean
  /** 项目级决定的授权来源（后端 `projectenv.consent_of`）：用户明确采用 = confirmed；历史自动记录 = legacy_auto */
  consent?: 'none' | 'confirmed' | 'auto_detected' | 'legacy_auto'
  recommendation?: EnvRecommendation
  /** 稳定枚举，与全局那份同一套（`project_venv` / `bundled` / …） */
  source?: EngineSource
  source_label?: string
  /** 项目内的解释器显示成项目相对路径（`.venv/bin/python`） */
  python?: string
  /** true = 自动接手的结果，而不是用户挑的 */
  automatic?: boolean
  /** 解释器带着的叠加环境（ROOT，ADR 0079 修订）：只读事实，只有种类 / 版本 / 标签，不带安装路径；没有叠加 = 没这个键 */
  env_overlay?: { kind: string; version: string; label: string }
  /** 自动接手的触发原因（目前只有 `missing_dependency`） */
  trigger?: string
  /** 因为缺哪个包才切的 */
  module?: string
  /** 在这个项目里发现到的候选虚拟环境（项目相对路径），可能是空表 */
  can_use_project_venv?: string[]
  /** safe worker 的工作目录模式（ADR 0047）：沙盒（默认）/ 脚本目录 */
  workdir?: WorkdirState
  /** 数据找不到时用户指认过的只读改指表（ADR 0106）；老后端没有这个字段 */
  input_remap?: InputRemapState
  /** Tavotto 替这个项目建过的隔离环境（ADR 0019）；没建过 exists=false */
  managed?: ManagedEnvironment
  /**
   * 此刻解析不出渲染解释器的原因（U03）：显式选择失效时是 `explicit_python_unusable` /
   * `project_python_unusable` + `explicit`。`null` = 解析得出。
   */
  resolution_error?: { code: string; message: string; explicit?: ExplicitInterpreterFailure } | null
}

/**
 * Tavotto 管理的项目环境。它相对「改用户 .venv」的唯一优势就是**可删可重建**，
 * 所以界面要能显示「装了什么」并给出重建入口。
 */
export interface ManagedEnvironment {
  exists: boolean
  state: string
  python_version: string
  created_at: number
  last_used?: number
  installed: { distribution: string; resolved_version: string }[]
}

/**
 * 项目环境**没能**自动接手时的结构化原因。四种情况用户要做的事完全不同，
 * 混成一句「缺少依赖包」等于把可执行的出路藏起来。
 */
export interface ProjectEnvFailure {
  /** project_env_not_found / project_env_module_missing /
   *  project_env_no_matplotlib / project_env_unsupported_python /
   *  project_env_unusable / project_env_already_attempted /
   *  environment_confirmation_required */
  code: string
  module: string
  venv: string
  candidates: string[]
  python_version: string
  /** 第二层的体检表（ADR 0044）：这台机器上已有的解释器各是什么结论 */
  system?: SystemInterpreterProbe[]
  /**
   * `code === 'environment_confirmation_required'`（ADR 0114）：项目自己的环境体检通过、缺的包也在里面——
   * 这是建议不是决定，用户点一次才采用（候选按钮用 `candidates`）。路径不在公开投影里。
   */
  recommended?: { venv: string; id?: string; generation?: string; script?: string }
}

/** 一个系统解释器的体检结论（只有结论字段，没有体检脚本的原始输出） */
export interface SystemInterpreterProbe {
  python: string
  source: string
  ok: boolean
  code: string
  support: string
  python_version: string
  matplotlib_version: string
  requested_module_ok: boolean | null
}

export interface EngineEnvironment {
  ok: boolean
  python: string | null
  source: EngineSource
  matplotlib: string | null
  /** true = 用的是 Tavotto 自建的 venv，而非用户自己的 */
  managed: boolean
  /** true = 用的是随安装包附带的内置环境（装完即用，不联网） */
  bundled: boolean
  runtime: BundledRuntime
  state: 'idle' | 'running' | 'done' | 'failed'
  /** 引擎 bootstrap 的尝试身份（单调递增，0 = 从没装过）；老后端没有 */
  attempt?: number
  /** 后端进程身份（重启即变）：`attempt` 只在同一个 boot 内可比 */
  boot?: string
  /** ok=false 时才有：能不能替用户装一个 */
  can_install?: boolean
  base_python?: string | null
  /** ok=false 时的机器可读原因（bundled_runtime_missing / …） */
  code?: string
  base_error?: string | null
  error?: string | null
  /** ?probe= 时才有：各包实测 import 到的版本，null = import 不到 */
  imports?: Record<string, string | null>
  /** ?probe= 时 Conda 激活取环境失败（瞬时）：没有 `imports`，`code` 为 `conda_launcher_unavailable` */
  imports_error?: { code: string; detail: string }
  /** 当前项目那一份（没打开项目时是 `{ open: false }`） */
  project?: ProjectEnvironment
}

export interface BootstrapProgress {
  state: 'idle' | 'running' | 'done' | 'failed'
  log: string
  error: string | null
  /** 尝试身份（`engine.bootstrap` 事件 / 环境状态 / install 响应都带）；老后端没有 */
  attempt?: number
  /** 后端进程身份（重启即变）：`attempt` 只在同一个 boot 内可比；老后端没有 */
  boot?: string
}

export const fetchEngineEnvironment = (probe?: boolean) =>
  jsonFetch<EngineEnvironment>(
    `/api/engine/environment${probe ? '?probe=1' : ''}`)

export const installEngineEnvironment = () =>
  jsonFetch<{ started?: boolean } & BootstrapProgress>(
    '/api/engine/environment/install', { method: 'POST' })

export const setEngineEnvironment = (python: string | null) =>
  jsonFetch<EngineEnvironment>('/api/engine/environment', {
    method: 'PATCH',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ python }),
  })

/**
 * 只为**当前项目**指定渲染解释器（ADR 0018）。`null` = 清除，回到默认链条。
 *
 * 与 `setEngineEnvironment` 的区别就是作用域：那个写全局设置，会连带改变
 * 别的项目；这个只影响当前项目，且存的是项目相对路径（项目挪走仍然有效）。
 */
export const setProjectEnvironment = (python: string | null, module?: string) =>
  jsonFetch<{ ok: boolean; project: ProjectEnvironment }>('/api/engine/environment', {
    method: 'PATCH',
    headers: { 'Content-Type': 'application/json' },
    // `module` 只在「从依赖修复面板采用系统解释器」时带（ADR 0044）：后端
    // 体检连缺的那个包一起验，并把「为什么这个项目用了系统 Python」记下来。
    body: JSON.stringify(module ? { scope: 'project', python, module } : { scope: 'project', python }),
  })

/**
 * 为当前项目改用依赖弹窗里列出的用户环境（ADR 0079）：只交 id，路径由后端自己的发现结果换回，
 * 之后与手填路径走同一次体检。`script` 让后端按同一份发现（含项目线索）找这个 id。
 */
/**
 * 明确的环境检查（ADR 0114 §一）：只对被点名范围里的候选运行健康探测。**检查 ≠ 采用**——这里不写项目设置。
 * 回更新后的建议；`checked` / `skipped` 是这一次的账（候选数 / 总时限 / 取消）。
 */
export const checkProjectEnvironment = (opts?: {
  script?: string
  candidates?: string[]
  scope?: 'project' | 'machine' | 'all'
  includeLoginShell?: boolean
  /** 顺带量覆盖度：显式给 import 名，或 `coverage: true` 由后端从 `script` 静态算出。**会真 import = 执行包的 `__init__`** */
  modules?: string[]
  coverage?: boolean
}) =>
  jsonFetch<{
    checked: string[]
    skipped: { id: string; reason: 'limit' | 'deadline' | 'cancelled' }[]
    cancelled: boolean
    /** 这一次实际做了什么的账；`side_effect_free` 恒为 false——授权的检查不宣称无副作用 */
    executed?: {
      ran_user_code: boolean
      candidate_interpreters: number
      imported_modules: string[]
      may_run_package_init: boolean
      /** 有候选的体检起了子进程却没拿到完整结果（超时 / 崩溃 / 输出读不出）：`imported_modules` 因此可能少报，别当「没跑」 */
      incomplete: boolean
      side_effect_free: false
    }
    coverage?: { modules: string[]; dropped: number }
    recommendation: EnvRecommendation
  }>('/api/engine/environment/check', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({
      ...(opts?.script ? { script: opts.script } : {}),
      ...(opts?.candidates ? { candidates: opts.candidates } : {}),
      ...(opts?.scope ? { scope: opts.scope } : {}),
      ...(opts?.includeLoginShell ? { include_login_shell: true } : {}),
      ...(opts?.modules ? { modules: opts.modules } : {}),
      ...(opts?.coverage ? { coverage: true } : {}),
    }),
  })

export const cancelProjectEnvironmentCheck = () =>
  jsonFetch<{ cancelled: boolean }>('/api/engine/environment/check', { method: 'DELETE' })

/**
 * 在环境建议上点「使用」（ADR 0114 §四）：交回候选 id 与看到建议那一刻的环境代，后端用自己的枚举换回路径、
 * 现场再体检、通过才记成用户的明确决定。环境在这期间被重建 → 409 `environment_changed`；全局解释器压着 → 409
 * `environment_locked`。
 */
export const adoptEnvironmentCandidate = (
  candidate: Pick<EnvCandidate, 'id' | 'generation'>,
  script?: string,
  module?: string,
) =>
  jsonFetch<{ ok: boolean; project: ProjectEnvironment }>('/api/engine/environment', {
    method: 'PATCH',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({
      scope: 'project',
      candidate: candidate.id,
      expected_generation: candidate.generation,
      ...(script ? { script } : {}),
      // 依赖修复卡采用时带上缺的那个包：后端连它一起体检（与手填路径同一个 `module` 语义）
      ...(module ? { module } : {}),
    }),
  })

export const setProjectUserEnvironment = (id: string, script: string) =>
  jsonFetch<{ ok: boolean; project: ProjectEnvironment }>('/api/engine/environment', {
    method: 'PATCH',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ scope: 'project', user_environment: id, script }),
  })

/** worker 报「脚本要读的文件不存在，且说得出是哪个」（ADR 0106）的稳定码 */
export const MISSING_INPUT_CODE = 'missing_input'
/**
 * 在途的工作按旧改指表跑、落地前表已经变了（后端 `inputremap.ERROR_CHANGED`，ADR 0106 §五）：
 * **可重试**，不是失败——渲染当 stale 重排，试运行重跑一次。后端代次是唯一权威（也覆盖别的窗口改的表）。
 */
export const INPUT_REMAP_CHANGED_CODE = 'input_remap_changed'

/**
 * 缺的东西是怎么被脚本用到的：`open` 改指救得回来；`probe`（exists / listdir）、`glob` 与 `native`
 * （h5py / netCDF 这类 C++ 读取器，ADR 0110）救不回来——它们的出口是经确认改写脚本里那串路径
 */
export type MissingInputVia = 'open' | 'probe' | 'glob' | 'native'

/** 改指表救不回、只能改写脚本的几档（与后端 `inputremap.VIAS_NEED_REWRITE` 同一份） */
export const VIAS_NEED_REWRITE: readonly string[] = ['probe', 'glob', 'native']

/** 那条路径要的是什么（后端 `inputremap.PROBE_KIND_OF`）：`dir` 只能指认文件夹（`listdir` / `iterdir` 问的） */
export type MissingInputProbeKind = 'dir' | 'file' | 'any'

export interface MissingInputItem {
  /** 脚本里写的原串（用户自己的路径，不翻译） */
  path: string
  absolute: boolean
  via: MissingInputVia | string
  /** 老后端不给 → 按 `any` */
  probe_kind?: MissingInputProbeKind | string
}

/** 「指认数据位置」对话框的载荷（ADR 0106，后端 `inputremap.payload_for`） */
export interface MissingInputOffer {
  script: string
  /** worker 说得出缺的是哪一串时有；「脚本跑完没出图」时为 null，以 `others[0]` 为主 */
  requested: string | null
  absolute: boolean
  via: MissingInputVia | string
  /** 主条目要的是什么（`requested` 那一串；没有时看 `others[0]` 自己的） */
  probe_kind?: MissingInputProbeKind | string
  /** 脚本里写着、此刻哪儿都找不到的其它路径（这次指认可能顺带修好） */
  others: MissingInputItem[]
  /** 以前指认过的位置就接得上，只是这一处刚知道：不必再问，直接重跑（ADR 0259） */
  linked?: boolean
  /**
   * native 运行读不到这条绝对路径、而用户之前指认过这份数据时，后端给的「复制到脚本要的位置」提议（ADR 0173）。
   * `source` = 用户指认的那份；`target` = 脚本要读的路径；`dir` = 要写进的目录（`dir_name` 是它的末段）。
   */
  copy?: MissingInputCopy
}

export type MissingInputCopyState = 'ask' | 'denied' | 'macos_protected' | 'auth_failed'

export interface MissingInputCopy {
  state: MissingInputCopyState
  /** 服务端存下的不透明令牌：点复制时只回它，请求里没有任何路径（ADR 0173） */
  token: string
  source: string
  target: string
  dir: string
  dir_name: string
  /** macOS 受保护位置的类别（`volume` 另带 `protected_name`）；只给 `macos_protected` 那一档说名字用 */
  protected_kind?: 'desktop' | 'documents' | 'downloads' | 'icloud' | 'volume'
  protected_name?: string
  /** 注定复制不成时的原因（源不是文件 / 父目录不存在）：只用于诊断，卡片不说 */
  reason?: string
}

export interface InputRemapRule {
  kind: 'prefix' | 'file'
  /** 脚本那一侧（相对或绝对；`''` = 任意相对路径） */
  from: string
  /** 本机上用户指认的位置 */
  to: string
  added_at?: number | null
  target_exists?: boolean
}

export interface InputRemapState {
  rules: InputRemapRule[]
  /** 改指表此刻的代次（只增不减、跨后端重启也单调）：前端按它去重作废（ADR 0106 §五） */
  generation: number
}

/** Exact frozen scope supplied by the preparation plan, never inferred from argv. */
export interface InputDeclarationScope {
  script: string
  cwd_mode: WorkdirMode
  run_config: string | null
}

export interface InputDeclarationState {
  version: 1
  /** Whole settings-store CAS; distinct from a plan's selection revision. */
  revision: string | null
  declarations: {
    scope: InputDeclarationScope
    files: string[]
    remaps: string[]
    /** Opt-in row identity from the same settings snapshot; not the write CAS. */
    selection_revision?: string
  }[]
}

export interface PreparationInputDeclaration {
  version: 1
  scope: InputDeclarationScope | null
  selection_revision: string | null
  input_remap_generation: number | null
  unavailable_reason: null | 'sensitive_run' | 'scope_unknown' | 'not_script'
  /** Only actual capture evidence for this plan's exact selection. */
  captured_inputs: { version: 1; revision: string } | null
}

export const fetchInputRemap = async (pj: string, signal?: AbortSignal): Promise<InputRemapState> => {
  const result = await jsonFetch<{ ok: boolean; input_remap: InputRemapState }>(
    '/api/engine/input-remap', { signal, cache: 'no-store' }, pj,
  )
  return result.input_remap
}

export const fetchDeclaredInputs = async (pj: string, signal?: AbortSignal): Promise<InputDeclarationState> => {
  const result = await jsonFetch<{ ok: boolean; input_declarations: InputDeclarationState }>(
    '/api/engine/input-declarations?include_selection_revisions=1', { signal, cache: 'no-store' }, pj,
  )
  return result.input_declarations
}

/** Normalize only the selected existing file, using the server's project containment authority. */
export const resolveDeclaredInputProjectFile = async (path: string, pj: string, signal?: AbortSignal): Promise<string> => {
  const result = await jsonFetch<{ ok: boolean; project_file: string }>(
    `/api/engine/input-declarations?project_file=${encodeURIComponent(path)}`,
    { signal, cache: 'no-store' }, pj,
  )
  return result.project_file
}

export const declareInputs = async (
  body: InputDeclarationScope & {
    files: string[]
    remaps?: string[]
    expected_revision: string | null
    expected_remap_generation?: number
  },
  pj: string,
  signal?: AbortSignal,
): Promise<InputDeclarationState> => {
  const result = await jsonFetch<{ ok: boolean; input_declarations: InputDeclarationState }>(
    '/api/engine/input-declarations',
    { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body), signal }, pj,
  )
  return result.input_declarations
}

export const removeDeclaredInputs = async (
  body: InputDeclarationScope & { expected_revision: string | null },
  pj: string,
  signal?: AbortSignal,
): Promise<InputDeclarationState> => {
  const result = await jsonFetch<{ ok: boolean; input_declarations: InputDeclarationState }>(
    '/api/engine/input-declarations',
    { method: 'DELETE', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body), signal }, pj,
  )
  return result.input_declarations
}

/** 用户指认了数据位置：后端推一条规则、按项目记住、关掉该项目的会话（ADR 0106） */
export const addInputRemap = (requested: string, chosen: string, chosenKind: 'file' | 'dir' | 'auto') =>
  jsonFetch<{ ok: boolean; rule: InputRemapRule; input_remap: InputRemapState }>(
    '/api/engine/input-remap',
    {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ requested, chosen, chosen_kind: chosenKind }),
    },
  )

export interface InputCopyResult {
  ok: true
  state: 'done' | 'exists' | 'denied' | 'macos_protected' | 'auth_failed'
  target?: string
  via?: 'normal' | 'elevated'
  reason?: string
  protected_kind?: MissingInputCopy['protected_kind']
}

/**
 * 把用户指认过的数据复制到脚本要读的原路径（ADR 0173）。路径与源都由后端自己决定，请求里只有提议令牌。
 * `elevate` 只在用户点了「授权后复制」时为 true；`done` / `exists` 之后前端直接重跑。
 */
export const copyInputData = (token: string, elevate = false) =>
  jsonFetch<InputCopyResult>('/api/engine/input-copy', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ token, elevate }),
  })

/** c3 的主按钮：打开 macOS「完全磁盘访问」面板（后端按固定地址拉起，页面没有 opener 权限） */
export const openFullDiskAccessSettings = () =>
  jsonFetch<{ ok: boolean; opened: boolean }>('/api/engine/input-copy/privacy-settings', { method: 'POST' })

/** 删一条改指规则：删了就回到「找不到就报错」 */
export const removeInputRemap = (kind: InputRemapRule['kind'], from: string) =>
  jsonFetch<{ ok: boolean; input_remap: InputRemapState }>('/api/engine/input-remap', {
    method: 'DELETE',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ kind, from }),
  })

// ---------------------------------------------------------------------------
// 经确认改写脚本里的数据路径（ADR 0110）与脚本备份（共享底座，ADR 0094 之后复用）

/** 改动的一行：后端生成、前端只渲染（不在前端拼 diff） */
export interface ScriptEditRow {
  line: number
  before: string
  after: string
}

/** 某个对得上的常量为什么没改（后端 `scriptedit.SKIP_REASONS` 闭集） */
export type ScriptEditSkipReason =
  | 'fstring'
  | 'concatenated'
  | 'multiline'
  | 'context'
  | 'rule_mismatch'
  | 'target_missing'
  | 'unrepresentable'
  | 'encoding'

export interface ScriptEditSkipped {
  line: number
  /** 脚本里写的原串（用户自己的路径，不翻译） */
  value: string
  reason: ScriptEditSkipReason | string
}

export interface ScriptEditPreview {
  ok: boolean
  /** 一次性确认令牌：绑定这个浏览器会话，单次、十分钟 */
  token: string
  script: string
  /** 要改的那个文件的完整路径（含卷名）：确认界面上醒目地写出来 */
  script_abs: string
  rows: ScriptEditRow[]
  edits: { line: number; before: string; after: string; value_before: string; value_after: string }[]
  skipped: ScriptEditSkipped[]
  encoding: string
  backups: { project: string; mirror: string }
  /** 脚本受不受 git 管；没有 git / 不在仓库里是 null */
  git: { tracked: boolean; dirty: boolean } | null
  /** 同目录里列着这个脚本的校验清单（改完校验值会变） */
  checksums: string[]
}

export type ScriptBackupState = 'current' | 'before' | 'changed'

export interface ScriptBackup {
  id: string
  kind: 'input_path' | 'restore' | string
  script: string
  created: number
  pristine: boolean
  /** 磁盘此刻：就是改后那份 / 改前那份（从未生效或已复原）/ 之后又被改过 */
  state: ScriptBackupState
  /** 列表算 `state` 那一刻磁盘上脚本的 sha256（读不到为 null）；复原时原样带回，后端锁里核对 */
  current_sha256?: string | null
  /** 「只撤销那几处」此刻能不能做（后端按复原同一个判据算；只在 `changed` 时可能为 true） */
  undoable?: boolean
  edits?: ScriptEditPreview['edits']
  layout?: string
}

/** 生成改写预览：脚本一个字节都不改（ADR 0110 §六） */
export const previewInputPathEdit = (
  script: string,
  entry: string,
  chosen: string,
  chosenKind: 'file' | 'dir' | 'auto',
  signal?: AbortSignal,
) =>
  jsonFetch<ScriptEditPreview>('/api/script-edit/input-path/preview', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ script, entry, chosen, chosen_kind: chosenKind }),
    signal,
  })

/** 用户勾选确认之后：两处备份 → 原子替换（令牌只在这个窗口的会话里有效） */
export const commitScriptEdit = (token: string) =>
  jsonFetch<{ ok: boolean; script: string; backup: ScriptBackup; durable?: boolean }>('/api/script-edit/commit', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ token }),
  })

export interface FigureStylePreview {
  token: string
  script_abs: string
  written: number
  skipped: { gid: string; prop: string; reason: string }[]
  diff: string[]
  backups: string[]
  git: ScriptEditPreview['git']
  checksums: string[]
}

export const previewFigureStyle = (
  selection: { layout: string; revision: string; canvas_id: string; panel_id: string; working_doc_id: string },
  pj: string | null,
) =>
  jsonFetch<FigureStylePreview>('/api/script-edit/figure-style/preview', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(selection),
  }, pj)

export const commitFigureStyle = (token: string, pj: string | null) =>
  jsonFetch<{
    ok: boolean; revision: string; working_revision: string | null; backup_id: string; script_revision: string
  }>(
    '/api/script-edit/figure-style/commit', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ token, confirmed: true }),
    }, pj,
  )

/** 本项目（或某个脚本）改写前留下的备份，新的在前 */
export const listScriptBackups = (script?: string) =>
  jsonFetch<{ ok: boolean; backups: ScriptBackup[] }>(
    script ? `/api/script-backups?script=${encodeURIComponent(script)}` : '/api/script-backups',
  )

/** 复原：`full` 整份换回；`undo_edits` 只撤销那几处路径（之后的其它修改保留）。两种都先备份此刻的版本 */
/** `expectedSha256`：界面按哪一版给的按钮（列表里的 `current_sha256`）——磁盘之后又变了，后端拒（`script_restore_stale`） */
export const restoreScriptBackup = (
  backupId: string,
  mode: 'full' | 'undo_edits',
  expectedSha256: string | null | undefined,
  pj?: string | null,
  workingDocId?: string,
) =>
  jsonFetch<{
    ok: boolean; script: string; unchanged?: boolean; durable?: boolean;
    layout?: { name: string; revision: string; working_revision: string | null }
  }>('/api/script-backups/restore', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({
      backup_id: backupId, mode, expected_sha256: expectedSha256 ?? null,
      ...(workingDocId ? { working_doc_id: workingDocId } : {}),
    }),
  }, pj)

/** 只为**当前项目**切 safe worker 的工作目录模式（ADR 0047）。改了后端会关掉该项目的会话。 */
export const setProjectWorkdir = (mode: WorkdirMode) =>
  jsonFetch<{ ok: boolean; workdir: WorkdirState; project: ProjectEnvironment }>(
    '/api/engine/workdir',
    {
      method: 'PATCH',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ mode }),
    },
  )

/**
 * 「修复权限」（Windows，ADR 0153 修订 2026-10-30）：失败卡 `import_folder_unreadable` 的 `params.repair_token`
 * 是服务端一次性的不透明令牌；接口只收它，路径不出后端。用户在 UAC 上取消 / 没拿到管理员权限 / 修复没成功都以
 * 稳定 code 抛 `ApiError`（文案走 `backendErrorText`）。成功后调用方负责重跑脚本。
 */
export const repairImportFolder = (token: string) =>
  jsonFetch<{ ok: boolean; repaired: boolean }>('/api/engine/folder-repair', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ token }),
  })

/**
 * 「跳过这个文件夹」（ADR 0154）：失败卡 `import_folder_abi_mismatch` 的 `params.ignore_token` 是服务端的不透明令牌，
 * 接口只收它，路径不出后端。后端记住「这个项目别让脚本去那个文件夹 import」并关掉这个项目的会话；成功后调用方负责重跑脚本。
 */
export const ignoreImportFolder = (token: string) =>
  jsonFetch<{ ok: boolean; path_ignore: { paths: string[] } }>('/api/engine/path-ignore', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ token }),
  })

// ---------------------------------------------------------------------------
// 受控依赖修复（ADR 0019）
//
// 两步，刻意分开：先 plan（说清楚装什么、装到哪、会不会改你的环境），用户点
// 确认之后才 install。**install 的请求体里只有 plan_id**——装什么不由那次请求
// 说了算，否则一个构造出来的请求就能把「装 lmfit 到项目环境」换成别的事。
// ---------------------------------------------------------------------------
/** 一个可安装的需求（后端解析出来的，前端不自己拼包名） */
export interface DependencyRequirementInfo {
  import_name: string
  distribution: string
  specifier: string
  requirement: string
  /** project_declared / curated / user_specified —— 没有「猜的」这一档 */
  resolution_source: 'project_declared' | 'curated' | 'user_specified' | ''
  confidence: string
  installable: boolean
}

/**
 * 安装目标的种类（后端 `deprepair.TARGETS`）。`configured_interpreter` = 用户为这个项目选的、在项目之外的 Python
 * （ADR 0019 2026-11-15 修订）：原地装、改用户环境，与 `project_venv` 同为要明确确认的一类
 */
export type RepairTargetKind = 'project_venv' | 'tavotto_managed' | 'configured_interpreter'

/** 一个可选的安装目标 */
export interface DependencyTarget {
  /**
   * `system_interpreter`（ADR 0044）不是安装目标：这台机器上已有的解释器里
   * 已经装着那个包，采用它一个字节都不装——走项目环境 PATCH，不走 plan。
   */
  kind: 'project_venv' | 'tavotto_managed' | 'configured_interpreter' | 'system_interpreter'
  /** 项目相对路径（项目 venv 才有） */
  venv: string
  /** 项目 venv 是项目相对路径；系统解释器是项目外的绝对路径（它本来就不跟项目走） */
  python: string
  /**
   * 确认模式下「改用项目自己的环境」这一类目标才有：看到建议那一刻的候选 id 与环境代。采用必须把这一对
   * 原样交给 `PATCH /api/engine/environment`（`candidate` + `expected_generation`），环境在这期间被重建 → 409。
   * 没有它的目标是用户手边的机器解释器，按路径采用。
   */
  candidate?: { id: string; generation: string }
  /** true = 会修改用户自己的环境，界面必须说清楚 */
  modifies_user_environment: boolean
  creates_environment: boolean
  /** null = 还不知道（后端正在探基础解释器），界面照常列出来 */
  available: boolean | null
  reason: string
  /** 系统解释器才有：体检当时的事实，界面据此显示「Python 3.12」 */
  python_version?: string
  matplotlib_version?: string
  /** verified / unverified_but_compatible（unsupported 的不会成为目标） */
  support?: string
  /**
   * 受管目标才有（U05，ADR 0063）：这台机器没有可用的基础解释器、而本目标提供私有 Python 时，
   * 这次授权**包含先下载它**——`download_bytes` 界面必须说出口（`cached` 时为 0、不联网）。
   */
  private_python?: PrivatePythonOffer | null
  /** 受管目标才有：最近一代装完 worker 自检没过——装到它里面也用不了，界面不再把它当主按钮 */
  selftest_failed?: boolean
}

/** 「先准备私有 Python」段：版本 / 目标 / 体积 / 来源域名，没有机器路径 */
export interface PrivatePythonOffer {
  id: string
  version: string
  target: string
  download_bytes: number
  source_host: string
  required: boolean
  cached: boolean
  network_required: boolean
  /**
   * 这份 Python 从哪来：`bundled` = 安装包里自带、`cached` = 数据目录里已有校验过的一份（两者都不下载）、
   * `download` = 这次要下载 `download_bytes`。老后端没有这个字段：按 `cached` 推（`privatePythonOrigin`）
   */
  origin?: 'bundled' | 'cached' | 'download'
}

/**
 * 私有 Python 的来源（一键修复的披露只看它）。字段缺失（老后端）时按下载处理——只有 `cached` 明说已在
 * 才不说下载（那时 `download_bytes` 是 0，说「下载约 1 MB」就是替后端撒谎）
 */
export function privatePythonOrigin(p: PrivatePythonOffer): 'bundled' | 'cached' | 'download' {
  return p.origin ?? (p.cached ? 'cached' : 'download')
}

/**
 * 「这台机器上有一个装了那个包的 Python，但 Tavotto 没采用」（ADR 0044）。
 * 用户手边那套环境为什么被跳过，界面要说出来——否则他只看到「缺包，要不要
 * 建一个新环境」，而他的 `/usr/bin/python3` 像是被无视了。
 */
export interface SystemInterpreterRejection {
  python: string
  /** project_env_unsupported_python / project_env_no_matplotlib / project_env_unusable */
  code: string
  python_version: string
}

/**
 * 「这个缺的包能怎么修」。`requirement` 为 null = 解析不出可信包名，
 * 那时**不给一键安装**，只给「指定安装包…」与「选择其他 Python」。
 */
export interface DependencyRepairOffer {
  import_name: string
  /** 哪个脚本缺的（项目相对路径）——创建计划时要把它交回去 */
  script: string
  requirement: DependencyRequirementInfo | null
  targets: DependencyTarget[]
  rounds_remaining: number
  managed?: ManagedEnvironment
  /** 探到了但不合格的系统解释器（老服务端没有这个字段） */
  system_rejected?: SystemInterpreterRejection[]
  /** 缺的是已知装不了的包（例 ROOT，后端 `depresolve.NOT_PIP_INSTALLABLE`）：此时 `requirement` 为 null，要用户自己的环境；界面不给安装 */
  not_pip_installable?: { label: string; hint: string }
  /** 支持的 Python 次版本范围（`docs/support-matrix.json` 的运行时镜像）；文案不手写版本号 */
  python_supported: { min: string; max: string }
  /** dependency_unresolved / dependency_repair_rounds_exhausted / dependency_interpreter_pinned */
  code?: string
  /**
   * 全局显式解释器正在生效（#465）：`targets` 为空，装进任何目标都不会被用。
   * `source` 决定出口——`configured` / `managed_venv` 可以在这里一键清掉，
   * `env_override` 只能让用户清环境变量后重启。
   */
  pinned?: InterpreterPin
}

/** 正在生效的全局显式解释器（#465）：offer / plan 400 / 安装失败事件三处同一形状 */
export interface InterpreterPin {
  python: string
  source: EngineSource
  variable?: string
}

/** 后端发出来的安装计划。`plan_id` 是这次授权的凭据，不可猜、有有效期。 */
export interface DependencyRepairPlan extends DependencyRequirementInfo {
  plan_id: string
  /** 这次授权真正要装的全部包（规范串）：新建第一代时多于用户点的那一个；老后端没有这个字段 */
  requirements?: string[]
  target_kind: RepairTargetKind
  /** 这份计划的影响摘要（执行请求必须回显它；老后端没有） */
  impact_digest?: string
  python: string
  creates_environment: boolean
  modifies_user_environment: boolean
  network_required: boolean
  expires_at: number
  /** This authorization also downloads a complete private Python before creating the environment. */
  private_python?: PrivatePythonOffer | null
}

/** 安装进度。前端**按 state 换文案，不解析日志**。 */
/**
 * `deprepair.DIST_REASONS` 的镜像（Import Origin PR6；顺序也比，`tests/test_import_origin_ui_facts.py` 钉两侧相等）：
 * 装后「发行包与版本」核验没过的原因。是进度终态上的**结构化 detail**，不是发布的错误码（错误码仍是 `dependency_import_still_failed`）。
 */
export const DIST_FAILURE_REASONS = [
  'distribution_not_installed',
  'distribution_version_mismatch',
  'distribution_does_not_provide_import',
  'distribution_unverifiable',
] as const
export type DistFailureReason = (typeof DIST_FAILURE_REASONS)[number]

export interface DependencyProgress {
  plan_id: string
  state: 'idle' | 'preparing' | 'downloading_python' | 'creating_env' | 'installing' | 'verifying' | 'done' | 'failed' | 'cancelled'
  log: string
  error: string | null
  code: string
  import_name?: string
  distribution?: string
  target_kind?: string
  script?: string
  /** 联合准备（U04）的进度带 `flow: 'joint'` 与整份需求；过了提交点带 `committed: true` */
  flow?: 'joint'
  requirements?: string[]
  committed?: boolean
  result?: {
    /** 私有 Python 供应中（`downloading_python`）：阶段与字节数（U05）；之后的状态沿用上一条 result，不能单看它 */
    download?: { stage: string; done_bytes: number; total_bytes: number }
    /** 供应中的那份私有 Python（#743：带 `origin`，界面据此判「在下载」还是「在准备自带的那份」） */
    private_python?: Partial<PrivatePythonOffer> | null
    python?: string
    version?: string
    distribution?: string
    generation?: string
    activated?: boolean
    installed?: Record<string, string>
  } | null
  /** state = failed 且 code = dependency_interpreter_pinned 时：租约里复查到的那条固定 */
  pinned?: InterpreterPin
  /**
   * 单包修复的终态（failed / cancelled）：同一个需求这一轮还能不能再装。pip 跑成之后才取消 / 失败的为
   * false（再形成计划必然 `dependency_already_attempted`），界面不给「重试」。老服务端没有这个字段。
   */
  retryable?: boolean
  /** 连不上默认包源、这次改用了 PyPI 镜像：镜像地址（此后每个快照都带；没用镜像时没有这个键） */
  pypi_mirror?: string
  /** 终态 failed 且 code 是联网类（下载失败 / 超时）时的原因：官方源和镜像都没连上 / 用户自配的源连不上；说不清时没有这个键 */
  net_cause?: 'official_and_mirror' | 'user_source'
  /**
   * 终态 failed 且 `code = dependency_import_still_failed`、是装后「发行包与版本」核验没过时：原因码（`DIST_FAILURE_REASONS` 的子集，
   * 去重）。只有码、没有名字；普通 import 失败没有这个键。界面据此按原因分别说人话，不解析 `error` 文案
   */
  dist_reasons?: DistFailureReason[]
  /** 终态 failed 且 `code = dependency_not_found`：pip 找不到的那个包（分发名 / 来自哪个 import / 哪份声明文件，相对项目路径）。认不出名字时没有这个键 */
  not_found?: { name?: string; import_name?: string; source?: string }
}

export const createDependencyPlan = (body: {
  module: string
  script: string
  target: RepairTargetKind
  distribution?: string
}) =>
  jsonFetch<{ plan: DependencyRepairPlan }>('/api/engine/dependency/plan', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body),
  })

/** 执行单包修复计划：`impactDigest` 必填，是用户看到的那份影响的摘要（对不上后端回 409 dependency_impact_changed） */
export const installDependencyPlan = (planId: string, impactDigest: string) =>
  jsonFetch<{ started: boolean } & DependencyProgress>('/api/engine/dependency/install', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ plan_id: planId, impact_digest: impactDigest }),
  })

export const cancelDependencyPlan = (planId: string) =>
  jsonFetch<{ cancelling: boolean }>('/api/engine/dependency/cancel', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ plan_id: planId }),
  })

// ---------------------------------------------------------------------------
// 联合依赖准备（统一实施包 U04，ADR 0061）
//
// 起第一个 worker 之前后端看一眼：脚本开跑要的第三方包目标环境里缺不缺、缺的能不能一次
// 装全。能就以 `dependency_preparation_required` 回来——**不是错误块，是一次授权**：整份计划
//（装什么 / 约束什么 / 装到哪 / 会不会改用户环境 / 认不出的 import）都在载荷里。与单包修复
// 同一条纪律：先绑定计划（不装）再只发 plan_id 执行；进度同一条 SSE `engine.dependency`。
// ---------------------------------------------------------------------------
export const DEPENDENCY_PREPARATION_CODE = 'dependency_preparation_required'

/**
 * `depplan.BLOCK_REASONS` 的镜像（顺序也比；`tests/test_dependency_plan.py` 钉两侧相等）。`blocked` 的理由闭集：
 * 每一条都有用户能做的下一步（ADR 0061 §三），文案在 errors.json 的 `dependencyBlocked_<code>`。
 * 来源未定（多发行包 / editable / 本地 / Conda / 无元数据 / 导入失败）**不是**新的 blocked 理由，见 `JOINT_ORIGIN_REASONS`。
 */
export const JOINT_BLOCK_CODES = [
  'dependency_declaration_unsupported',
  'dependency_conflict',
  'dependency_hashes_incomplete',
  'dependency_target_unavailable',
  'dependency_scope_conflict',
] as const
export type JointBlockCode = (typeof JOINT_BLOCK_CODES)[number]

/**
 * `depplan.ORIGIN_REASONS` 的镜像（Import Origin PR4；顺序也比）。`JointDependencyPlan.origins[].reason`：这个 import
 * 为什么没有可信的安装名。是**结构化 detail**，不是发布的错误码、不是 `blocked` 理由；前端只读它们做展示。
 */
export const JOINT_ORIGIN_REASONS = [
  'distribution_unresolved',
  'module_origin_ambiguous',
  'editable_dependency_not_reproducible',
  'installed_source_not_reproducible',
  'conda_package_not_pypi',
  'unverified',
  'module_import_failed_in_target_environment',
] as const
export type JointOriginReason = (typeof JOINT_ORIGIN_REASONS)[number]

/** `JointDependencyPlan.origins[]`：`unknown` 里每个名字的来源状态（后端 `depplan._origin_entry`；不带路径与文件内容） */
export interface JointOrigin {
  import_name: string
  bucket: 'third_party' | 'unknown'
  /** 表 / 声明里的候选发行包名（可能为空；不是安装授权） */
  distribution: string
  reason: JointOriginReason
  /** `importscan` 的 `resolution_status`（resolved / ambiguous / unverified / unresolved / unsupported） */
  resolution_status: string
  /** `distmeta` 的发行包状态（installed_confirmed / module_origin_ambiguous / … / 空 = 没量） */
  distribution_status: string
  origin_kind: string
  /** 已装提供者的来源（index / editable / local_path / local_archive / vcs / url / conda / 空） */
  provenance: string
  /** 候选发行包名（规范化、≤ 8 个） */
  candidates: string[]
  /** PR3 覆盖度缓存里目标解释器对它的模块状态（found / not_found / import_error / … / 空 = 没量过） */
  coverage: string
  /**
   * 预填（Import Origin PR5b，维护者裁决 C1）：只有「纯粹的表外名」才有——规范化的 import 名。**不是可信来源**、不进
   * requirements、不自动装：确认界面输入框里的初始值，用户接受（可改）后作为 `user_specified` 提交（`createJointDependencyPlan`）。
   * 没有这个字段 = 不给预填（curated 已有映射 / 撞上 curated 名或易混名 / 有别的来源证据 / 环境没读全）
   */
  suggested_distribution?: string
  /** 已知装不了的包（后端 `depresolve.NOT_PIP_INSTALLABLE`，例 ROOT）：内置 Python 装不了，要用户自己装有它的环境。不预填、不送 pip */
  not_pip_installable?: { label: string; hint: string }
  /** 脚本把这些目录加进了 `sys.path`、里面却没有这个模块：本地模块缺失，不是缺 PyPI 包。不预填、不送 pip */
  local_module_missing?: { search_dirs: string[] }
}

/**
 * `JointDependencyPlan.user_specified[]`：用户指定、**未经可信来源核实**的需求（后端 `depplan.JointPlan.user_specified`；
 * 只在有时出现）。`missing` / `requirements` 里同一条的 `resolution_source` 是 `user_specified`。
 */
export interface JointUserSpecified {
  import_name: string
  distribution: string
  specifier: string
  requirement: string
  resolution_source: 'user_specified'
  /** 恒为 false：包名是用户给的，没有经 project_declared / curated 核实 */
  verified_source: false
}

/** `depplan.JointPlan.to_payload()`：只读的联合计划（后端算的，不含机器路径） */
export interface JointDependencyPlan {
  plan_version: number
  status: 'nothing_needed' | 'ready' | 'blocked'
  target_kind: RepairTargetKind
  script: string
  /** 脚本开跑就要的第三方 import（无条件） */
  needed: { module: string; distribution: string; resolution_source: string; via: string[] }[]
  /** needed 里目标环境没有的 */
  missing: {
    import_name: string
    distribution: string
    resolution_source: string
    declared: boolean
    specifiers: string[]
    via: string[]
    /** 来源状态（可选，只在有话可说时出现）：多发行包的 `module_origin_ambiguous` 等 */
    resolution_status?: string
    distribution_status?: string
  }[]
  satisfied: {
    import_name: string
    distribution: string
    installed_version: string
    matches_declared: boolean
    /** 装着的发行包与表 / 声明里的名字不同时（`cv2` 装的是 headless）：表里的那个 */
    mapped_distribution?: string
    resolution_status?: string
    distribution_status?: string
  }[]
  /** 无条件 import 却没有可信安装名的（映射不到 / 多发行包 / editable / 本地 / Conda / 无元数据 / 导入失败）：永远不装、不猜，原因见 `origins` */
  unknown: string[]
  /** `unknown` 里每个名字的来源状态（PR4）；名字集合与 `unknown` 恒等。被用户指定接受的名字离开这里（进 `user_specified` / `missing`） */
  origins?: JointOrigin[]
  /** 用户指定、未经可信来源核实的需求（PR5b）；没有时不出现 */
  user_specified?: JointUserSpecified[]
  /** 条件 / 延后 / 可选 / 动态的第三方 import：不在跑前装 */
  possible: { module: string; context: string; distribution: string }[]
  /** 交给安装器的需求（规范串） */
  requirements: string[]
  constraints: string[]
  require_hashes: boolean
  /** 受管环境才有：matplotlib / numpy 的支持区间 */
  adapter: string[]
  /** blocked 的理由闭集（`JOINT_BLOCK_CODES`） */
  blocked: { code: JointBlockCode; declarations?: { raw: string; reason: string; source: string }[]; conflicts?: ({ name: string; specifiers: string[]; reasons: string[] } | { name: string; installed_version: string; installed_for: string; wanted: string; wanted_for: string; via: string })[]; lines?: string[]; count?: number; options?: string[] }[]
  selection: { selected_groups: string[]; available_groups: string[]; unselected_groups: string[]; skipped_marker: { raw: string; marker: string }[] }
  identity: string
}

/** `dependency_preparation_required` 的载荷 / `GET /api/engine/dependencies` 的 offer */
export interface DependencyPreparationOffer {
  code: typeof DEPENDENCY_PREPARATION_CODE
  script: string
  plan: JointDependencyPlan
  target_kind: 'project_venv' | 'tavotto_managed'
  targets: DependencyTarget[]
  rounds_remaining: number
  /** 用户已明确「不准备，直接运行」（这时后端不会再拦） */
  skipped: boolean
  /** 干净机器（一个解释器都没有）：门以私有 Python 为目标算的计划——什么都不缺也要问（环境本身就是要授权的） */
  clean_machine?: boolean
  /** 干净机器上私有 Python 的来源：要先下载（required=true、字节数）或已就位（required=false、不联网）（U05） */
  private_python?: PrivatePythonOffer | null
  /**
   * 这台电脑上用户自己的 Python 环境（ADR 0079）：装齐的排前面、按后端的挑选顺序。**不带路径**
   * （ADR 0053 §二），采用时把 `id` 交回 `setProjectUserEnvironment`。老后端没有这个字段
   */
  user_environments?: UserEnvironment[]
  /**
   * 这次授权的实际影响（T06，ADR 0115）：安装集合 / 目标环境与代（不透明引用）/ 写入范围 / 回滚性质。
   * `impact_digest` 是它的摘要——用户确认的是这一份，执行前后端按它核对；blocked / 没缺的计划为 null / 空串。老后端没有
   */
  impact?: DependencyImpact | null
  impact_digest?: string
  /** 作用域互斥（`dependency_scope_conflict`）时的"换成本作用域"出路及它自己更大的影响 */
  scope_switch?: {
    impact: DependencyImpact
    impact_digest: string
    requirements: string[]
    drops: string[]
    changes: string[]
  } | null
}

/** `deprepair.impact_of` 的公开形态：没有机器路径 */
export interface DependencyImpact {
  impact_version: number
  target_kind: RepairTargetKind
  scope: 'managed_generation' | 'project_venv_in_place'
  installs: string[]
  constraints: string[]
  adapter: string[]
  require_hashes: boolean
  groups: string[]
  creates_environment: boolean
  modifies_user_environment: boolean
  private_python: { id: string; version: string; origin: string; download_bytes: number } | null
  network_required: boolean
  writes: string[]
  rollback: 'generation_atomic' | 'none_partial_changes_possible'
  scope_policy: '' | 'switch'
  drops: string[]
  changes: string[]
  /** 用户指定、未经可信来源核实的包（`impact_version` ≥ 2；老后端没有）：披露必须看得见，`trust` 恒为 `user_specified_unverified` */
  user_specified?: { import_name: string; requirement: string; trust: 'user_specified_unverified' }[]
  environment_ref: string
}

/** 用户环境从哪发现的（`engine/userenvs.py` 的来源闭集） */
export type UserEnvironmentSource =
  | 'project_venv'
  | 'vscode'
  | 'python_version_file'
  | 'environment_yml'
  | 'shebang'
  | 'login_shell'
  | 'conda'
  | 'pyenv'
  | 'system'

export interface UserEnvironment {
  /** 不透明身份；后端用自己的发现结果换回路径 */
  id: string
  source: UserEnvironmentSource
  /** Conda 环境名 / pyenv 版本名；其余来源为空 */
  label: string
  /**
   * false = 还没有被检查过（ADR 0114：候选解释器不在没有用户动作的情况下被起）：`ok` / `satisfies` 此时是 null，
   * 不冒充装齐也不冒充没装齐；用户点「检查并使用」时后端现场体检、装齐才采用。老后端没有这个字段 = 检查过。
   */
  checked?: boolean
  /** 环境本身健康（Python 版本受支持、matplotlib 与 worker 起得来）；未检查时 null */
  ok: boolean | null
  code: string
  support: string
  python_version: string
  matplotlib_version: string
  /** 还缺的包（distribution 名；映射不到的按 import 名） */
  missing: string[]
  /** 健康且什么都不缺；未检查时 null */
  satisfies: boolean | null
}

/** 绑定好的联合计划（`plan_id` 是这次授权的凭据，一次性、有有效期） */
export interface JointDependencyRepairPlan {
  plan_id: string
  script: string
  target_kind: RepairTargetKind
  python: string
  requirements: string[]
  constraints: string[]
  require_hashes: boolean
  adapter: string[]
  identity: string
  needed_imports: string[]
  groups: string[]
  modifies_user_environment: boolean
  creates_environment: boolean
  network_required: boolean
  expires_at: number
  joint: JointDependencyPlan
  /** 这份计划此刻的实际影响摘要（ADR 0115）；与 offer 里用户看到的那份比对。老后端没有 */
  impact_digest?: string
  /**
   * 这份计划的实际影响（PR5b：`impact.user_specified` 披露用户指定、未经可信来源核实的包）。确认页只读它标注、不据此裁决；
   * 摘要是 `impact_digest`，原样回显给 `/prepare`
   */
  impact?: DependencyImpact | null
  /** 这次授权包含先下载私有 Python（U05）；`replan` = 计划的事实是替身，供应后按真解释器重算 */
  private_python?: PrivatePythonOffer | null
  replan?: boolean
}

export const fetchDependencyOffer = (script: string) =>
  jsonFetch<{ offer: DependencyPreparationOffer | null; groups: string[]; rounds_remaining: number }>(
    `/api/engine/dependencies?script=${encodeURIComponent(script)}`,
  )

/** 绑定一份联合计划（不装）。blocked / 什么都不缺 → 409，body.joint 里是计划 */
export const createJointDependencyPlan = (body: {
  script: string
  target?: RepairTargetKind
  /**
   * 用户在确认界面接受（可改）预填后提交的 `{ import 名: '包名[版本约束]' }`（PR5b）。只收 `origins[]` 里带
   * `suggested_distribution` 的那类 import；语法不合 `package_requirement_invalid`，不是来源未定的表外名
   * `dependency_install_not_allowed`。出来的计划与 `impact.user_specified` 标明「用户指定、未经可信来源核实」
   */
  user_specified?: Record<string, string>
}) =>
  jsonFetch<{ plan: JointDependencyRepairPlan }>('/api/engine/dependencies/plan', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body),
  })

/**
 * 执行一份联合计划。`impactDigest` 必填：用户**看到并确认**的那份影响摘要（offer.impact_digest）——后端核它与计划此刻的
 * 实际影响一致（不一致 `dependency_impact_changed`，缺失 `dependency_impact_required`），不能只靠计划 id 或包名。
 */
export const prepareJointDependencies = (planId: string, impactDigest: string) =>
  jsonFetch<{ started: boolean } & DependencyProgress>('/api/engine/dependencies/prepare', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ plan_id: planId, impact_digest: impactDigest }),
  })

/** 取消；过了提交点（受管环境已切 active）回 accepted=false, reason=committed */
export const cancelJointDependencies = (planId: string) =>
  jsonFetch<{ cancelling: boolean; accepted: boolean; reason: string }>(
    '/api/engine/dependencies/cancel',
    {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ plan_id: planId }),
    },
  )

/** 「不准备，直接运行」：这个脚本的跑前门从此放行（进程内；一次成功的准备会清掉） */
export const skipDependencyPreparation = (script: string) =>
  jsonFetch<{ ok: boolean; script: string; skipped: boolean }>('/api/engine/dependencies/skip', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ script }),
  })

export const setDependencyGroups = (groups: string[]) =>
  jsonFetch<{ ok: boolean; groups: string[] }>('/api/engine/dependencies', {
    method: 'PATCH',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ groups }),
  })

/**
 * 删掉并重建当前项目的 Tavotto 隔离环境（用户自己的 .venv 没有这个操作）。`progressId` 是这次重建的进度 id，
 * 由调用方在发请求**之前**生成（`depRepairStore.newRebuildProgressId()`，与后端 `REBUILD_PROGRESS_ID_RE` 同源，#606）
 */
export const rebuildManagedEnvironment = (progressId: string, seen?: PrivatePythonOffer) =>
  jsonFetch<{ started: boolean; progress_id: string }>('/api/engine/environment/managed/rebuild', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    // 用户看过的那份私有 Python 载荷（没有基础解释器时才有）：授权绑在 id + 来源 + 下载量上，后端逐项比对，
    // 点击前来源变了（缓存被清 → 要下载）就拒绝要求重新确认（ADR 0111 §一）
    body: JSON.stringify({
      progress_id: progressId,
      ...(seen
        ? {
            private_python_id: seen.id,
            private_python_origin: privatePythonOrigin(seen),
            private_python_download_bytes: seen.download_bytes,
          }
        : {}),
    }),
  })

/** 某个计划 / 作业此刻的进度（SSE 断了、或发起请求本身失败之后问实况；没到过后端的 id 回 `idle`） */
export const fetchDependencyState = (planId: string) =>
  jsonFetch<DependencyProgress>(`/api/engine/dependency/state?plan_id=${encodeURIComponent(planId)}`)

// ---------------------------------------------------------------------------
// 包管理（设置 → 包管理，ADR 0038）
//
// 目标环境**只有**当前项目的 Tavotto 受管环境。与依赖修复同一条纪律：先形成
// 作业（不改任何东西，把「会发生什么」交回来），再按 job_id 执行。
// ---------------------------------------------------------------------------
export type PackageOp = 'install' | 'update' | 'uninstall'

/** 包状态：账上有 + 环境里有 + 版本一致 = installed；空串 = 环境不在，问不出 */
export type PackageStatus = 'installed' | 'missing' | 'changed' | 'planned' | ''

export interface BuiltinPackage {
  name: string
  version: string
  status: PackageStatus
}

export interface UserPackage {
  distribution: string
  requested_specifier: string
  installed_version: string
  recorded_version: string
  /** missing_dependency（缺包修复装的）/ user_requested（用户自己装的） */
  reason: 'missing_dependency' | 'user_requested' | string
  status: PackageStatus
  /** 账上是用户装的、却在基础栈的依赖闭包里（用户装了个 numpy）：只读 */
  protected: boolean
  /** 账上哪些别的用户包依赖它 */
  required_by: string[]
  installed_at: number
}

/** 装着的 Python 因版本在支持区间之外被拒（后端 `deprepair._rejected_python`） */
export interface RejectedPython {
  version: string
  direction: 'newer' | 'older'
  min: string
  max: string
}

/** 设置 → 包管理能不能动手；没有基础解释器时带「还有什么路」 */
export interface PackagesCapability {
  available: boolean
  reason: string
  /** 基础解释器还在后台探：界面说「正在检查」，探完再取一次 */
  checking?: boolean
  /** 没有合格的基础解释器但提供私有 Python：首装 / 重建 / 「自动准备」凭它授权 */
  private_python?: PrivatePythonOffer
  rejected_python?: RejectedPython
}

export interface ManagedPackages {
  capability: PackagesCapability
  environment: (ManagedEnvironment & { in_use: boolean }) | null
  builtin: BuiltinPackage[]
  /** managed_env（受管环境现算）/ bundled_runtime（内置 runtime 清单）/ planned（都还没有） */
  builtin_source: 'managed_env' | 'bundled_runtime' | 'planned' | ''
  user: UserPackage[]
  busy: boolean
  network?: { proxy: boolean; custom_index: boolean | null }
  snapshots?: number
  rollback?: string
}

export interface PackageJob {
  job_id: string
  op: PackageOp
  distribution: string
  requirement: string
  creates_environment: boolean
  /** 卸载时：账上哪些用户包依赖它（界面据此二次确认） */
  dependents: string[]
  network_required: boolean
  expires_at: number
  /** 首装且没有基础解释器：这次授权包含的私有 Python（界面必须把大小说出口） */
  private_python?: PrivatePythonOffer | null
}

/** 作业进度。前端**按 state 换文案，不解析日志**。 */
export interface PackageProgress {
  job_id: string
  state: DependencyProgress['state']
  log: string
  error: string | null
  code: string
  op?: PackageOp
  distribution?: string
  requirement?: string
  result?: { op?: string; distribution?: string; version?: string } | null
}

export const fetchManagedPackages = () =>
  jsonFetch<ManagedPackages>('/api/engine/packages')

/**
 * 「按名字问一次索引源」的回答（ADR 0038 的 2026-09-07 修订）。
 *
 * **只有名字与版本**：没有地址、没有路径、没有 pip 的原文——后端结构上就不发
 * 它们。`source` 是三档而不是两档，「问不出来」不许并进「就是官方 PyPI」。
 */
export interface PackageLookup {
  /** PEP 503 归一之后的名字（安装用的就是这个身份） */
  name: string
  /** 索引源给的顺序，新的在前。**前端不重排**：版本比较要 PEP 440 的规则 */
  versions: string[]
  latest: string
  /** 这个项目的受管环境里已装的版本；环境不在 / 问不出来时是空串 */
  installed: string
  source: 'pypi' | 'custom_index' | 'unknown'
}

/**
 * 按名字查找。**会出网**（走用户自己的 pip 索引配置，可能是镜像源），所以
 * 只在用户明确点「查找」时调用——界面上没有任何自动触发的路径。
 */
export const lookupPackage = (name: string) =>
  jsonFetch<PackageLookup>(`/api/engine/packages/lookup?name=${encodeURIComponent(name)}`)

export const planPackageJob = (op: PackageOp, spec: string) =>
  jsonFetch<{ job: PackageJob }>('/api/engine/packages/plan', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ op, spec }),
  })

export const runPackageJob = (jobId: string) =>
  jsonFetch<{ started: boolean } & PackageProgress>('/api/engine/packages/run', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ job_id: jobId }),
  })

export const cancelPackageJob = (jobId: string) =>
  jsonFetch<{ cancelling: boolean }>('/api/engine/packages/cancel', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ job_id: jobId }),
  })

export const fetchPackageJob = (jobId: string) =>
  jsonFetch<PackageProgress>(`/api/engine/packages/job?job_id=${encodeURIComponent(jobId)}`)

/** 「复制诊断」用的纯文本报告（已脱敏；与诊断包同一份采集） */
export const fetchDiagnosticsSummary = () =>
  jsonFetch<{ text: string; report: Record<string, unknown> }>('/api/diagnostics/summary')

/* ------------------- 发送问题反馈（诊断包上传，ADR 0118） -------------------
 * 上传由**本机引擎进程**做（WebView 不碰远程）：这里只是它的本机遥控器。除 `startDiagSend` 外都不会引出
 * 远程请求；`startDiagSend` 只在用户点「发送」的那一下调，且请求体必带 `confirm: true`。
 * 引擎侧的状态机、重试、目的地白名单见 `engine/diagsend.py`。*/

/** 此刻能不能用（本机判断，不联网）。`enabled:false` = 不画入口。 */
export interface DiagSendCapability {
  enabled: boolean
  max_bytes?: number
  note_max_chars?: number
  retention_days?: number
  categories?: string[]
}

/** 备好的包：`entries` 是包里的文件与内容类别（闭集 id，界面按 id 翻译）。`id: null` = 超过上限，不保管。 */
export interface DiagSendPrepared {
  id: string | null
  /** 动作代次：cancel / discard 各加一；send 带着它，对不上（乱序到达的旧 send）引擎拒 */
  gen?: number
  size: number
  sha256: string
  schema: number
  max_bytes: number
  too_large: boolean
  /** 包内文件：名字、内容类别（闭集 id）、解压后的字节数 */
  entries: { name: string; kind: string; bytes?: number }[]
  /** 勾选项在这份包里的实际取值（引擎白名单校验后的；老引擎没有这个键 = 全 false）。后两项只在数据页入口带着表上下文时才可能为真 */
  options?: { source: boolean; crash_reports: boolean; corrupt_sessions: boolean; prepare_log?: boolean; data_files?: boolean }
  /** 数据页入口备包时才有（请求带了 `data_context`）：这张表的两个可选附件此刻能不能附。`data_files`：`ok` 可选 / `too_large` 超过 32 MB 不可选 / `none` 不出现；
   *  `prepare_log`：整理会话还在内存里。只有闭集状态，没有路径与体积 */
  attach?: { data_files: 'none' | 'ok' | 'too_large'; prepare_log: boolean }
  /** 因体积上限被截短的类别（按优先级从低往高截；核心文件不截）。`whole`：这一类只能整份取舍、已被整份移除（界面不把它列进「已按优先级截短」） */
  truncated?: { kind: string; original_bytes: number; kept_bytes: number; whole?: true }[]
}

export type DiagSendState = 'prepared' | 'sending' | 'cancelling' | 'done' | 'failed' | 'cancelled' | 'unknown'
export type DiagSendStage = 'init' | 'upload' | 'complete' | 'cancel'

export interface DiagSendStatus {
  id: string
  gen?: number
  state: DiagSendState
  stage: DiagSendStage | null
  size: number
  sha256: string
  sent: number
  total: number
  /** 成功后的报告编号（TVD-XXXX-XXXX-XXXX-XXXX），给用户复制 */
  report_id?: string
  /** 用户取消时报告其实已送达（引擎收到 409 already_complete）：按成功展示，如实说明 */
  cancel_raced?: boolean
  /** 随报告开的关联来信已登记进本机「我的来信」（作者的回复会出现在那里）；没有就不带 */
  reply_inbox?: boolean
  /** 失败码（引擎 `diagsend.FAILURES` 的键） */
  code?: string
  retryable?: boolean
  retry_after?: number | null
}

export const fetchDiagSendCapability = () => jsonFetch<DiagSendCapability>('/api/diagnostics/send')

/** 备包序号由引擎发放（单调计数、不看墙钟）：引擎只认最新的，晚到的旧请求回 409 `diag_stale_prepare`。 */
const fetchDiagSendSeq = (pj?: string | null) =>
  jsonFetch<{ seq: number }>('/api/diagnostics/send/seq', { method: 'POST' }, pj)
/** 备包被更新的请求取代（引擎 409 `stale_prepare`）：不是失败，静默忽略。 */
export const isStalePrepare = (e: unknown) =>
  e instanceof ApiError && e.status === 409 && e.body?.code === 'diag_stale_prepare'

/** 在本机备好一份包（零网络）。载荷与导出诊断包相同。 */
/** 数据页「反馈绘图问题」入口带来的「项目 + 表」上下文：与数据页发 `propose` 时同一组参数（`table` / `sheet` | `tables` | `prepared`）。
 *  只是引擎查内存里来源登记的键，**文件路径取自引擎自己的登记**。放在请求体（不进查询串与访问记录）。 */
export interface DiagDataContext {
  table?: string
  sheet?: string
  tables?: { path: string; sheet?: string; header_row?: number }[]
  prepared?: string
}

export const prepareDiagSend = async (
  payload: unknown,
  options?: {
    source?: boolean
    crash_reports?: boolean
    corrupt_sessions?: boolean
    prepare_log?: boolean
    data_files?: boolean
  },
  /** 显式的项目：备包绑定调用方当时采载荷的那个项目，不跟着全局当前项目走 */
  pj?: string | null,
  /** 只有数据页入口才传；没有它 = 引擎不出 `attach`、两个附件不可用 */
  dataContext?: DiagDataContext | null,
) => {
  // 勾选项同时走查询串：载荷超过引擎的请求体上限会被整份丢弃，勾选项不能跟着消失（引擎以查询串为准）
  const picked = Object.entries(options ?? {})
    .filter(([, v]) => v === true)
    .map(([k]) => k)
  const { seq } = await fetchDiagSendSeq(pj)
  const q = `?seq=${seq}${options ? `&options=${picked.join(',')}` : ''}`
  return jsonFetch<DiagSendPrepared>(
    `/api/diagnostics/send/prepare${q}`,
    {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(dataContext ? { ...(payload as object), data_context: dataContext } : payload),
    },
    pj,
  )
}

/** 用户要保存的**同一份字节**（就是点发送时会上传的那份）。 */
export async function fetchDiagSendBundle(id: string): Promise<Blob> {
  const res = await fetch(apiUrl(`/api/diagnostics/send/${encodeURIComponent(id)}/bundle`), withProject())
  if (!res.ok) throw new ApiError(`diag_send_bundle_${res.status}`, res.status, {})
  return res.blob()
}

/** **用户点了「发送」**：唯一会让引擎去连诊断服务的调用。 */
/** `reply: false` = 这次不开回信通道（联系作者窗口随信附带的包：回信走那封信）；缺省 true。 */
export const startDiagSend = (
  id: string,
  body: { category: string; note: string; gen?: number; reply?: boolean },
) =>
  jsonFetch<DiagSendStatus>(`/api/diagnostics/send/${encodeURIComponent(id)}/send`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ confirm: true, ...body }),
  })

export const fetchDiagSendStatus = (id: string) =>
  jsonFetch<DiagSendStatus>(`/api/diagnostics/send/${encodeURIComponent(id)}`)

export const cancelDiagSend = (id: string) =>
  jsonFetch<DiagSendStatus>(`/api/diagnostics/send/${encodeURIComponent(id)}/cancel`, { method: 'POST' })

/**
 * 对话框关了：释放引擎内存里的包（发送中等于取消）。幂等。
 * 引擎的会话按项目分键，所以 `pj` 要传**备包那一刻的项目**：切项目时全局当前项目先于清理变成 B，
 * 不显式传的话请求按 B 找不到 A 的 id、静默 `{ok:true}`，A 的上传还在继续（Codex #955）。
 */
export const discardDiagSend = (id: string, pj?: string | null) =>
  jsonFetch<{ ok: boolean }>(`/api/diagnostics/send/${encodeURIComponent(id)}/discard`, { method: 'POST' }, pj)

/* ------------------- 联系作者（ADR 0145） -------------------
 * 用户在应用里写信，由**本机引擎**经 Tavotto 服务器代发（WebView 不碰远程）：这里只是本机遥控器。
 * 用户不需要登录、不需要配置自己的邮箱——所以这里没有（全产品也没有）邮件协议链接，失败时界面只给「复制内容 / 复制地址」。
 * 会引出远程请求的只有 `sendContact`（用户点「发送」）与 `refreshContactMessages`（用户点「检查回信」）；
 * 其余都是读本机状态。状态 / 列表对象里没有令牌、邮箱、正文。引擎侧见 `engine/contactsend.py`。*/

export interface ContactCapability {
  enabled: boolean
  /** 收件地址（展示与「复制地址」用；与 `brand.FEEDBACK_EMAIL` 同源） */
  recipient?: string
  subject_max?: number
  body_max?: number
  email_max?: number
  max_attachments?: number
  max_total_bytes?: number
  /** 未读回信数（本机记录，不联网） */
  unread?: number
  retention_days?: number
  /** 期刊线索入口可用（ADR 0213）：「联系作者」开着且没设 `TAVOTTO_NO_JOURNAL_SYNC`；旧引擎不带 = 不出现 */
  journal_tips?: boolean
}

export type ContactSendState = 'idle' | 'sending' | 'cancelling' | 'done' | 'failed' | 'cancelled'
export type ContactStage = 'init' | 'upload' | 'complete' | 'cancel'

export interface ContactStatus {
  state: ContactSendState
  stage?: ContactStage | null
  sent?: number
  total?: number
  gen: number
  /** 成功后的编号（TVM-XXXX-XXXX-XXXX-XXXX），给用户复制 */
  message_id?: string
  /** 成功的那条线路：cn / global（只用于说明，不是可操作项） */
  route?: 'cn' | 'global'
  /** 成功时：false = 信已送达但回信令牌没能存进本机，应用里收不到回信 */
  inbox_saved?: boolean
  /** 失败码（引擎 `contactsend.FAILURES` 的键，或本机输入校验码 `contact_*`） */
  code?: string
  retryable?: boolean
  retry_after?: number | null
}

export interface ContactReply {
  id: string
  created_at: string
  body: string
  /** 有清洗过的 HTML 版本：用 `fetchContactReplyDoc` 取信纸文档；没有就只显示 `body` 纯文字 */
  has_html: boolean
  read: boolean
}

export interface ContactMessage {
  message_id: string
  sent_at: number
  route: 'cn' | 'global'
  /** `report` = 发送「问题反馈」时随报告开的关联来信（带 `report_id`）；旧引擎不带 = 普通来信 */
  kind?: 'letter' | 'report' | 'journal'
  report_id?: string
  state: 'new' | 'replied' | 'closed'
  unread: number
  /** 用户自己写的主题 / 正文 / 附件文件名（本机存的那一份；旧记录没有就是空） */
  subject: string
  body: string
  attachment_names: string[]
  /** 这一轮没取全回信的原因（引擎写，下一轮重试成功即清）；空串 = 正常 */
  poll_error?: '' | 'too_large' | 'bad_response'
  replies: ContactReply[]
}

export interface ContactSendMeta {
  locale: string
  subject: string
  body: string
  reply_email: string
  /** 已送达的诊断包编号（TVD-…）；没附诊断就不带 */
  report_id?: string
  /** 期刊线索的结构化头（ADR 0213）；与 `report_id` 互斥，引擎在本机再校验一次 */
  journal?: ContactJournalHead
}

/** 与服务端 `/v1/messages/init` 的 `journal` 同形；字段都由引擎按契约校验，不合规的可选字段被丢掉 */
export interface ContactJournalHead {
  type: 'wrong' | 'missing' | 'editor'
  /** 「问题」分段；只在 type=wrong 时发 */
  issue?: 'wrong_value' | 'updated' | 'link_broken' | 'other'
  journal_id?: string
  journal_label?: string
  query?: string
  rule_key?: string
  current?: string
  source_id?: string
  url?: string
  /** 署名（API 1.8.0）：用户勾了「写上我的称呼」才带，只随 wrong / missing；引擎按同一条规则再校验，不合规整封拒 */
  credit?: string
  catalog?: { v1?: number; v2?: number }
}

export const fetchContactCapability = () => jsonFetch<ContactCapability>('/api/contact')
export const fetchContactStatus = () => jsonFetch<ContactStatus>('/api/contact/status')

/** **用户点了「发送」**：multipart（`meta` JSON + 0..5 个 `file`）。立即回状态，真正的发送在引擎后台线程里。 */
export const sendContact = (meta: ContactSendMeta, files: File[]) => {
  const form = new FormData()
  form.append('meta', JSON.stringify(meta))
  for (const f of files) form.append('file', f, f.name)
  return jsonFetch<ContactStatus>('/api/contact/send', { method: 'POST', body: form })
}
export const cancelContact = () => jsonFetch<ContactStatus>('/api/contact/cancel', { method: 'POST' })
export const dismissContact = () => jsonFetch<ContactStatus>('/api/contact/dismiss', { method: 'POST' })
export const fetchContactMessages = () =>
  jsonFetch<{ messages: ContactMessage[]; unread: number }>('/api/contact/messages')
/** 用户点了「检查回信」：引擎立刻问一遍服务器（至多每 30 秒一次；没有已发的信时不联网）。 */
/** 一封 HTML 回信的完整文档（引擎拼：CSP + 基础样式 + 附图已内联），给沙盒 iframe 的 srcDoc；纯本机读盘，不联网。 */
export const fetchContactReplyDoc = (messageId: string, replyId: string) =>
  jsonFetch<{ doc: string }>(
    `/api/contact/replies/${encodeURIComponent(messageId)}/${encodeURIComponent(replyId)}/doc`,
  )
export const refreshContactMessages = () =>
  jsonFetch<{ polled: number; throttled?: boolean; unread: number }>('/api/contact/refresh', { method: 'POST' })
export const markContactRead = (id: string) =>
  jsonFetch<{ unread: number }>(`/api/contact/messages/${encodeURIComponent(id)}/read`, { method: 'POST' })
export const forgetContactMessage = (id: string) =>
  jsonFetch<{ unread: number }>(`/api/contact/messages/${encodeURIComponent(id)}`, { method: 'DELETE' })

/* --------------------------- 脚本注册表（stem ↔ 脚本） ----------------------- */
/**
 * 「面板上没有 ⚡」几乎总是注册表的问题，以前只能手改 tavotto_registry.json。
 * 这组接口把整条链路搬到界面上：看现状 → 重扫 → 跑一遍认领 → 手工裁决。
 */

export interface RegistryEntry {
  entry: string
  cost: string
  notes: string
  stems: string[]
}

export interface RegistryCandidate {
  script: string
  entry: string
  stems: string[]
  new_stems: string[]
  unresolved: string[]
  /** 静态解不出文件名（stem 来自运行期数据）——只能靠试运行探测 */
  dynamic_names: boolean
  save_calls: number
  registered: boolean
}

/** 脚本清单条目的稳定 reason code（`engine/probe.py` 的 REASON_* 表） */
export type ScriptReason =
  | 'registered'
  | 'static_candidate'
  | 'dynamic_stems'
  | 'no_static_output'
  | 'infrastructure'
  | 'unparseable'

/**
 * 项目内一个 .py 的清单条目：普通脚本不因静态分析解不出产物就从产品里消失。
 * `reason` 解释它此刻的状态；`can_probe` 为 true 的都可以「试运行」。
 */
export interface ScriptInventoryEntry {
  script: string
  registered: boolean
  /** 登记了且真有可编辑的图（与导入即扫描同一判据 `probe.linked_scripts`，T13b）；老后端没有 */
  linked?: boolean
  static_stems: string[]
  entry_candidates: string[]
  reason: ScriptReason
  can_probe: boolean
  /** 静态解析不了时是哪一种问题（`engine/discover.py`）；`syntax_error` 带行号（可能为 null）。老后端没有 */
  problem?: { kind: 'io_error' | 'decode_error' | 'syntax_error'; lineno?: number | null } | null
}

export interface RegistryView {
  source: string
  scripts: Record<string, RegistryEntry>
  candidates: RegistryCandidate[]
  conflicts: Record<string, string[]>
  /** 项目内全部合理 .py（含 show-only 与基础设施脚本；被 prune 的目录不列） */
  all_scripts: ScriptInventoryEntry[]
  /** 项目内后端认得出语言的 R / MATLAB 脚本（只能“生成可编辑版本”，不能运行；老后端没有） */
  foreign_scripts?: ForeignSource[]
  /** 项目内还没转成脚本的 Jupyter 笔记本（后端 `notebookscript.inventory`，ADR 0179；老后端没有） */
  notebook_scripts?: NotebookSource[]
}

export interface NotebookSource {
  /** 笔记本（项目相对路径） */
  notebook: string
}

export const fetchRegistry = () => jsonFetch<RegistryView>('/api/registry')

export const scanRegistry = () =>
  jsonFetch<{
    changes: { added_scripts: string[]; added_stems: Record<string, string[]> }
    conflicts: Record<string, string[]>
    scripts: Record<string, RegistryEntry>
  }>('/api/registry/scan', { method: 'POST' })

/** Backend-witnessed execution retires this owner's previous output set, even on partial failure. */
export interface FigureSnapshotInvalidation {
  scope: 'owner' | 'sources'
  script: string
  run_config: string | null
  source_ids: string[]
  receipt_ids?: string[]
  execution_id: string
}

/** 一张捕获 Figure 的结构化描述（`engine/figcapture.py` 的唯一实现，原样透传） */
export interface CapturedFigureDescriptor {
  asset_id: string
  script: string
  entry: string
  stem: string
  capture_source: 'savefig' | 'pyplot' | 'ggplot2'
  execution_profile: 'safe' | 'native'
  original_artifact: string | null
  size_mm: [number, number]
  source_fingerprint: string
  can_writeback_artifact: boolean
  can_writeback_source: boolean
  /**
   * 认领这个 stem 的 savefig 调用（按调用顺序）。`null` / 缺席 = 没观察到（旧后端、
   * `paper_style.save` 捷径）；`[]` = pyplot 捕获、从没存过盘。只记不用（tight 图幅的决定之前）。
   */
  savefig_calls?: SavefigCall[] | null
  /**
   * 产出这张图的运行配置引用（T03；本机不透明 id `rc_…`，**不是参数值**）。缺席 = 没给参数，
   * 此时 `asset_id` 与之前逐字节相同。同一脚本不同参数跑出的同名图靠它分成两张素材。
   */
  run_config?: string
}

/** 一次 savefig 调用的实效参数（`figcapture.savefig_call` 的形态） */
export interface SavefigCall {
  format: string | null
  /** `"tight"` / null（按 figsize）/ 显式 Bbox 的 [x0, y0, x1, y1]（英寸） */
  bbox_inches: 'tight' | [number, number, number, number] | string | null
  pad_inches: number | 'layout' | string | null
  dpi: number | 'figure' | string | null
  transparent: boolean
  facecolor: string | null
  edgecolor: string | null
  bbox_extra_artists: number | null
}

/** 试运行失败的结构化错误：稳定 code + params；traceback 只是诊断详情 */
export interface ProbeError {
  code: string
  /** 缺依赖的后端分类（与渲染端点同源） */
  install_route?: string
  /** 后端中文原文（回退）；界面先按 code 查 `errors:backend.*` */
  message: string
  params?: Record<string, unknown>
  traceback?: string
  /**
   * `missing_dependency` 时「能不能一键装上」（ADR 0019）：与渲染端点同一份
   * `deprepair.offer()`（`probe._error_from_worker` 挂上）。素材库「脚本」行据此给同一张修复卡片——
   * 图还没上画布时，那是新用户走到安装的唯一入口。
   */
  dependency_repair?: DependencyRepairOffer
  /**
   * `dependency_preparation_required`（U04）时起会话之前那道依赖门的载荷——与渲染端点同一份投影
   * （`probe._error_from_worker`）。素材库据此弹同一个 `DependencyPrepareDialog`，不是一句「试运行失败」。
   */
  dependency_preparation?: DependencyPreparationOffer
  /** `workdir_confirmation_required`（U03）时运行目录那道门的载荷（同上，`WorkdirConfirmDialog`） */
  confirmation?: WorkdirConfirmation
  /** 数据找不到（ADR 0106）：与渲染入口同一份「指认数据位置」载荷（`missing_input` / 没出图时可能有） */
  missing_input?: MissingInputOffer
  /** 沙盒里落空、脚本目录里找得到（#1254）：与渲染入口同一份「在脚本目录里运行」引导 */
  workdir_hint?: WorkdirConfirmation
}

/**
 * 脚本把图写进了多页 PDF（`PdfPages`）：每页被认领成一张图（#1370）。`captured` = 认领的张数；`pages` = 写进去的页数
 * （同一张图写多页只认一次，所以可以更大）；`omitted` = 超出账本上限没收的张数。没写过时整个字段不出现
 */
export interface PdfPagesCapture {
  /** PDF 的文件名；写进缓冲区 / 取不到文件名时为 null */
  name: string | null
  pages: number
  captured: number
  stems: string[]
  omitted?: number
  /** 这份 PDF 的目的地：项目相对路径（`scope` 为 `unresolved` 时为 null，根外路径不外发） */
  path?: string | null
  scope?: 'project' | 'execution' | 'unresolved'
  /** 按页序的 stem（同一张图写多页时重复；没收进来的页是 null） */
  page_stems?: (string | null)[]
  /** 每一页都有 stem 且都记上了观察 */
  complete?: boolean
}

export interface ProbeResult {
  figure_snapshot_invalidation?: FigureSnapshotInvalidation
  /** 跑通且有图，但沙盒里 glob 回空而脚本目录里有文件（图可能缺数据，#1254） */
  workdir_hint?: WorkdirConfirmation
  /** 写已有文件被系统拒绝（别的程序占着 / 只读）、这次改写进暂存区的项目相对路径（图照常出；通知轨一枚胶囊）；没有就不出现 */
  locked_writes?: string[]
  /** 运行期间用户也改了的文件：用户那份没动，脚本那份另存（ADR 0255）；没有就不出现 */
  kept_aside?: { file: string; saved_as: string }[]
  /** 别的原因（磁盘满、建不出文件夹……）没能存进项目的结果，项目相对路径（ADR 0255）；没有就不出现 */
  failed_writes?: string[]
  script: string
  entry: string | null
  stems: string[]
  descriptors: CapturedFigureDescriptor[]
  error: ProbeError | null
  tried: string[]
  registered?: boolean
  timings?: Record<string, number>
  /** pyplot 兜底超过上限被丢掉的张数（0 = 没丢） */
  dropped_figures?: number
  /** 写进多页 PDF 而被逐页认领的图（没有时不出现；#1370） */
  pdf_pages?: PdfPagesCapture[]
  /** multiple_stem_conflict 时：stem → 现登记的归属脚本 */
  stem_conflicts?: Record<string, string>
  /** 给了参数的那次运行：它的运行配置引用（T03；不含参数值） */
  run_config?: string
  /**
   * 无参数运行整条替换注册表时，此前登记在这个脚本名下、这次没产出的图名（T09b；T03 已知缺口）。多半是带参数那次
   * 产出的：用原参数再运行一次即可并回来。没有替换掉任何东西时不出现
   */
  unlinked_stems?: string[]
  /** 这一次的诊断引用（T04）：`fetchTaskDiagnostic('script_run', ref)` 取回终局时冻结的快照；老后端没有 */
  diagnostic?: { kind: 'script_run'; ref: string }
}

/**
 * 试运行给脚本的**精确 token 列表**（T03）：一项一个参数，空串、空格、中文、重复、`--` 原样保留，
 * 不按空格拆、不去重、不排序。缺省 / 空 = 不带参数（请求体里**没有** `argv` 字段，与旧版逐字节相同）。
 * `sensitive`：含密码 / 令牌——后端只在内存里保留，不落盘，重启后需要重新输入。
 */
export interface ScriptArgs {
  /** Opaque existing configuration for an answer-management rerun; null explicitly selects no arguments. */
  run_config?: string | null
  argv?: readonly string[]
  sensitive?: boolean
}

/* ---------------- 引擎能力协商（T10，`src/tavotto/engine/capabilities.py`） ---------------- */

/**
 * 引擎宣告「会按精确 argv 运行并回 `run_config` 承认」的标记。**同源**：`engine/capabilities.py` 的
 * `SCRIPT_ARGV`（`tests/test_engine_capabilities.py` 两侧对拍）。
 */
export const ENGINE_FEATURE_SCRIPT_ARGV = 'script-argv'
/** 引擎没宣告所需能力时的稳定码（与后端 / MCP 桥同一个） */
export const ENGINE_CAPABILITY_MISSING = 'engine_capability_missing'

let engineFeatures: { controller: AbortController; promise: Promise<ReadonlySet<string>> } | null = null

/**
 * 引擎宣告的能力（`/api/version` 的 `features`；公开端点、不带项目）。一个标签页问一次：引擎升级后旧标签页
 * 由同一端点的 `build` 发现过期并刷新。网络失败与非 2xx 都不缓存（下次再问）；端点在、却没有 `features` = 旧引擎，一个都没有。
 */
export function fetchEngineFeatures(): Promise<ReadonlySet<string>> {
  if (engineFeatures) return engineFeatures.promise
  const controller = new AbortController()
  const promise = projectFileRequest(async signal => {
    const res = await fetch(apiUrl('/api/version'), { cache: 'no-store', signal })
    // 404 表示旧引擎不提供能力清单，临时故障则清掉本次缓存，允许重新查询。
    if (!res.ok && res.status !== 404) throw new Error(`/api/version ${res.status}`)
    const body = res.ok ? ((await res.json()) as { features?: unknown }) : {}
    const list = Array.isArray(body?.features) ? body.features : []
    return new Set(list.filter((f): f is string => typeof f === 'string'))
  }, { owner: controller.signal, ms: BOOT_REQUEST_TIMEOUT_MS, timeout: STARTUP_PROBE_TIMEOUT }).catch((err: unknown) => {
    if (engineFeatures?.controller === controller) engineFeatures = null
    throw err
  })
  engineFeatures = { controller, promise }
  return promise
}

/** 测试与重连用。断开旧连接下的等待者，旧回包不能再授权执行。 */
export function resetEngineFeatures(): void {
  const previous = engineFeatures
  engineFeatures = null
  previous?.controller.abort()
}

/**
 * **先问再发**：旧端点不认识的字段会被静默忽略——把 `argv` 发给旧引擎，它照样无参数运行，回包看起来一切
 * 正常。所以发非空 argv 之前确认引擎宣告了 `script-argv`；没有就当场以 `engine_capability_missing` 拒绝，
 * 一次请求都不发（绝不先「试一次无参数」）。
 */
async function requireEngineFeature(feature: string): Promise<void> {
  const request = fetchEngineFeatures()
  const features = await request
  if (request !== engineFeatures?.promise) throw new DOMException('Aborted', 'AbortError')
  if (features.has(feature)) return
  throw new ApiError('本机 Tavotto 引擎不支持这项功能，请升级后再试', 409, {
    code: ENGINE_CAPABILITY_MISSING,
    params: { feature },
  })
}

/** 试运行：真的跑一遍脚本，按它**实际产出**的文件名登记（冷启动可能要几分钟） */
export const probeScript = async (script: string, cost?: string, args?: ScriptArgs) => {
  // run_config（答案管理对已有配置的复跑）优先于 argv。**任何非 null 的 run_config 与任何非空 argv 都要先过
  // script-argv 能力协商**：旧引擎会静默忽略 `run_config` 字段、无参数跑脚本，还可能登记一张「看着对、其实错」的图
  // （Codex #818 r4221289208）。只有 `run_config: null`（明确「不带参数」）与无参数不需要。
  const argv = args?.run_config === undefined && args?.argv && args.argv.length > 0 ? [...args.argv] : null
  if (argv || typeof args?.run_config === 'string') await requireEngineFeature(ENGINE_FEATURE_SCRIPT_ARGV)
  return jsonFetch<ProbeResult>('/api/registry/probe', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({
      script,
      cost,
      ...(typeof args?.run_config === 'string'
        ? { run_config: args.run_config }
        : args?.run_config === null
          ? { run_config: null }
          : argv
            ? { argv, ...(args?.sensitive ? { argv_sensitive: true } : {}) }
            : {}),
    }),
  })
}

/**
 * 脚本参数的静态 schema（T07，`engine/scriptargs.py`）：后端只读源码，不执行、不 import、不调 `--help`。
 * 给「运行参数」编辑器的表单视图当**建议**；要发出去的永远是草稿里的 token 列表。
 */
export const fetchScriptArguments = (script: string) =>
  jsonFetch<{ ok: boolean; script: string; arguments: ScriptArgsSchema }>(
    `/api/engine/script-arguments?script=${encodeURIComponent(script)}`,
  )

/* ------------- 准备会话（T01 合同 / T09 界面默认入口，`engine/prepsession.py`） ------------- */

/** phase 闭集（后端 `prepsession.PHASES`）：「现在该关注什么」。发生了什么在 `outcome` 里单列 */
export type PreparationPhase =
  | 'scanning'
  | 'awaiting_confirmation'
  | 'preparing_environment'
  | 'awaiting_configuration'
  | 'ready_to_run'
  | 'running'
  | 'awaiting_runtime_input'
  | 'completed'
  | 'partial'
  | 'action_required'
  | 'cancelled'

export type PreparationOutcomeKind =
  | 'pending'
  | 'running'
  | 'succeeded'
  | 'execution_finished_no_figure'
  | 'failed'
  | 'blocked'
  | 'cancelled'
  | 'static_source'
  | 'needs_input'
  | 'stale'
  | 'unknown'
  | 'needs_dependencies'

export interface PreparationCheck {
  id: string
  status: 'ok' | 'unknown' | 'needs_action' | 'blocked'
  code?: string
  detail?: Record<string, unknown>
}

/**
 * `dependencies` 检查项的 `detail.origins`（后端 `prepsession.origin_facts`，Import Origin PR4 / PR6）：联合计划里没有可信安装名的
 * import 的**计数**与闭集原因码（`JOINT_ORIGIN_REASONS`），不带名字 / 路径。`confirmable` = 其中带预填、能由用户指定包名的个数
 * （没有就不出这个键）。来源事实**不改检查项的状态**：它们不让计划不完整，只说明「这几个 import 装不了 / 不该猜」。
 */
export interface PreparationOriginFacts {
  count: number
  by_reason: Record<string, number>
  confirmable?: number
}

/**
 * 要用户先答的事（`prepsession.requirements_of`）。载荷原样是既有的回答协议的载荷——回答走既有端点
 * （采用环境 / 运行目录 / 指认数据）或会话动作（依赖授权），答完由会话 `recheck`。`blocking: false` 的不拦运行。
 */
export interface GuiDialogCall {
  /** 解析后的全名（如 `tkinter.filedialog.askopenfilename`），不是用户写的别名 */
  api: string
  /** `file` = 选文件 / 目录；`prompt` = 询问文字 / 是否 */
  kind: 'file' | 'prompt'
  line: number
}

export interface GuiDialogPayload {
  calls: GuiDialogCall[]
  /** 按全部检测到的调用算的 kind（有序去重）；样本被截断时 calls 可能缺某一种。旧载荷没有，回落到从 calls 推 */
  kinds?: Array<GuiDialogCall['kind']>
  truncated: boolean
}

/**
 * 只定义了画图函数、没有调用的库模块（后端 `engine/libmodule`，反馈包 TVD-Y5JF）里，import 了它的入口脚本。
 * `open_root` / `open_script`：打开哪个文件夹、运行其中哪个脚本（在项目里的就是当前项目根，`script` 是项目相对路径）。
 * `path` 是本机绝对路径，只用来显示 title，不往别处发。
 */
export interface LibraryEntryScript {
  path: string
  in_project: boolean
  direct: boolean
  open_root: string
  open_script: string
  script?: string
}

export interface LibraryModulePayload {
  entries: LibraryEntryScript[]
  /** 预算没停、没有读不动的候选；false = 「没找到」不代表真的没有 */
  complete: boolean
  /** `repo` = 找到了项目外的仓库根，在那里找过 */
  scope: 'project' | 'repo'
}

export type PreparationRequirement =
  | { id: 'environment'; kind: 'environment_choice'; code: string; payload: EnvRecommendation }
  | { id: 'workdir'; kind: 'workdir_choice'; code: string; payload: WorkdirConfirmation | null }
  | {
      id: 'dependencies'
      kind: 'dependency_authorization'
      code: string
      origin?: 'runtime_missing'
      payload: Record<string, unknown> | null
    }
  | { id: 'dependencies'; kind: 'dependency_scope_choice'; code: string; payload: Record<string, unknown> }
  | { id: 'dependencies'; kind: 'dependency_pinned'; code: string; payload: { source?: string; variable?: string; missing?: string[] } }
  | { id: 'data'; kind: 'input_location'; code: string; origin: 'last_attempt'; blocking: false; payload: MissingInputOffer }
  /**
   * 沙盒里 glob / listdir / exists / C++ 读取器落空、脚本目录里找得到（#1254）：上一次尝试留下的不阻塞引导，
   * 载荷与首开确认框同形（`source: 'runtime'`）。卡片复用 `WorkdirChooseButton`，不改 phase、不改错误码
   */
  | { id: 'data'; kind: 'workdir_hint'; code: string; origin: 'last_attempt'; blocking: false; payload: WorkdirConfirmation }
  /** 脚本源码里有弹窗选文件 / 询问的写法（`engine/dialogscan`）：不阻塞的提示，运行照样可用 */
  | { id: 'interaction'; kind: 'gui_dialog'; code: string; blocking: false; payload: GuiDialogPayload }
  /** 只定义了画图函数的库模块：不阻塞的提示，主按钮换成「运行调用它的脚本」（TVD-Y5JF） */
  | { id: 'entry'; kind: 'library_module'; code: string; blocking: false; payload: LibraryModulePayload }
  | {
      id: 'arguments'
      kind: 'script_arguments'
      code: string
      blocking: false
      payload: { schema: ScriptArgsSchema; argv_count: number; run_config: string | null }
    }

export type PreparationActionKind =
  | 'run'
  | 'cancel'
  | 'recheck'
  | 'prepare_dependencies'
  | 'run_when_ready'
  /** 浏览器模式：被拦下的脚本经用户在页面上点一次，这一次改用原样运行（ADR 0127 修订 2026-10-30，#1500） */
  | 'confirm_native_run'

/**
 * 「打开并运行」授权的安装范围合同（P05b，ADR 0124；动作 `run_when_ready` 的 `impact.run_intent`）。
 * 它的摘要就是认领时要回显的 `impact_digest`——边界由后端的 `InstallGrant` 一处定义，前端只展示、不另算。
 */
export interface RunIntentGrant {
  grant_version: number
  target_kind: string
  scope: string
  rollback: string
  modifies_user_environment: false
  installs_from: 'project_declarations'
  user_specified_packages: false
  drops_or_changes_existing: false
  max_packages: number
  max_installs: number
}

/** 运行意图的状态（吸收态：`launched` / `cancelled` / `revoked` / `transferred` 之后不会回到 `active`） */
export type RunIntentStatus = 'active' | 'launched' | 'cancelled' | 'revoked' | 'transferred'

/** 会话报告里的运行意图（P05b）：`null` = 从没有过；终结后保留，`reason` 是闭集码（不带路径与参数） */
export interface PreparationRunIntent {
  id: string
  status: RunIntentStatus
  reason: string
  /** active 时它在等哪一项检查（`workdir` / `environment` / `dependencies`…）；空串 = 没在等用户 */
  waiting_on: string
  steps: number
  max_steps: number
  /** 墙钟预算的截止（后端时钟的秒） */
  expires_at: number
  /** 已执行时的那次尝试 id */
  attempt_id: string | null
  /** 是由别的运行配置（argv 换了）的未执行意图转移来的 */
  transferred: boolean
}

/** 动作上说清的实际影响（授权绑定的就是它）；依赖准备的动作还带整份 `DependencyImpact` 与摘要 */
export interface PreparationImpact extends Partial<DependencyImpact> {
  executes_user_script: boolean
  installs_packages: boolean
  changes_environment: boolean
  writes_to_project: string[]
  /** 带了几个运行参数（不是参数本身） */
  script_arguments?: number
  script_writes?: { declared_output_arguments: number; cwd_mode: string }
  impact_digest?: string
  /** `run_when_ready`：可能在范围内装包（只进 Tavotto 自己的受管环境），范围合同原样在这里 */
  run_intent?: RunIntentGrant
}

export interface PreparationAction {
  id: string
  kind: PreparationActionKind
  config_revision: number
  impact: PreparationImpact
  /** 仅 `confirm_native_run`：服务端为那次失败尝试签发的一次性标识，认领时原样回显（只随页面 cookie 认证的报告来） */
  confirm_token?: string
}

/**
 * 会话里一次真实执行尝试的公开记录（`execpolicy.AttemptRecord.public`，ADR 0127）：执行语义 · 解释器 / 启动上下文摘要 ·
 * 触发它的原因码 · 与上次相比变了什么 · 结局 · 本可回退却没回退的理由。全是闭集码与不可还原的摘要，没有路径 / argv / 环境值。
 */
export interface PreparationAttempt {
  /** 执行尝试没有 `kind`（与账本里的 `PythonChangeEntry` 区分的判别键） */
  kind?: undefined
  /** 第几次用户发起的运行（新的运行动作重算预算） */
  run: number
  /** 在这次运行里的序号，从 1 起 */
  seq: number
  attempt_id: string
  profile: 'safe' | 'native'
  interpreter: string
  launch: string
  /** 触发这次尝试的上一次尝试的稳定错误码；第一次为空串 */
  cause: string
  /** 相对上一次变了的维度：`profile` | `interpreter` | `launch_context` */
  changed: string[]
  outcome: 'pending' | 'succeeded' | 'failed' | 'blocked' | 'cancelled'
  code: string
  /** 本可回退（原因是 blocked）却没回退的闭集理由（`execpolicy.REASONS`）；空串 = 不适用 / 已回退 */
  declined: string
}

/** 会话报告（`SessionService.report`）：前端只保存这份投影，不另算「能不能跑」 */
/** `rasterhint.LIBRARIES`：界面按它查库名（`workspace:prep.rasterHint.library.*`） */
export type RasterLibrary = 'pillow' | 'opencv' | 'imageio' | 'skimage' | 'plotly' | 'root' | 'svg'

/**
 * 会话里一次真实执行尝试的账本条目（`engine/execpolicy.AttemptRecord.public()`，ADR 0127）：执行语义 · 解释器摘要 ·
 * 启动上下文摘要 · 触发原因码 · 与上次相比变了哪几维（`profile` / `interpreter` / `launch_context`）· 结局。
 * 只有摘要与闭集码，没有路径 / argv / 环境值。老后端没有 `attempt_history`。
 */
/**
 * 账本里「自动换 Python 版本」的一条（`execpolicy.AttemptLedger.note_python_change`，ADR 0114 修订 2026-10-23）：
 * 不是一次执行，没有 `profile` / `attempt_id`；有 `kind` 区分。版本号只到 `主.次`，`base` 是基础解释器的来源类别。
 */
export interface PythonChangeEntry {
  kind: 'python_changed'
  run: number
  from: string
  to: string
  base: 'system' | 'private'
  download_bytes: number
  outcome: 'pending' | 'succeeded' | 'failed' | 'blocked' | 'cancelled'
  code: string
}

/** 报告顶层的 `python_change`：版本不合时自动另建合适版本的受管环境（进度 + 结局）。没有路径 */
export interface PythonChange {
  from: string
  to: string
  base: 'system' | 'private'
  download_bytes: number
  state: 'running' | 'done' | 'failed' | 'cancelled'
  /** `downloading` | `verifying` | `extracting` | `launching`（私有 Python）· `preparing` | `creating` | `installing` | `verifying`（受管环境） */
  stage: string
  done: number
  total: number
  code: string
}

/** #1097 起的同一份账本记录（与 `PreparationAttempt` 同形） */
export type PreparationAttemptRecord = PreparationAttempt

/** 会话报告（`SessionService.report`）：前端只保存这份投影，不另算「能不能跑」 */
export interface PreparationReport {
  figure_snapshot_invalidation?: FigureSnapshotInvalidation
  /** Present only on the explicit input-editor read; ordinary polling stays unchanged. */
  input_declaration?: PreparationInputDeclaration
  session_version: number
  session_id: string
  project_id: string
  target: {
    kind: 'script' | 'asset'
    script: string | null
    entry: string | null
    asset_id: string | null
    stem: string | null
    run_config?: string
    argv_count?: number
  }
  /** 计划里界面用到的一小段（后端 `plan.to_payload()` 一直带着它）：授权记录的派生理由 `implied_by`（准备卡「数据按脚本所在目录读取」那一行据此出） */
  plan?: { grant?: WorkdirGrant }
  /** 语义修订：目标 / 参数 / 环境 / 授权 / 数据变了才 +1；认领动作时原样交回 */
  config_revision: number
  /** 观察序号：进度变化只动它（同一修订内只许前进，倒退的是迟到的旧响应） */
  observation_seq: number
  phase: PreparationPhase
  outcome: { kind: PreparationOutcomeKind; code?: string; reason?: string }
  /** 执行结束 / 捕获到图——两件事分开；`null` = 不适用（还没执行 / 静态） */
  facts: { execution_finished: boolean | null; figure_captured: boolean | null }
  checks: PreparationCheck[]
  requirements: PreparationRequirement[]
  actions: PreparationAction[]
  provider: {
    plan_id: string
    attempt_id: string | null
    attempts: number
    dependency: {
      plan_id: string
      joined: boolean
      origin: 'joint' | 'runtime_missing'
      state: string
      stage?: string | null
      code: string
      committed: boolean
      impact_digest: string
    } | null
  }
  dependency_delta?: Record<string, unknown> | null
  /** 可撤销的受管安装（ADR 0239 D4-3）：`id` 同一次安装恒定、`names` 装了哪些包；没有 / 过期 / 老后端 = null 或缺省 */
  managed_install?: { id: string; names: string[] } | null
  /**
   * 后端自动换用环境这一事实（ADR 0124 修订 2026-12-10）：环境在检查与认领之间被后端自己换了（用户没选、没锁）。
   * `count` 发生了几次；`revision` 最近一次发生时的配置修订；`continued` 运行意图是不是随之继续。
   * 只给本地界面用（据此不再把它当「设置变了」说）；没发生过 / 老后端 = null 或缺省
   */
  environment_auto_replaced?: { count: number; revision: number; continued: boolean } | null
  /** 运行意图（P05b）；老后端没有这个键 */
  intent?: PreparationRunIntent | null
  /** 这个会话里每次真实执行尝试的账本（V2，ADR 0127，有界）；老后端没有这个键 */
  attempt_history?: (PreparationAttempt | PythonChangeEntry)[]
  /** 版本不合时自动换 Python（ADR 0114 修订 2026-10-23）；没发生过 / 老后端 = null 或缺省 */
  python_change?: PythonChange | null
  /** 环境：只是一个可展示的事实（ADR 0114 §六），不要求用户动作；老后端没有 */
  environment?: PreparationEnvironmentFact | null
  /** 正在等的那一问（只有 id / 序号 / 读取方式 / 要不要掩码；提示与答案走 `/api/script_input/*`） */
  runtime_input?: { id: string; index: number; input_kind: string; secret: boolean } | null
  /** 这次尝试成功时真正捕获到的图（与试运行响应同一份描述符）；老后端没有 */
  captured?: CapturedFigureDescriptor[]
  /** 部分捕获（phase `partial` + outcome `succeeded`）：这次运行里预览捕获失败的图，`code` 是稳定码；全部成功 / 老后端没有 = 空或缺省 */
  failed_figures?: { stem: string; code?: string }[]
  /** 这次（无参数）运行替换掉的旧图名（T09b，与 `ProbeResult.unlinked_stems` 同一口径）；老后端没有 */
  unlinked_stems?: string[]
  /** 脚本用 `PdfPages` 写进多页 PDF 的图的账（与 `ProbeResult.pdf_pages` 同一份；导出的「合并为多页 PDF」靠它，#1370）；没有 / 老后端不出现 */
  pdf_pages?: PdfPagesCapture[]
  /** 智能修复路由选的唯一修法（ADR 0148，`engine/fixrouter.py`）；没失败 / 还在跑 / 老后端 = null 或缺省。认不出的形状前端当没有（`isRemedy`） */
  remedy?: Remedy | null
  /** 跑完没出图时的原因（`rasterhint`）：脚本自己用位图库把图片写成了文件，不是 Matplotlib 图；只是提示，不改 outcome / facts。老后端没有 */
  no_figure_hint?:
    | {
        kind: 'raster_script'
        library: RasterLibrary
        in_project?: boolean
        /** 能确定的输出文件（项目相对路径，素材库定位用）；拿不到 / 在项目外 / 老后端为 null 或缺省 */
        path?: string | null
      }
    /** 只复制现成图片的脚本（不画图）：输出的图片在素材库里（`rasterhint.KIND_COPIED`）；这时报告没有 remedy */
    | { kind: 'copied_images'; in_project?: boolean; path?: string | null }
    | null
  result: {
    status: string
    error?: PreparationResultError | null
    note?: string
  } | null
}

/**
 * 准备尝试的错误（后端 `preparation.PreparationService` 的 `result.error`，P05a）。`params` / `traceback` 是**本地**恢复信息，
 * 与渲染端点、试运行探测同一份合同（`pool.recovery_params`）：只有类别、个数与脚本自己的提示，从不带参数值；
 * 敏感运行不带 `traceback`。共享诊断（任务快照 / 诊断包）不读这两项。契约 fixture：`tests/golden/preparation_error_reports.json`。
 */
export interface PreparationResultError {
  code?: string
  message?: string
  reason?: string
  module?: string
  /** `script_needs_arguments`：`argv_count`（用户给了精确参数才有）+ `parse_kind`；输入类：`prompt` + `reason` */
  params?: {
    argv_count?: string
    parse_kind?: 'missing_required' | 'invalid_value' | 'unknown' | string
    prompt?: string
    reason?: 'no_interactive_client' | 'replay_missing' | 'secret_required' | 'transcript_mismatch' | string
    /** 输入类的读取方式（闭集）：getpass = 口令——首问无人应答时口令性质只在这里 */
    input_kind?: 'input' | 'readline' | 'read' | 'getpass' | string
    /** `import_folder_unreadable`：目录名（不是路径）+ 仅 Windows 才有的一次性修复令牌（不透明，推不出路径） */
    folder?: string
    repair_token?: string
    /** `import_folder_abi_mismatch`（`folder` 同上，是显示名）：目录里扩展的 Python 版本、当前版本，与「跳过这个文件夹」的一次性令牌 */
    abi?: string
    current?: string
    ignore_token?: string
    /** `image_format_mismatch`（TVD-3MWS）：扩展名所属格式、文件内容的真实格式、扩展名（不带点）；`file` 是项目相对显示名，敏感运行里可能没有 */
    claimed?: string
    actual?: string
    ext?: string
    /** `module_blocked_by_os_policy`（TVD-4H2M）：哪一类系统策略（闭集）、Windows 错误号（字符串）、认得出时的顶层模块名 */
    policy?: 'app_control' | 'group_policy' | string
    winerror?: string
    module?: string
    /** `interpreter_cache_denied`（TVD-B6MR）/ `module_blocked_by_os_policy`：一键「改用自带的 Python」要清哪一层选择；没有 = 失败的就是 Tavotto 自己的解释器，不给按钮 */
    switch?: 'global' | 'project' | 'both' | string
    /** `tex_*`（TeX 工具链，`texdiag.params_of`）：缺的命令 / 宏包文件名 / LaTeX 报错那一行，有才带 */
    command?: string
    file?: string
    /** `tex_*`：LaTeX 的 `! …` 那一行文字；`script_error`：出错行号（字符串，线格式一律字符串） */
    line?: string
    /** `script_error` 的出错现场（`pool.recovery_params`）：异常类型名（`NameError`…） */
    exception?: string
    /**
     * `script_error`：出错行前后各 2 行（至多 5 行）。**这是用户源码**：只给本机界面与「复制修复说明」，
     * 遥测与诊断包不读 `error.params`（ADR 0134 白名单不含它）；敏感运行没有。
     */
    excerpt?: { n: number; text: string }[]
  }
  /** 脚本的完整 traceback（保尾部）；敏感运行没有 */
  traceback?: string
  traceback_truncated?: boolean
}

/**
 * 准备报告里关于环境的那一个事实（后端 `envadvice.adoption_fact`）。界面按 `kind` 说一句人话（不出现「环境 /
 * 解释器 / venv / Python 版本」这类词），不据此自算「能不能跑」——要用户动手的只有依赖检查项与 `prepare_dependencies`。
 */
/**
 * 一个没被采用的候选环境的落选原因（后端 `userenvs.rejection_reason` 的公开形状）：稳定码 + 标签 + 缺的包名，
 * **不带路径**（ADR 0053 §二）。码是闭集 `userenvs.REJECT_CODES`，界面只翻译（`lib/envRejectionText.ts`）。
 */
export interface EnvironmentNotUsed {
  source: string
  label: string
  reason: string
  /** `missing_imports`：缺的分发名 / import 名（如 `ROOT`） */
  missing?: string[]
  /** `import_failed`：装了但载入出错的名字 */
  import_failed?: string[]
  /** 叠加候选（ROOT）才有：ROOT 的版本，只有版本 */
  root_version?: string
  /** `root_python_mismatch` 且两边都读得出时：ROOT 为哪个 Python 编译（`3.14`）、这个环境是哪个（`3.12`） */
  root_python?: string
  env_python?: string
}

export interface PreparationEnvironmentFact {
  mode: 'detect' | 'confirm' | 'legacy'
  /** 用的是哪一类：Tavotto 自带 / 项目自己带的 / 这台电脑上已有的 / Tavotto 为这个项目装好的 / 全局指定；null = 还没有可用的 */
  kind: 'builtin' | 'project' | 'user' | 'managed' | 'locked' | null
  /** 谁定的：用户选过的 / 自动检测（或旧版自动）定的 / 没有项目级决定 / 全局指定压着 */
  decided_by: 'user' | 'auto' | 'default' | 'locked'
  /** 这次检查是不是刚自动换了一个 */
  switched: boolean
  /** 这一轮检测里评估过、没被采用的候选各自为什么落选（后端 `envadvice.adoption_fact`；没有就没这个键 / 老后端没有） */
  not_used?: EnvironmentNotUsed[]
  /** 这次采用的叠加环境（ROOT）的快照，随报告冻结；只有种类 / 版本 / 标签，不带路径；没有叠加 / 老后端 = 没这个键 */
  overlay?: { kind: string; version: string; label: string }
  /** 换之前用的那个为什么不能用了（被删 / 被重建 / 起不来 / 跑不了这个脚本）；没换 = null */
  replaced: { reason: string } | null
}

/** 会话目标：一份脚本（可带精确 argv，空 = 不带参数、请求体里没有 `argv`）或一张已知的图 */
export type PreparationTarget =
  | {
      script: string
      entry?: string
      argv?: readonly string[]
      argv_sensitive?: boolean
      /**
       * 「打开 / 再次打开脚本」的明确动作：让后端沿用上次成功的运行配置（#982）。后端核验解释器 / 环境 / 脚本 / helper / 数据
       * 全部仍成立才沿用，沿用了几个参数在会话报告 `target.argv_count`（值不回前端）。给了 `argv` 时被忽略
       */
      reuse_last_success?: true
    }
  | { id: string }

const preparationBody = (target: PreparationTarget) =>
  'id' in target
    ? { id: target.id }
    : {
        script: target.script,
        ...(target.entry ? { entry: target.entry } : {}),
        ...(target.argv && target.argv.length > 0
          ? { argv: [...target.argv], ...(target.argv_sensitive ? { argv_sensitive: true } : {}) }
          : target.reuse_last_success
            ? { reuse_last_success: true }
            : {}),
      }

/**
 * 为一个目标创建 / 复用检查会话。**不执行任何用户代码**（201 新建 / 200 复用）。`pj` 是发请求那一刻认领的项目：
 * 回包属于它，换了项目由调用方丢弃。`signal`：只用于网络看门狗（取消的是这一次 HTTP 等待，不是任何后台工作）。
 */
export const createPreparationSession = async (
  target: PreparationTarget,
  pj: string | null,
  signal?: AbortSignal,
) => {
  if (!('id' in target) && target.argv && target.argv.length > 0) {
    await requireEngineFeature(ENGINE_FEATURE_SCRIPT_ARGV)
  }
  return jsonFetch<PreparationReport>(
    '/api/engine/preparation-sessions',
    {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(preparationBody(target)),
      signal,
    },
    pj,
  )
}

/** 读会话报告（断线 / 刷新 / SSE 提示后的补拉；**不会**重新执行任何东西）。404 + `unknown_or_restarted` = 应用重启过 */
export const fetchPreparationSession = (sessionId: string, pj: string | null, signal?: AbortSignal) =>
  jsonFetch<PreparationReport>(
    `/api/engine/preparation-sessions/${encodeURIComponent(sessionId)}`,
    { signal, cache: 'no-store' },
    pj,
  )

/** Read frozen input scope on demand without creating a session or registering arguments. */
export const fetchPreparationInputDeclarationContext = (sessionId: string, pj: string, signal?: AbortSignal) =>
  jsonFetch<PreparationReport>(
    `/api/engine/preparation-sessions/${encodeURIComponent(sessionId)}?include_input_declaration=1`,
    { signal, cache: 'no-store' }, pj,
  )

/** 撤销最近一次受管环境安装（ADR 0239 D4-3）：切回安装之前的那一代；撤销期满 / 已作废 / 有运行在进行 → 抛 `ApiError` */
export const undoManagedInstall = () =>
  jsonFetch<{ undone: boolean; names: string[] }>('/api/engine/environment/undo-install', { method: 'POST' })

/** 认领一个后端生成的动作：只交不透明 id + 看到的配置修订（+ 依赖授权回显的影响摘要） */
export const actOnPreparationSession = (
  sessionId: string,
  body: {
    action_id: string
    expected_config_revision: number
    impact_digest?: string
    /** 只跟 `confirm_native_run` 一起给：报告里那个动作带的一次性 token */
    confirm_token?: string
    /** 只跟 `run_when_ready` 一起给：argv 换了，把旧运行配置会话里还没认领任何执行的意图原子转移过来 */
    transfer_from?: string
  },
  pj: string | null,
  signal?: AbortSignal,
) =>
  jsonFetch<{ claimed: boolean; report: PreparationReport }>(
    `/api/engine/preparation-sessions/${encodeURIComponent(sessionId)}/actions`,
    {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(body),
      signal,
    },
    pj,
  )

/** 运行参数（T03）的稳定错误码：界面按它们翻文案（`errors:backend.*`） */
export const RUN_ARGV_ERROR_CODES = [
  ENGINE_CAPABILITY_MISSING,
  'invalid_argv',
  'run_config_missing',
  'run_config_secret_missing',
  'run_config_unsupported',
  'run_config_unreadable',
] as const

/**
 * 取消一个在跑的试运行。后端置取消标志并**硬杀**该脚本的 worker 会话——
 * 阻塞中的 probe 请求随即以 `execution_cancelled` 返回。幂等：没有在跑的
 * 返回 `{cancelling: false}`（取消与跑完天然赛跑，输了不是错误）。
 */
/* ------------------------- 脚本 input() 的作答（ADR 0099） ------------------------- */

export interface ScriptInputRequest {
  id: string
  script: string
  index: number
  input_kind: 'input' | 'readline' | 'read' | 'getpass'
  prompt: string
  stdout_tail: string
  /** 口令（getpass）：密码框作答、不记住、不预填（T08） */
  secret?: boolean
  /** 上次的回答——**只是建议**：这次的输出 / 前面的回答 / 运行参数与上次不同，要人确认（口令永远没有） */
  suggestion?: string | null
  /** 为什么要重新确认：`context_changed` / `config_changed` / `legacy_answer` */
  recheck?: string | null
  /** 这一问来自桌面拥有的 native 会话（P07）：作答 / 停止走 `/api/native/sessions/*`，不走 `/api/script_input/*` */
  native?: { session_id: string; request_id: string }
}

export interface RememberedAnswer {
  /** Opaque configuration identity only; omitted for legacy no-argument answers. */
  run_config?: string | null
  index: number
  prompt: string
  answer: string
  kind: string
}

export interface ScriptAnswersResponse {
  scripts: Record<string, RememberedAnswer[]>
  /** 答案文件相对项目的位置（界面如实说存在哪） */
  location: string
  /** 此刻还在等作答的问（事件流重连后据此把对话框接回来） */
  pending: ScriptInputRequest[]
}

const postJson = <T,>(url: string, body: unknown) =>
  jsonFetch<T>(url, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body),
  })

export const answerScriptInput = (id: string, answer: string | null) =>
  postJson<{ ok: boolean }>(
    '/api/script_input/answer',
    answer === null ? { id, eof: true } : { id, answer },
  )

/**
 * 这条能答题的事件流此刻在看 `pj`（ADR 0099 §五）。后端只把**正在看那个项目**的流算作答题方——开着 A 的界面
 * 按 `pj` 丢掉 B 的问，算进来的话 B 的脚本会白等 10 分钟（Codex #680 P1）。项目显式传：换项目的那一刻
 * 会话里认领的 pj 与 store 里的可能还没对齐。
 */
export const listenScriptInput = (streamId: string, pj: string) =>
  jsonFetch<{ ok: boolean }>(
    '/api/script_input/listen',
    {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ stream_id: streamId }),
    },
    pj,
  )

export const stopScriptInput = (id: string) =>
  postJson<{ ok: boolean }>('/api/script_input/stop', { id })

export const fetchScriptAnswers = () => jsonFetch<ScriptAnswersResponse>('/api/script_input/answers')

export const updateScriptAnswer = async (script: string, index: number, answer: string, runConfig: string | null = null) => {
  if (runConfig) await requireEngineFeature(ENGINE_FEATURE_SCRIPT_ARGV)
  return postJson<ScriptAnswersResponse>('/api/script_input/answers', { script, index, answer, run_config: runConfig })
}

export const forgetScriptAnswer = async (script: string, index: number, runConfig: string | null = null) => {
  if (runConfig) await requireEngineFeature(ENGINE_FEATURE_SCRIPT_ARGV)
  return postJson<ScriptAnswersResponse>('/api/script_input/answers', { script, index, forget: true, run_config: runConfig })
}

export const cancelProbe = (script: string) =>
  jsonFetch<{ cancelling: boolean }>('/api/registry/probe/cancel', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ script }),
  })

export const writeRegistryEntry = (payload: {
  script: string
  /**
   * 入口函数名。**省掉就是让后端用它自己的默认**（`app.py` 的
   * `str(body.get("entry") or "main")`）——前端手写一份 `'main'` 等于让
   * 同一个默认值有两个出处，而两处迟早会分叉。只有在**确实知道**这个脚本
   * 的入口叫什么时才传。
   */
  entry?: string
  stems: string[]
  /**
   * `true` = 把 `stems` **并进**这个脚本已有的归属；缺省是整条替换。
   *
   * 「把这一张图接到这个脚本上」必须传它：一个脚本产出多张图是常态，整条
   * 替换会让同一个脚本的其它图当场失去编辑入口，而用户只点了一张。并集由
   * **后端**在写回去的那份文件上算——前端手里那份视图可能是旧的。
   */
  append?: boolean
  cost?: string
  notes?: string
}) =>
  jsonFetch<{ scripts: Record<string, RegistryEntry> }>('/api/registry', {
    method: 'PUT',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(payload),
  })

/* --------------------- Runtime Figure 素材（ADR 0013） --------------------- */

/**
 * stale 状态（稳定枚举，与后端 runtimeasset.STALE_* 同字面量）。
 * `rerun_failed` 的 producer 在前端：runtime 面板的一次重跑渲染失败时
 * 由 runtimeAssetStore 置上，后端不产它。
 */
export type RuntimeStaleStatus =
  | 'fresh'
  | 'possibly_stale'
  | 'missing_source'
  | 'missing_environment'
  | 'needs_rerun'
  | 'rerun_failed'

export interface RuntimeStatus {
  id: string
  status: RuntimeStaleStatus
  script: string | null
  stem: string | null
  entry: string | null
  /** 脚本注册表里是否还有它（false = 靠文档描述块兜底，重跑前需重新登记） */
  registered: boolean
  /** materialized cache 是否可用（true = runtimePreviewUrl 取得到首帧占位） */
  cached: boolean
  /**
   * **上一次这张图是怎么产生的**（`enginesession.profile_of`，ADR 0021 §9）。
   *
   * `native` = 它出自用户自己的 Python 进程。那条会话结束之后 cache 里仍然
   * 有一张预览，但对象级编辑与权威导出都不可用了——界面靠这个字段在**重开
   * 文档那一刻**就说得出来，而不是等用户点进图内编辑撞上 409 才知道。
   *
   * 老后端不返回它 → undefined，按 safe 处理（未知不等于 native）。
   */
  execution_profile?: 'safe' | 'native'
}

/**
 * 查询 runtime 素材的 stale 状态。**只读**：后端绝不因此执行脚本。
 * `source` 是文档里持久化的描述块，注册表条目丢失时作恢复线索。
 */
export const fetchRuntimeStatus = async (
  id: string,
  source?: { script: string; stem: string; run_config?: string },
  owner?: AbortSignal,
  pj: string | null = currentProjectId(),
) => {
  const body = JSON.stringify({ id, source })
  const needsConfig = !!source?.run_config
  return readPreview(async (signal, send) => {
    // 带运行配置引用的判定，旧引擎会忽略 run_config 去比无参数那份：先过能力协商（r4221289208）
    if (needsConfig) await requireEngineFeature(ENGINE_FEATURE_SCRIPT_ARGV)
    return jsonFetch<RuntimeStatus>('/api/runtime/status', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body,
      signal,
    }, pj, true, send)
  }, owner)
}

/**
 * 素材库「图」区的一条 RuntimeFigureAsset（`runtimeasset.list_assets` 原样）。
 * `descriptor` 只有物化过 cache 才有——「添加到画布」的数据源；没有它的
 * 条目要先「运行并发现图」（尺寸与捕获来源都只有运行后才知道）。
 */
export interface RuntimeAssetInfo {
  id: string
  script: string
  stem: string
  entry: string
  status: RuntimeStaleStatus
  cached: boolean
  size_mm: [number, number] | null
  capture_source: CapturedFigureDescriptor['capture_source'] | null
  descriptor: CapturedFigureDescriptor | null
  /** 按参数配置跑出的变体素材才有（本机不透明引用，不含参数值）；无参数的那张没有 */
  run_config?: string
  /** 同名不同脚本、分开登记的图（ADR 0162）：脚本保存时的原图名，界面显示它；身份仍是 `stem` */
  display_name?: string
}

/** 界面上显示的图名：分开登记的图显示原图名，其余就是 `stem`（ADR 0162） */
export const runtimeAssetName = (asset: Pick<RuntimeAssetInfo, 'stem' | 'display_name'>): string =>
  asset.display_name || asset.stem

/**
 * 捕获进画布的图叫什么：R 图（`capture_source: 'ggplot2'`）的 `stem` 是 `ggplot2-<哈希>` 的内部身份，
 * 不给用户看，改用脚本名（去目录去扩展名，与 Python 图「用脚本名」一致）；其余捕获仍用 `stem`（#2891）。
 */
export const descriptorName = (d: Pick<CapturedFigureDescriptor, 'capture_source' | 'script' | 'stem'>): string => {
  if (d.capture_source !== 'ggplot2') return d.stem
  const base = d.script.split(/[/\\]/).pop() ?? d.script
  const dot = base.lastIndexOf('.')
  return (dot > 0 ? base.slice(0, dot) : base) || d.stem
}

/** runtime 素材清单。**只读**：后端绝不因此执行脚本。 */
export async function fetchRuntimeAssets(): Promise<{ assets: RuntimeAssetInfo[] }> {
  try {
    const data = await projectMetadata<{ assets: RuntimeAssetInfo[] }>('/api/runtime/assets')
    if (!Array.isArray(data?.assets)) throw new Error('invalid_runtime_assets')
    return data
  } catch (e) {
    // 旧后端没有运行时清单；网络失败或 5xx 不能据此选中同名磁盘旧样本。
    if (e instanceof ApiError && (e.status === 404 || e.status === 405)) return { assets: [] }
    throw e
  }
}

/**
 * 「从素材中移除」：脚本已不在磁盘上的 runtime 素材，摘掉它的登记与物化 cache（绝不动用户文件）。
 * `usedIds` = 当前画布 / 排版里全部面板的 fileId（文档状态在前端，后端据此防守「在用」）。
 * 失败是带稳定 code 的 ApiError：`runtime_asset_in_use` / `runtime_asset_source_present` / `runtime_asset_unknown`。
 */
export const removeRuntimeAsset = (id: string, usedIds: string[]) =>
  jsonFetch<{ removed: boolean; id: string }>('/api/runtime/remove', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ id, used_ids: usedIds }),
  })

/* ------------------ Tavotto Run · native 会话（ADR 0021） ------------------ */

/**
 * 会话状态的**闭集**——与后端 `nativesession.STATES` 同字面量（ADR 0021 §5.1）。
 *
 * 不用几个互相矛盾的 boolean：`running` + `atBarrier` + `dead` 三个布尔有八种
 * 组合，其中五种没有意义，而没有意义的那几种迟早会出现在某条分支上。
 */
export type NativeSessionState =
  | 'pending_confirmation'
  | 'waiting_for_cli'
  | 'starting_python'
  | 'running_script'
  | 'waiting_for_figure'
  | 'barrier'
  | 'continuing'
  | 'ended'
  | 'detached'
  | 'failed'

/** 终态：进了就不再出来（`detached` 也是——Tavotto 已经放手了）。 */
export const NATIVE_TERMINAL_STATES: readonly NativeSessionState[] = [
  'ended',
  'detached',
  'failed',
]

export const isNativeTerminal = (s: NativeSessionState): boolean =>
  NATIVE_TERMINAL_STATES.includes(s)

/**
 * 待确认的一条交接（`nativehandoff.sanitized()` 原样）。
 *
 * **这份里没有 token、没有端口、没有 host，也没有 argv 的值**——前端能提交的
 * 只有 `native_id`，连哪儿是后端的事（ADR 0021 §4）。`arg_count` 只有数量：
 * 确认界面要说得出「带了 3 个参数」，但那些参数的内容不该经过界面。
 */
export interface NativePending {
  native_id: string
  created_at: number
  expires_at: number
  project_root: string
  interpreter: string
  cwd: string
  target_kind: 'script' | 'module'
  target_display: string
  arg_count: number
  command_fingerprint: string
  permission_key: string
  python_version: string
  /** 这个（项目 × 解释器 × schema）此前已被「记住」——无需再问一次 */
  remembered: boolean
}

/** 一条 native 会话对外的全部状态（`NativeSession.public_state()` 原样）。 */
export interface NativeSessionInfo {
  capture_source?: 'ggplot2'
  figure_snapshot_invalidation?: FigureSnapshotInvalidation
  session_id: string
  project_root: string
  interpreter: string
  interpreter_fingerprint: string
  target_kind: 'script' | 'module'
  target_display: string
  cwd: string
  arg_count: number
  python_version: string
  state: NativeSessionState
  barrier_reason: string
  process_pid: number
  stems: string[]
  descriptors: CapturedFigureDescriptor[]
  /** ggplot2 来源的已知失败另带稳定 `code` + `params`（R 适配器发出），文案走 `errors:backend.*`。 */
  script_error: { type?: string; message?: string; code?: string; params?: Record<string, string> } | null
  /** 失败是因为找不到这份数据（Python 以外的语言，ADR 0259）；没认出来就没有 */
  missing_input?: MissingInputOffer
  terminal_error: { code?: string; message?: string } | null
  exit_code: number | null
  figures_captured: number
  started_at: number
  last_event_at: number
  /** 单调递增的事件序号：迟到的事件按它判「这条比我手里的旧」 */
  sequence: number
  /** 此刻能不能做对象级编辑（= 停在屏障上）。后端说了算，前端不自己推 */
  editable: boolean
  /** 谁拥有这个脚本进程：`desktop` = Tavotto 自己起的（可取消、脚本的 input 由界面作答）；`terminal` = 用户的终端 */
  owner?: 'desktop' | 'terminal'
  /** 桌面拥有的会话所属的准备计划号（= 准备报告 `provider.attempt_id`）；终端拥有的为空串，老后端没有 */
  launch_id?: string
  /** 桌面拥有的脚本此刻停在的那一次提问（事实在后端，不属于某个窗口）；没有在等的 = null */
  pending_input?: NativePendingInput | null
  /** 被所有者取消结束的（与脚本自己退出 / 崩溃分开） */
  cancelled?: boolean
}

/** 桌面拥有的脚本里 `input` / `readline` / `read` / `getpass` 停住的那一问（P07，ADR 0126）。 */
export interface NativePendingInput {
  request_id: string
  kind: 'input' | 'readline' | 'read' | 'getpass'
  prompt: string
  /** 口令：密码框作答、不记住、不预填；后端由 `kind` 推出，不信脚本自报 */
  masked: boolean
  ordinal: number
  at: number
}

/** 一次 build 的结果：stems + 描述符 + （如实报的）冲突。 */
export interface NativeBuildResult {
  figure_snapshot_invalidation?: FigureSnapshotInvalidation
  session: NativeSessionInfo
  stems: Record<string, unknown>
  descriptors: CapturedFigureDescriptor[]
  /** 这些 stem 已被另一条还活着的会话占着——**报出来，不静默抢过来** */
  conflicts?: { code: string; stems: string[] }
}

/** 记住过的一条许可（设置里的撤销入口用）。 */
export interface NativePermission {
  permission_key: string
  interpreter: string
  remembered_at: number
  schema: number
}

export const fetchNativePending = (nativeId: string) =>
  jsonFetch<{ pending: NativePending }>(
    `/api/native/pending/${encodeURIComponent(nativeId)}`,
  )

/**
 * 用户点了「运行并连接」。**这一步之后 CLI 才会 spawn 用户的 Python**
 * （ADR 0021 §7）——所以确认之前一行用户代码都没跑。
 *
 * 请求体里只有 `remember`：interpreter / target / host / port 一律由后端从
 * descriptor 文件读。界面确认的是哪条 invocation，执行端就只能执行那条
 * （「请求体不能替换 invocation」由后端用例看护）。
 */
export const approveNativePending = (nativeId: string, remember: boolean) =>
  jsonFetch<{ session: NativeSessionInfo; pj?: string | null }>(
    `/api/native/pending/${encodeURIComponent(nativeId)}/approve`,
    {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ remember }),
    },
  )

/** 用户点了「取消」。CLI 正盯着这份 descriptor，会当场收摊并退出 3。 */
export const cancelNativePending = (nativeId: string) =>
  jsonFetch<{ cancelled: boolean }>(
    `/api/native/pending/${encodeURIComponent(nativeId)}/cancel`,
    { method: 'POST' },
  )

export const fetchNativeSessions = (projectRoot?: string) =>
  jsonFetch<{ sessions: NativeSessionInfo[] }>(
    `/api/native/sessions${
      projectRoot ? `?project_root=${encodeURIComponent(projectRoot)}` : ''
    }`,
  )

/**
 * 在屏障处 build 一次：拿到 stems / descriptors，并绑定 live route。
 *
 * **由界面显式调**，后端不在收到 barrier 事件时自动发——那条事件是在 reader
 * 线程里收到的，而 build 的响应要由**同一个** reader 读回来（ADR 0021 §5.2）。
 */
export const buildNativeSession = (sessionId: string) =>
  jsonFetch<NativeBuildResult>(
    `/api/native/sessions/${encodeURIComponent(sessionId)}/build`,
    { method: 'POST' },
  )

/** 「用 R 运行」的启动参数——后端 `POST /api/native/ggplot2` 的请求体；缺包装好后用同一组重新运行。 */
/** 脚本自己给图写的尺寸（毫米）：`objects` 按 ggsave 的图形对象名；`size_mm` 是全脚本只有一种尺寸时的那一种 */
export interface RScriptSizes {
  size_mm: [number, number] | null
  objects: Record<string, [number, number]>
}

/** 「用 R 运行」对话框预填：修复 AI 为这个脚本记住的 Rscript / 包库（用户在卡上确认过；没记过两项都是 null） */
export const fetchGgplotRuntime = (script: string) =>
  jsonFetch<{ ok: true; rscript: string | null; library: string | null; sizes?: RScriptSizes }>(
    `/api/native/ggplot2/runtime?script=${encodeURIComponent(script)}`,
  )

export interface NativeGgplotLaunch {
  script: string
  object: string
  frame_pt: [number, number]
  /** 用户没手填宽高：以脚本运行时实际存图的尺寸为准，`frame_pt` 只在它没存过图时用 */
  frame_auto?: boolean
  rscript?: string
  library?: string
}

/** 对象名的哨兵：脚本没把图存进变量、只 print / ggsave 过时取 `last_plot()`（后端 `nativeggplot.LAST_PLOT`，同源）。 */
export const NATIVE_GGPLOT_LAST_PLOT = 'last_plot()'

/** 只解析、不执行脚本，列出它里面的 ggplot 对象（名字 + 行号）；`printed` = 脚本画过 / 存过图。 */
export const findNativeGgplotObjects = (req: { script: string; rscript?: string; library?: string }) =>
  jsonFetch<{ objects: { name: string; line: number }[]; printed: boolean }>('/api/native/ggplot2/objects', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(req),
  })

/** 把缺的 R 包装进用户自己的库；点「安装这些包」即同意（联网只发生在这一刻）。失败带 `r_install_failed`。 */
export const installNativeGgplotPackages = (req: { packages: string[]; rscript?: string; library?: string }) =>
  jsonFetch<{ installed: string[]; failed: string[] }>('/api/native/ggplot2/install', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(req),
  })

export const startNativeGgplot = (target: NativeGgplotLaunch) => jsonFetch<{ session: NativeSessionInfo }>('/api/native/ggplot2', {
  method: 'POST',
  headers: { 'Content-Type': 'application/json' },
  body: JSON.stringify(target),
})

export const inviteNativeGgplot = (target: {
  script: string
  object: string
  frame_pt: [number, number]
}) => jsonFetch<{ command: string; expires_in: number }>('/api/native/ggplot2/invitation', {
  method: 'POST',
  headers: { 'Content-Type': 'application/json' },
  body: JSON.stringify(target),
})

export const allowNativeMcpEditing = (sessionId: string) =>
  jsonFetch<{ stem: string; expires_in: number }>(
    `/api/native/sessions/${encodeURIComponent(sessionId)}/allow-mcp`,
    { method: 'POST' },
  )

const nativeAction = (sessionId: string, action: string) =>
  jsonFetch<{ session: NativeSessionInfo }>(
    `/api/native/sessions/${encodeURIComponent(sessionId)}/${action}`,
    { method: 'POST' },
  )

/** 继续运行脚本。**runner 会先把 Figure 恢复成脚本原样**（ADR 0021 §8）。 */
export const continueNativeSession = (sessionId: string) =>
  nativeAction(sessionId, 'continue')

/** 放手：脚本继续正常跑完，Tavotto 不再控制它。**不杀进程。** */
export const detachNativeSession = (sessionId: string) =>
  nativeAction(sessionId, 'detach')

/** 结束用户脚本——**明确的危险操作**，退出码固定 5，不伪装成 continue。 */
export const terminateNativeSession = (sessionId: string) =>
  nativeAction(sessionId, 'terminate')

/**
 * 回答桌面拥有的脚本此刻停在的那一问（`eof` = 「没有输入」，脚本得到 EOF）。脚本在**同一个进程里续跑**；
 * 别的窗口先答了 / 提问已过 → 409 `native_input_not_pending`。口令只经这一个请求，不进任何 store / 日志。
 */
export const answerNativeInput = (sessionId: string, requestId: string, answer: string | null) =>
  jsonFetch<{ session: NativeSessionInfo }>(
    `/api/native/sessions/${encodeURIComponent(sessionId)}/input`,
    {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(
        answer === null ? { request_id: requestId, eof: true } : { request_id: requestId, text: answer },
      ),
    },
  )

/** 结束桌面拥有的脚本进程（运行中 / 停在提问上 / 停在屏障上都行）；真终止，不是放手。 */
export const cancelNativeSession = (sessionId: string) =>
  jsonFetch<{ confirmed: boolean; session: NativeSessionInfo }>(
    `/api/native/sessions/${encodeURIComponent(sessionId)}/cancel`,
    { method: 'POST' },
  )

export const fetchNativePermissions = (projectRoot?: string) =>
  jsonFetch<{ permissions: NativePermission[] }>(
    `/api/native/permissions${
      projectRoot ? `?project_root=${encodeURIComponent(projectRoot)}` : ''
    }`,
  )

export const forgetNativePermission = (permissionKey: string, projectRoot?: string) =>
  jsonFetch<{ removed: boolean }>('/api/native/permissions', {
    method: 'DELETE',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ permission_key: permissionKey, project_root: projectRoot }),
  })

/* ------------------- 外部审阅（ADR 0187） -------------------
 * 作者把当前这张图 / 这份排版的画面分享成一个链接，别人在网页上批；这里只是**本机引擎**的遥控器
 * （WebView 不碰远程，`/api/review/*` 契约见 ADR 0187 §七）。会引出远程请求的只有 `shareReview` / `updateReview`
 * （用户点「生成链接」/「更新到同一链接」）、`revokeReview`（「停止分享」）、`refreshReview` 与回复 / 标记已处理；
 * 其余都是读本机记录。 */

export type ReviewTarget = { kind: 'figure' | 'layout'; id: string }

/** 失败码闭集（与引擎 / 服务端一致；界面按 `review.failure.*` 一码一句） */
export type ReviewFailureCode =
  | 'quota_new_exhausted'
  | 'share_gone'
  | 'too_large'
  | 'rate_limited'
  | 'network'
  | 'server'
  | 'client_error'
  | 'render_failed'
  | 'source_differs'

export type ReviewBox = [number, number, number, number]

export interface ReviewShareSummary {
  share_id: string
  review_url: string
  kind: 'figure' | 'layout'
  target_id: string
  title: string
  note: string
  latest_version: number
  created_at: string
  updated_at: string
  expires_at: string
  revoked: boolean
  expired: boolean
  comment_count: number
  open_count: number
  unread: number
}

export type ReviewAnchor =
  /** `pt`：审阅者点在元素上的那一处（画面比例坐标，0.21.4 起的审阅网页才有） */
  | { kind: 'element'; gid: string; box: ReviewBox; pt?: [number, number] }
  | { kind: 'region'; box: ReviewBox }
  | { kind: 'overall' }

export interface ReviewReply {
  id: string
  from: 'reviewer' | 'owner'
  author: string
  text: string
  created_at: string
}

export interface ReviewComment {
  id: string
  v: number
  anchor: ReviewAnchor
  author: string
  text: string
  resolved: boolean
  created_at: string
  replies: ReviewReply[]
}

export interface ReviewShareDetail extends ReviewShareSummary {
  versions: {
    v: number
    created_at: string
    /** 坐标基准：page = 排版的页面图（导出 scope=canvas 的页面，超出页面的不在快照里）；figure = 整张图 */
    frame?: 'page' | 'figure'
    elements: { gid: string; label: string; bbox: ReviewBox }[]
  }[]
  comments: ReviewComment[]
  verdicts: { v: number; decision: 'approved' | 'changes'; note: string; author: string; at: string }[]
}

export type ReviewStage = 'idle' | 'rendering' | 'uploading' | 'done' | 'failed'
export interface ReviewStatus {
  stage: ReviewStage
  failure: ReviewFailureCode | null
  retryable: boolean
  share: ReviewShareSummary | null
  /** `failure === 'source_differs'`：图文件与脚本当前的输出不一致——两个短摘要与脚本名（选「按脚本当前输出」时摘要原样带回；脚本名用于「先运行脚本」） */
  source_differs?: SourceDiffersPair & { script_name: string }
}

export interface ReviewQuota {
  new_left: number | null
}

export interface ReviewUnread {
  total: number
  latest: { share_id: string; author: string; count: number } | null
}

const reviewPost = (body?: unknown): RequestInit => ({
  method: 'POST',
  headers: { 'Content-Type': 'application/json' },
  body: JSON.stringify(body ?? {}),
})
const rv = (id: string) => `/api/review/shares/${encodeURIComponent(id)}`

export const fetchReviewCapability = () => jsonFetch<{ enabled: boolean }>('/api/review/capability')
/** 额度按线路各自计数（ADR 0233）：带界面语言对应的 `line`；带 `shareId` 时引擎按那份记录所在的线路问 */
export const fetchReviewQuota = (shareId?: string) =>
  jsonFetch<ReviewQuota>(
    `/api/review/quota?line=${currentReviewLine()}${shareId ? `&share_id=${encodeURIComponent(shareId)}` : ''}`,
  )
/** 把当前线路报给引擎（Agent / MCP 的新链接没有界面，用它）：启动与切换界面语言时各报一次；纯本机、不联网 */
export const reportReviewLine = () =>
  jsonFetch<{ ok: boolean }>('/api/review/line', reviewPost({ line: currentReviewLine() }))
export const fetchReviewFor = (t: ReviewTarget) =>
  jsonFetch<{ share: ReviewShareSummary | null }>(
    `/api/review/for?kind=${t.kind}&id=${encodeURIComponent(t.id)}`,
  )
/** `render` = 导出请求里的 `original` / `canvas` 段原样（`lib/reviewRender`）；缺它引擎回 `client_error` */
export type ReviewRender = Pick<ExportRequest, 'original' | 'canvas'>
export const shareReview = (target: ReviewTarget, title: string, note: string, render: ReviewRender, accept?: SourceDiffersPair) =>
  jsonFetch<{ ok: boolean }>(
    '/api/review/share',
    reviewPost({ target, title, note, render, line: currentReviewLine(), ...(accept ? { accept_source_differs: accept } : {}) }),
  )
/**
 * 分享对话框的预览：这一对（图文件 / 脚本）已被用户确认「按脚本当前输出」时，分享会由脚本现画——引擎回那张 PNG，
 * 对话框就画它（用户看到的 = 实际发出去的）；没有这种面板、或出不来回 `null`，调用方照旧画画布里那张。
 */
export async function fetchReviewPreview(target: ReviewTarget, render: ReviewRender, signal?: AbortSignal): Promise<Blob | null> {
  const res = await fetch(
    apiUrl('/api/review/preview'),
    withProject({ method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ target, render }), signal }),
  )
  return res.status === 200 ? res.blob() : null
}
/** 「图文件与脚本当前的输出不一致」的两个短摘要（引擎失败时回的 `source_differs`，选「按脚本当前输出」时原样带回） */
export interface SourceDiffersPair {
  file: string
  script: string
}
/** `target` 只在「额度用满 → 把这张图的画面更新到别的链接上」时给；缺省 = 更新那个链接自己的画面 */
export const updateReview = (
  shareId: string,
  note: string | undefined,
  render: ReviewRender,
  target?: ReviewTarget,
  accept?: SourceDiffersPair,
) =>
  jsonFetch<{ ok: boolean }>(
    '/api/review/update',
    reviewPost({
      share_id: shareId,
      ...(note ? { note } : {}),
      render,
      ...(target ? { target } : {}),
      ...(accept ? { accept_source_differs: accept } : {}),
    }),
  )
/** 选择卡的两张对照图（最近一次因「图文件与脚本当前的输出不一致」失败的那次，只在引擎内存里） */
export const reviewDriftImageUrl = (which: 'file' | 'script') => apiUrl(`/api/review/drift/${which}.png`)
/** 本机所有分享记录（额度用满选择卡列「更新已有的链接」用；local-api.md 之外的补充端点） */
export const fetchReviewShares = () => jsonFetch<{ shares: ReviewShareSummary[] }>('/api/review/shares')
export const fetchReviewStatus = () => jsonFetch<ReviewStatus>('/api/review/status')
export const dismissReview = () => jsonFetch<unknown>('/api/review/dismiss', reviewPost())
export const revokeReview = (shareId: string) =>
  jsonFetch<{ ok: boolean; failure?: ReviewFailureCode }>('/api/review/revoke', reviewPost({ share_id: shareId }))
export const deleteReviewRecord = (shareId: string) => jsonFetch<unknown>(rv(shareId), { method: 'DELETE' })
export const fetchReviewShare = (shareId: string) => jsonFetch<ReviewShareDetail>(rv(shareId))
export const refreshReview = (shareId?: string) =>
  jsonFetch<{ ok: boolean; unread: number }>('/api/review/refresh', reviewPost(shareId ? { share_id: shareId } : {}))
export const replyReviewComment = (shareId: string, commentId: string, text: string) =>
  jsonFetch<{ ok: boolean; comment: ReviewComment }>(
    `${rv(shareId)}/comments/${encodeURIComponent(commentId)}/reply`,
    reviewPost({ text }),
  )
export const resolveReviewComment = (shareId: string, commentId: string, resolved: boolean) =>
  jsonFetch<{ ok: boolean; comment: ReviewComment }>(
    `${rv(shareId)}/comments/${encodeURIComponent(commentId)}/resolve`,
    reviewPost({ resolved }),
  )
export const markReviewRead = (shareId: string) => jsonFetch<unknown>(`${rv(shareId)}/read`, reviewPost())
export const reviewSnapshotUrl = (shareId: string, v: number) =>
  apiUrl(`${rv(shareId)}/versions/${v}/snapshot.png`)
/** 画布相对该分享的最新版本有没有改动（本机比对、不联网）；404 / 422 由调用方按「有改动」处理 */
export const fetchReviewChanged = (shareId: string, render: ReviewRender) =>
  jsonFetch<{ changed: boolean }>('/api/review/changed', reviewPost({ share_id: shareId, render }))
export const fetchReviewUnread = () => jsonFetch<ReviewUnread>('/api/review/unread')

/* ------------------- 高级版授权（ADR 0193） -------------------
 * 本机引擎的遥控器：`status` 纯本机；`activate` / `refresh` / `release` / `checkout` 会引出远程请求，只在用户点了才发。
 * `enabled: false`（正式安装、`PRODUCTION_LIVE = False` 且没设测试端点）= 界面上完全不出现授权入口。 */

export type LicenseFailureCode =
  | 'invalid_code'
  | 'device_limit'
  | 'device_cooldown'
  | 'revoked'
  | 'expired'
  | 'price_unavailable'
  | 'rate_limited'
  | 'network'
  | 'server'
  | 'local_storage'
  | 'client_error'

/** `perpetual` = 买断：在线服务已到期、本地功能永久可用（ADR 0230） */
export type LicenseState = 'none' | 'active' | 'expired' | 'revoked' | 'lapsed' | 'perpetual'

export type LicenseStatus =
  | { enabled: false }
  | {
      enabled: true
      licensed: boolean
      state: LicenseState
      features: string[]
      /** 权益到期时刻（UTC 秒） */
      exp: number | null
      /** 打码后的邮箱（`m***@gmail.com`），只用于显示 */
      email_hint: string
      needs_refresh: boolean
      /** 创始会员（令牌里签了席位号）：永久身份，过期也在，吊销时没有；常规授权没有这个键 */
      founding?: {
        no: number
        since: number
        /** 刻在铭牌上的名字（默认只存本机；没刻 = 空串） */
        name: string
        /** 是否勾选了「在官网支持页展示此名字」（默认假；引擎旧版本没有这个键） */
        public?: boolean
      }
      /** 买断（ADR 0230）：永久可用的本地功能键与维护期末（UTC 秒）；通行证没有这个键，吊销时也没有 */
      perpetual?: { features: string[]; maint_until: number }
    }

const licenseBody = (body?: unknown): RequestInit => ({
  method: 'POST',
  headers: { 'Content-Type': 'application/json' },
  body: JSON.stringify(body ?? {}),
})

export const fetchLicenseStatus = () => jsonFetch<LicenseStatus>('/api/license/status')
export const activateLicense = (code: string) =>
  jsonFetch<LicenseStatus>('/api/license/activate', licenseBody({ code }))
export const setLicensePlateName = (name: string) =>
  jsonFetch<LicenseStatus>('/api/license/plate-name', licenseBody({ name }))
export const setLicensePlatePublic = (isPublic: boolean) =>
  jsonFetch<LicenseStatus>('/api/license/plate-public', licenseBody({ public: isPublic }))
export const refreshLicense = () => jsonFetch<LicenseStatus>('/api/license/refresh', licenseBody())
export const releaseLicense = () => jsonFetch<LicenseStatus>('/api/license/release', licenseBody())
export const licenseCheckout = (lookupKey: string, locale: string, renew = false) =>
  jsonFetch<{ ok: true; url: string }>('/api/license/checkout', licenseBody({ lookup_key: lookupKey, locale, renew }))

/** Stripe 的管理页面地址（取消自动续费、换卡），由前端在系统浏览器打开 */
export const licenseRenewalPortal = (locale: string) =>
  jsonFetch<{ ok: true; url: string }>('/api/license/renewal-portal', licenseBody({ locale }))

/**
 * 账户详情（`GET /api/license/account`，引擎包一层 infra `POST /v1/me`，设备签名 `op = "me"`；失败一律静默降级成 `{ok:false}`）：
 * `tier.key` 是档名（year / season / sprint / other；创始年度也归 year，创始身份看 `status.founding`），`term_days` 是那一笔的时长，
 * `devices` 是这份授权的设备名额，`paid_at` / `exp` 是秒。拿不到 = 这几行不显示。
 */
export type LicenseAccount =
  | {
      ok: true
      tier: { key: string; term_days: number }
      devices: { used: number; limit: number }
      paid_at: number
      exp: number
      /** 买断（`tier.key === 'perpetual'`）的维护期末，UTC 秒 */
      maint_until?: number
      /** 银行卡自动续费开着时才有：下次扣款日，UTC 秒；null = 本期的钱还没到账（待扣或被拒） */
      auto_renew?: { next_at: number | null }
    }
  | { ok: false }
export const fetchLicenseAccount = () => jsonFetch<LicenseAccount>('/api/license/account')

/**
 * 内置 AI 用量（`GET /api/license/usage`，引擎包一层 infra `POST /v1/ai/usage`，设备签名 `op = "ai_usage"`）：
 * `agent_used` = 1 − remaining，0–1 两位小数；`null` = 额度暂时算不准（界面写「用量暂不可用」）。失败 / 403 一律静默降级成 `null`，不报错。
 * 外部审阅今天还剩几次走现有 `GET /api/review/quota` 的 `new_left`，不在这里。
 */
export interface LicenseUsage {
  agent_used: number | null
  /** 这是哪段时间的额度：`refill` = `at` 起补充（带 `front_days` = 前这么多天的已一次发放，之后按天补），`daily` = 已在每日补充，`until` = 不再补充、可用到 `at`。UTC 秒；老服务端没有 */
  period?: { kind: 'refill'; at: number; front_days?: number } | { kind: 'until'; at: number } | { kind: 'daily' }
  /** 今日上限已到时才有：恢复时刻，UTC 秒 */
  day_reset_at?: number
}
export const fetchLicenseUsage = () => jsonFetch<LicenseUsage>('/api/license/usage')

/** Pro 页功能列表里的一项（线上内容，后端已验签并滤掉这一版没有的功能）。`text` 为 null = 没有这种语言 */
export interface OnlineProItem {
  id: string
  feature: string
  icon: string
  demo: string | null
  text: { name: string; line: string } | null
  fallback: { name: string; line: string }
}
/** `items: null` = 没有可用的线上内容，用内置列表。`refresh` 才联网（后端一天最多一次） */
export const fetchOnlineProList = (locale: string, refresh: boolean) =>
  jsonFetch<{ items: OnlineProItem[] | null }>('/api/online-content/pro-list', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ locale, refresh }),
  })

/** 数据出图「为什么不是这张」的线上文字：只有这种语言有的原因码；空 = 全用应用里的译文。`refresh` 才联网（与 Pro 列表同一份文件、同一个节流） */
export const fetchOnlineWhyNot = (locale: string, refresh: boolean) =>
  jsonFetch<{ why_not: Partial<Record<AiDataWhyNotCode, string>> }>('/api/online-content/recommend', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ locale, refresh }),
  })

/* ------------------- 让 AI 整理数据（ADR 0215 接线第 1 期） ------------------- */

export type AiPreparePhase = 'reading' | 'writing' | 'running' | 'checking' | 'cancelling'
export type AiPrepareState = 'running' | 'ready' | 'asking' | 'failed' | 'cancelled' | 'adopted'
/** 失败原因闭集（`prepare_session.AGENT_REASONS` + 收场） */
export const AI_PREPARE_REASONS = ['max_turns', 'budget', 'tool_error_loop', 'auth', 'quota', 'refused', 'network', 'internal', 'cancelled', 'timeout', 'check_not_passed'] as const

/** 轮询回的会话：只有闭集码与整数（不含文件内容、列名、路径、用户的话、脚本输出） */
export interface AiPrepareSession {
  sid: string
  state: AiPrepareState
  round: number
  phase: AiPreparePhase | null
  reason: string
  last_round: { ok: boolean; reason: string } | null
  has_result: boolean
  /** AI 在等用户回复（`asking`，或已有结果时的反问）；老后端没有这个字段 */
  question?: boolean
  /** 对话记录的版本号：变了才需要再取一次（轮询不带任何文字） */
  transcript_rev?: number
  budget: { turns: [number, number]; tokens: [number, number]; seconds: [number, number]; checks: [number, number] }
  result?: { rows_in: number; rows_out: number; dropped_rows: number; columns: number; numeric_columns: number; accounting: string; determinism: string }
}

/** AI 做的四类步骤（闭集码；连着的同类并成一条，`n` 是次数） */
export type AiPrepareStepCode = 'reading' | 'writing' | 'running' | 'checking'
/** 对话记录的一条（`GET /api/ai/data-prepare/<sid>/transcript`）：只在内存里，不进日志 / 遥测 */
export type AiPrepareTranscriptItem =
  | { kind: 'user'; round: number; text: string; default: boolean }
  | { kind: 'step'; round: number; code: AiPrepareStepCode; ok: boolean; n: number }
  | { kind: 'ai'; round: number; text: string; role: 'note' | 'question' | 'summary'; /** 选择题：2–4 个短语；没有 = 开放题 */ options?: string[]; /** 一次问几件事：「先问清」表单（ADR 0245 第三期） */ fields?: ChangePlanAnswerField[] }
  /** `connection`：登录失败（`auth`）且知道是哪一个连接时，它的显示名 */
  | { kind: 'end'; round: number; ok: boolean; reason: string; connection?: string }
export interface AiPrepareTranscript {
  rev: number
  items: AiPrepareTranscriptItem[]
}

const prepareInit = (body: unknown): RequestInit => ({ method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) })

export const aiDataPrepareStart = (body: { data: string; instruction?: string; client_request_id?: string; locale?: string }, pj?: string | null) =>
  jsonFetch<AiPrepareSession>('/api/ai/data-prepare/start', prepareInit(body), pj)

export const aiDataPrepareGet = (sid: string, pj?: string | null) => jsonFetch<AiPrepareSession>(`/api/ai/data-prepare/${encodeURIComponent(sid)}`, undefined, pj)

export const aiDataPrepareTranscript = (sid: string, pj?: string | null) =>
  jsonFetch<AiPrepareTranscript>(`/api/ai/data-prepare/${encodeURIComponent(sid)}/transcript`, undefined, pj)

export const aiDataPrepareCancel = (sid: string, pj?: string | null) =>
  jsonFetch<AiPrepareSession>(`/api/ai/data-prepare/${encodeURIComponent(sid)}/cancel`, prepareInit({}), pj)

export const aiDataPrepareContinue = (sid: string, body: { instruction: string; client_request_id?: string; locale?: string }, pj?: string | null) =>
  jsonFetch<AiPrepareSession>(`/api/ai/data-prepare/${encodeURIComponent(sid)}/continue`, prepareInit(body), pj)

export const aiDataPrepareDiscard = (sid: string, pj?: string | null) =>
  jsonFetch<AiPrepareSession>(`/api/ai/data-prepare/${encodeURIComponent(sid)}/discard`, prepareInit({}), pj)

// ---- 助手面板的「从数据出图」（ADR 0236 第 3b 期，`/api/ai/data-chat/*`）----
export interface AiDataChatAvailability {
  available: boolean
  /** 这次会用哪种连接（隐私说明那一句按它选）；不可用 = null */
  connection: 'hosted' | 'key' | 'cli' | null
  reason: 'disabled' | 'no_connection' | null
}

export type AiDataChatItem =
  | { kind: 'user'; text: string }
  | { kind: 'ai'; text: string; options: string[]; /** 一次问几件事：「先问清」表单（ADR 0245 第三期） */ fields?: ChangePlanAnswerField[] }
  | { kind: 'handoff'; file: { path: string; sheet: string | null }; picks: Record<string, string | string[]> }

export interface AiDataChatHandoff {
  file: { path: string; sheet: string | null }
  /** 只有 `x` / `y` / `group`（列名或 `none`）；确认题不在这里 */
  picks: Record<string, string | string[]>
  candidates: number
  recommended: string | null
}

export interface AiDataChat {
  id: string
  state: 'running' | 'handoff' | 'asking' | 'answered' | 'failed' | 'cancelled'
  /** 失败的闭集码：auth / quota / network / budget / internal / no_options */
  reason: string | null
  connection: 'hosted' | 'key' | 'cli' | null
  rounds: number
  max_rounds: number
  rev: number
  items: AiDataChatItem[]
  handoff: AiDataChatHandoff | null
}

export const aiDataChatAvailability = (pj?: string | null) =>
  jsonFetch<AiDataChatAvailability>('/api/ai/data-chat/availability', undefined, pj)

export const aiDataChatStart = (body: { text: string; folder?: string | null; client_request_id?: string }, pj?: string | null) =>
  jsonFetch<AiDataChat>('/api/ai/data-chat/start', prepareInit(body), pj)

export const aiDataChatGet = (sid: string, pj?: string | null) =>
  jsonFetch<AiDataChat>(`/api/ai/data-chat/${encodeURIComponent(sid)}`, undefined, pj)

export const aiDataChatReply = (sid: string, body: { text: string; client_request_id?: string }, pj?: string | null) =>
  jsonFetch<AiDataChat>(`/api/ai/data-chat/${encodeURIComponent(sid)}/reply`, prepareInit(body), pj)

export const aiDataChatCancel = (sid: string, pj?: string | null) =>
  jsonFetch<AiDataChat>(`/api/ai/data-chat/${encodeURIComponent(sid)}/cancel`, prepareInit({}), pj)

/** 输入框这句话去哪（规则说不清时才问，`engine/ai_data_route.py`）：模型判不成就回 `fallback`（`via: 'rule'`），从不因判不成报错 */
export interface AiDataRouteRequest {
  text: string
  /** 这句话里点到的数据文件（项目相对路径） */
  files: string[]
  /** 当前图的脚本（选着图时）；选着画布对象时不给 */
  script?: string | null
  /** 「从数据出图」的 AI 正在问的那句 */
  question?: string | null
  target: 'figure' | 'selection'
  fallback: 'edit' | 'data'
}

export interface AiDataRoute {
  route: 'edit' | 'data'
  via: 'model' | 'rule'
  reason: string | null
}

export const aiDataChatRoute = (body: AiDataRouteRequest, pj?: string | null, signal?: AbortSignal) =>
  jsonFetch<AiDataRoute>('/api/ai/data-chat/route', { ...prepareInit(body), signal }, pj)

/** 这个后端有没有开「让 AI 整理数据」：读「读懂数据」的选择（只读、不联网，回 `prepare` = 子开关）——总开关关着回 404 `taf_disabled`，子开关关着 `prepare` 为 false。
 * 不再对一个编出来的会话号发 GET 探测（那会在每次打开项目时让控制台出一条红色 404 `prepare_not_found`）。 */
export async function aiDataPrepareAvailable(pj?: string | null): Promise<boolean> {
  try {
    const { understanding } = await aiDataChoiceGet(pj)
    return understanding.prepare !== false
  } catch {
    return false
  }
}
