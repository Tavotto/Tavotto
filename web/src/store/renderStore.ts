import { installMomentSources, TIMELINE_THUMB_PX, type PanelSource, type ThumbSources } from '@/lib/momentCapture'
import { validComputedFrame, type ComputedRenderFrame } from '@/lib/chartFrame'
import { chartRequestIdentity, chartSourceFields, type ChartRenderProfile } from '@/lib/chartSource'
import { hasFigureSnapshotPreview } from '@/lib/figureSnapshotPreview'
import { figureOriginFor, figureOriginIdentity, registerPendingFigureRender, sameFigureOrigin, validFigureOrigin } from '@/lib/figureSnapshot'
import { artifactKeySuffix, artifactRequestFields, artifactValidationIssue, ArtifactValidationError, verifiedSource, verdictFromResponse, policyOfGuard, retryArtifactEntry, subjectOf, type AdoptionGuard, isAdoptedPanel, adoptionGuardOf, invalidateArtifactEntry } from '@/lib/artifactValidation'
import { useMemo } from 'react'
import { perfRenderApplied, perfRenderBegin, perfRenderResponse } from '@/perf/core'
import { msg, type UiMessage } from '@/i18n'
import { create } from 'zustand'
import { useShallow } from 'zustand/react/shallow'
import {
  DEPENDENCY_PREPARATION_CODE,
  ENVIRONMENT_CODES,
  WORKDIR_CODES,
  EngineError,
  engineErrorMsg,
  engineRender,
  engineStop,
  verifyFigureOriginRender,
  enginePreviewPngSnapshot,
  enginePreviewPng,
  panelSrc,
  type DependencyPreparationOffer,
  type DependencyRepairOffer,
  type Manifest,
  type EngineRenderResponse,
  MISSING_INPUT_CODE,
  type MissingInputOffer,
  type ProjectEnvFailure,
  type WorkdirConfirmation,
  INPUT_REMAP_CHANGED_CODE,
  type PreparingStage,
} from '@/lib/api'
import { engineTransport } from '@/lib/engineTransport'
import { RENDER_DEFERRED_CODE, type RenderPurpose } from '@/lib/renderPurpose'
import { pngManifestOf, useMountedPngStore } from '@/store/mountedPngStore'
import { currentProjectId } from '@/lib/session'
import { noticeWorkdirHint, workdirHintOwner, type WorkdirHintNoticeDeps } from '@/lib/workdirHintNotice'
import { failedWriteOwner, keptAsideOwner, noticeFailedWrites, noticeKeptAside, lockedWriteOwner, noticeLockedWrites } from '@/lib/lockedWriteNotice'
import { captureProjectEpoch } from '@/lib/projectEpoch'
import { observeFigureExecution, observeFigureOriginAdoption } from '@/lib/figureExecutionEvents'
import { recordFigureExecutionProof } from '@/lib/figureExecutionProof'
import { resolvePreview, VECTOR_PREVIEW, type PreviewMetadata } from '@/lib/previewBudget'
import { useAssetStore } from '@/store/assetStore'
import { cancelPreviewTasks, pruneScheduledRenders, trialAfterPreviews } from '@/store/previewQueue'
import { useEnvStore } from '@/store/envStore'
import { useUiStore } from '@/store/uiStore'
import type { CanvasObject, ChartSourceRef, FigureDocument, FigureOrigin, PanelChartState, PanelObject } from '@/types/document'
import { fileHash, recordDiagnosticEvent, variantHash } from '@/diagnostics'
import { notifyReconstructionReview, useSourceBackedReview } from '@/store/sourceBackedReview'
import { classifyArtifactFailure } from '@/lib/artifactReason'

/** 回包到达时用户已点「停止」：内部信号，走 `render()` 的 catch 统一收尾，不外露 */
class RenderStoppedError extends Error {}

/** 即使替代传输不实现 abort，看门狗和「停止」也必须能结束本地等待。 */
function untilAbort<T>(request: Promise<T>, signal: AbortSignal): Promise<T> {
  return new Promise((resolve, reject) => {
    const cancel = () => reject(new RenderStoppedError())
    if (signal.aborted) cancel()
    else signal.addEventListener('abort', cancel, { once: true })
    request.then(
      (value) => { signal.removeEventListener('abort', cancel); resolve(value) },
      (error) => { signal.removeEventListener('abort', cancel); reject(error) },
    )
  })
}

export type RenderStatus = 'idle' | 'rendering' | 'ready' | 'error'

const PREPARING_STAGES: readonly PreparingStage[] = ['environment', 'starting']

/** 两个准备阶段里靠后的那个（任一为空取另一个）。 */
function laterStage(a: PreparingStage | undefined, b: PreparingStage | undefined): PreparingStage | undefined {
  if (!a) return b
  if (!b) return a
  return PREPARING_STAGES.indexOf(b) > PREPARING_STAGES.indexOf(a) ? b : a
}

/** 文件级等待；准备阶段尚不知道会话是否为冷启动。时间只用于本地显示。 */
export interface BuildingInfo {
  cold: boolean
  cost: string
  phase?: 'preparing' | 'rendering'
  /** 准备阶段走到哪一步（#479）；进了 rendering 就不再看它 */
  stage?: PreparingStage
  startedAt?: number
}

/**
 * 「首次构建」= 冷启动、或还在准备运行环境：这一档等待很长，由左栏「图内」抽屉的「正在准备图」一处说
 * （`components/left/BuildProgressList`），画布角标、属性栏、顶栏胶囊都不再各说一遍。
 * 判据只有这一处；热路径的普通重画（一两秒）不算，仍走原来的角标。
 */
export const isFirstBuild = (info: BuildingInfo | undefined | null): boolean =>
  !!info && (info.cold || info.phase === 'preparing')

export interface PanelRender {
  figureOrigin?: FigureOrigin
  /** 真正产生这份 SVG/manifest 的请求项目；旧宿主种子缺省时只在当前项目内使用。 */
  projectId?: string | null
  /** 只有显式 chart 请求才出现；用于拒绝同文件另一张计算图表的显示退路。 */
  chartRequest?: string
  /** 后端同一次 SVG/manifest draw 的完整计算图表渲染身份。 */
  chartRevision?: string
  /** 这份渲染态属于哪个素材文件（文件级操作靠它反查，见 markStale / reset） */
  fileId: string
  artifactValidation?: AdoptionGuard
  rev: number
  manifest: Manifest | null
  /**
   * native-manifest/2 计算框：这次实际 SVG draw 的外框声明（闭式形状判据的唯一
   * 出处是引擎 `engine/chartframe.py`，前端消费方 `lib/chartFrame.ts`）。从响应
   * 顶层 `render_frame`（稳定出口）或 `manifest.render_frame` 读，经
   * `validComputedFrame` 收下；/1、老后端、畸形声明都没有它（undefined）。
   * 采用进文档的唯一入口是 `actions.adoptComputedFrame`。
   */
  renderFrame?: ComputedRenderFrame
  /** 已处理好的 SVG 文本（去掉 width/height，铺满容器） */
  svg: string | null
  /**
   * `svg` 这份 payload 有多大（字节）。**`svg === null` 时恒为 0**——这一对
   * 是驻留记账的唯一依据（`residentSvgBytes`），拆开就会算出一个谁都对不上的数。
   *
   * 取值优先用后端的 `preview.svg_bytes`（`stat().st_size`，与硬闸量的是同一个
   * 东西）；老后端没给时退回 `svg.length`。**两条路都不复制字符串**——为了量
   * 一个「太大了」的东西再复制它一遍，正是这套预算要防的那件事。
   *
   * 口径上的两点偏差是已知且刻意接受的：① `prepareSvg` 之后的串比原文少了
   * `width`/`height`、多了一段 style，差几十字节；② UTF-8 字节数在纯 ASCII 的
   * matplotlib 路径数据上等于 JS 里的驻留字节数，图内中文多的时候**高估**
   * （UTF-8 3 字节 / JS 2 字节）。内存预算宁可高估。
   */
  svgBytes: number
  /**
   * 这一版的矢量 payload 被字节预算清掉了（`SVG_RECENT_BUDGET_*`）。
   *
   * **它不是「渲染失败」，也不是 raster 档**：manifest / rev / lastPatches /
   * timings 一个字都没丢，几何权威照旧是这一版（不变量 4）。丢的只有 SVG 源文本。
   * 三条后果，缺一不可：
   *
   *   1. `panelDisplayView` 报 `kind: 'evicted'`——诚实地说「挂的就是这一版，
   *      只是画法改成位图」，而不是掉进 `fallback` 去显示**另一个变体**的图；
   *   2. `PanelView` 与 raster 走同一条位图链路，画面不空（ADR 0022 §8）；
   *   3. `useEngineSync` 会为它重排一次渲染——MCP 内嵌画布**没有**第二条取像素
   *      的路（`previewPngUrl` 只在 raster 档有缓存位图），重画是那里唯一的出路。
   */
  svgEvicted: boolean
  /**
   * 这份 payload 是在第几号请求上落地的（`requestSeq`）。**驱逐顺序的唯一尺子**：
   * 跨文件比较时 `recent` 的下标不可比，而全局预算恰恰要跨文件排序。
   * 没有 payload 时是 0。
   */
  svgSeq: number
  /**
   * 这一版该用哪种预览表示法（ADR 0022）。老后端不返回 `preview` 时是
   * `VECTOR_PREVIEW`，行为与从前逐字节一致。
   *
   * `mode === 'raster'` ⇒ **`svg` 必然是 null**，而且那是刻意的：引擎按硬闸
   * 决定不把那份 SVG 读进内存（issue #181）。这不是渲染失败，`status` 照样是
   * `'ready'`、`manifest` 照样在——画布改用位图显示，命中层与几何权威一个字
   * 都不放松（不变量 4）。
   */
  preview: PreviewMetadata
  status: RenderStatus
  /**
   * 失败原因（**描述符**，不是翻译好的字符串）。渲染失败会一直挂在 store 里
   * 直到这一版重新画成功或再次失败——heavy 脚本的看门狗档位是 15 分钟，
   * 中途用户在设置里切了界面语言，周围文案即时跟着换，唯独这条角标会永远
   * 停在旧语言（参数已经拼死在字符串里，再也换不回来）。
   * 后端/脚本原文属于诊断材料、不翻译，用 `literal()` 原样透出。
   */
  error: UiMessage | null
  /**
   * 机器可读的失败原因。属于 ENVIRONMENT_CODES 的那几个是「缺件」而不是
   * 「脚本报错」，界面给出口而不是 traceback。
   */
  code: string
  /** code === 'missing_dependency' 时缺的那个包名 */
  module: string
  /** 后端缺依赖分类；消费事实，不在前端根据模块名再判平台 */
  installRoute?: string
  /**
   * `missing_dependency` 且**项目环境自动接手也没成**时的结构化原因
   * （ADR 0018）：找不到 venv / 找到了但也没这个包 / 没有 matplotlib /
   * Python 版本不支持。界面据此给四种不同的恢复引导。
   */
  projectEnv: ProjectEnvFailure | null
  /**
   * `missing_dependency` 时「这个包能怎么修」（ADR 0019）：解析出来的包名、
   * 可选的安装目标、还剩几轮。null = 后端没给（老服务端 / 没打开项目）。
   */
  dependencyRepair: DependencyRepairOffer | null
  /**
   * `workdir_confirmation_required`（U03）时后端给的「先选运行目录」载荷。留在条目上是为了
   * 用户在确认框里点了「稍后」之后，错误块里还能再把它打开——不留的话那扇门只开一次。
   */
  confirmation: WorkdirConfirmation | null
  /** `dependency_preparation_required`（U04）时后端给的联合计划载荷（同上：留着能再开） */
  dependencyPreparation: DependencyPreparationOffer | null
  /** 数据找不到（ADR 0106）时「指认数据位置」的载荷（同上：留着，关了对话框还能从错误块再开） */
  missingInput: MissingInputOffer | null
  /** 沙盒里落空、脚本目录里找得到时的「在脚本目录里运行」引导（#1254）；码不变，错误块据此多给一个入口 */
  workdirHint: WorkdirConfirmation | null
  traceback: string
  warnings: string[]
  /** 最近一次成功渲染的阶段计时（毫秒，键见 api.ts）；暂不做 UI */
  timings: Record<string, number>
  /** 脚本文件变了，当前 SVG 已过期 */
  stale: boolean
  /** 最近一次成功渲染所用的 patches，用于判断是否需要重渲染 */
  lastPatches: string | null
  /** 已排队但尚未完成的 patches，避免同一批改动被重复排期 */
  wantPatches: string | null
  /**
   * 后端对这一版的**后台补渲染**说了「暂缓」（会话池已满，`RENDER_DEFERRED_CODE`）：记下是哪一版。
   * 同步器据此不再以后台身份重发同一版（否则每次渲染态变化都重试一遍，白占一个请求）；用户进编辑 / 脚本变更 /
   * 值变了 = 这一版不再是「后台」或不再是这一版，照常发。成功渲染与 `markStale` 清它。
   */
  deferredPatches?: string | null
  /**
   * 最近一次渲染用的预览 dpi；null = 默认（定稿质量）。
   * 连续调整期间含图像的面板会降质换快显，松手后必须有人把它重发成
   * 默认 dpi——这个字段就是「现在这张是临时低清」的唯一标记。
   */
  previewDpi: number | null
  /**
   * 这一次失败的发生序号（`++failureSeq`，只在落成 `error` 那一刻写）。右下角失败卡靠它认「同一次失败」：
   * 用户关掉后不重弹，重新失败（序号变大）才再弹
   */
  failSeq?: number
}

const EMPTY: PanelRender = {
  fileId: '',
  rev: 0,
  manifest: null,
  svg: null,
  svgBytes: 0,
  svgEvicted: false,
  svgSeq: 0,
  preview: VECTOR_PREVIEW,
  status: 'idle',
  error: null,
  code: '',
  module: '',
  projectEnv: null,
  dependencyRepair: null,
  confirmation: null,
  dependencyPreparation: null,
  missingInput: null,
  workdirHint: null,
  traceback: '',
  warnings: [],
  timings: {},
  stale: false,
  lastPatches: null,
  wantPatches: null,
  previewDpi: null,
}

/**
 * 渲染态的键：**文件 + 变体**，而不是文件。
 *
 * 复制面板（structuredClone）保留原 fileId，画布上完全可能出现两个指向同一
 * 文件、overrides 不同的面板——那是两张不同的图，各有各的 SVG 与 manifest。
 * 以前按 fileId 索引，只能靠「裁出一个说了算的面板」回避，输家显示的就是
 * 赢家的图。现在各存各的，worker 里那份 live figure 轮流全量重放即可
 * （patch_apply≈0ms、热画 17–28ms，见 docs/perf-baseline.md）。
 *
 * 分隔符用空格是安全的：变体串是 JSON 数组或显式 chart 请求对象，以 `[` / `{` 开头，
 * 拼出来的键不可能与另一个「文件名里带空格」的组合撞上。
 */
export function renderRequestIdentity(patches: unknown[], chart?: PanelChartState, chartSource?: ChartSourceRef, origin?: FigureOrigin, renderProfile?: ChartRenderProfile): string {
  if (origin !== undefined) return JSON.stringify({ patches, chart, chart_source: chartSource, figure_origin: JSON.parse(figureOriginIdentity(origin)) })
  if (chartSource !== undefined) return JSON.stringify({ patches, chart, chart_source: chartSource, ...(renderProfile !== undefined ? { render_profile: renderProfile } : {}) })
  return chart ? JSON.stringify({ patches, chart, ...(renderProfile !== undefined ? { render_profile: renderProfile } : {}) }) : JSON.stringify(patches)
}

export function renderKey(fileId: string, patches: unknown[], guard?: unknown, chart?: PanelChartState, chartSource?: ChartSourceRef, origin?: FigureOrigin, renderProfile?: ChartRenderProfile): string {
  return `${fileId} ${renderRequestIdentity(patches, chart, chartSource, origin, renderProfile)}${artifactKeySuffix(guard)}`
}

/** 面板 → 它自己那份渲染态的键（唯一出处，消费方一律用它取状态） */
export function renderKeyOf(panel: PanelObject): string {
  const origin = figureOriginFor(panel)
  return renderKey(panel.fileId, panel.overrides, origin === undefined ? adoptionGuardOf(panel) : undefined, panel.chart, panel.chartSource, origin, panel.chartFrame?.renderProfile)
}

/** 这个变体是否仍属于画布上的某个副本（不含只留作撤销或显示退路的旧值）。 */
export function hasRenderVariant(objects: readonly CanvasObject[], fileId: string, key: string): boolean {
  return objects.some(o => o.type === 'panel' && o.fileId === fileId && renderKeyOf(o) === key)
}

/** 只有调度器知道请求来自哪份文档。回包先核对这份文档与仍在使用的变体。 */
interface PreviewOwner {
  [completedRedraw]?: FullRedraw
  epoch: number
  sameDocument: () => boolean
  live?: () => boolean
  hasFile: () => boolean
}

/** Display history is confined to one historical input; ordinary Python keeps its original index. */
export function renderSourceKey(panel: PanelObject): string {
  return sourceKey(panel.fileId, figureOriginFor(panel))
}

function sourceKey(fileId: string, origin?: FigureOrigin): string {
  return origin === undefined ? fileId : JSON.stringify([fileId, figureOriginIdentity(origin)])
}

function renderSourceOf(render: PanelRender): string { return sourceKey(render.fileId, render.figureOrigin) }

// 只为已校验且仍驻留的结果记下原始开头。正文与已处理的 SVG 共享，不缓存第二份大字符串。
type SvgPrefix = { original: string; offset: number }
const svgPrefixes = new WeakMap<PanelRender, SvgPrefix>()

// DOMParser 会把属性里的换行换成空格。只在整份 XML 已通过验证、且能在
// 有界的开头内无歧义地切出根标签时保留原正文。注释、内部声明、空根等
// 其它形状走整份序列化。根属性始终由 XMLSerializer 生成。
const SVG_HEAD_LIMIT = 4096
const SVG_HEAD = /^\s*(?:<\?xml\s[^<>]*\?>\s*)?(?:<!DOCTYPE\s+svg\s(?:[^"'<>[\]]|"[^"<>]*"|'[^'<>]*')*>\s*)?<svg(?=[\s>])(?:[^"'<>]|"[^"]*"|'[^']*')*>/

function panelSvg(root: Element, text: string) {
  const serializer = new XMLSerializer()
  const head = SVG_HEAD.exec(text.slice(0, SVG_HEAD_LIMIT))
  if (head && !head[0].endsWith('/>') && text.trimEnd().endsWith('</svg>')) {
    const empty = serializer.serializeToString(root.cloneNode(false))
    const start = empty.replace(/(?:\/>|><\/svg>)$/, '>')
    if (start !== empty) return start + text.slice(head[0].length)
  }
  return serializer.serializeToString(root)
}

/**
 * matplotlib 的 SVG 自带 pt 单位的 width/height，去掉后配合
 * preserveAspectRatio=none 才能精确铺满面板框（面板宽高由文档决定）。
 */
function prepareSvg(text: string, previous?: PanelRender): { svg: string; prefix?: SvgPrefix } {
  const known = previous && svgPrefixes.get(previous)
  if (known && previous?.svg && text.startsWith(known.original) &&
      text.slice(known.original.length) === previous.svg.slice(known.offset)) {
    // 完整输入逐字相等。只复用 SVG；几何、编辑版本、来源、执行凭证仍逐次验证。
    return { svg: previous.svg, prefix: known }
  }
  const doc = new DOMParser().parseFromString(text, 'image/svg+xml')
  const root = doc.documentElement
  if (root?.nodeName !== 'svg' || (root.namespaceURI && root.namespaceURI !== 'http://www.w3.org/2000/svg') ||
      doc.getElementsByTagName('parsererror').length) {
    throw new EngineError('The rendered SVG preview is invalid.', '', 'render_preview_invalid')
  }
  root.removeAttribute('width')
  root.removeAttribute('height')
  root.setAttribute('preserveAspectRatio', 'none')
  root.setAttribute('style', 'width:100%;height:100%;display:block')
  const svg = panelSvg(root, text)
  // 不猜 XML 结构：序列化可能改写整个正文。只有两份尾部逐字相等，才可以
  // 由已存的字符串精确还原原文。开头过大就放弃复用；拷出小串避免切片钉住原文。
  const offset = svg.indexOf('>') + 1
  const end = text.length - (svg.length - offset)
  if (end > 0 && end <= SVG_HEAD_LIMIT && text.slice(end) === svg.slice(offset)) {
    return { svg, prefix: { original: Array.from(text.slice(0, end)).join(''), offset } }
  }
  return { svg }
}

/** 通知轨提醒（`lib/workdirHintNotice`）要的两个 store 句柄：由持有它们的这一层递进去，lib 不 import store */
export const workdirHintDeps = (): WorkdirHintNoticeDeps => ({
  ui: useUiStore.getState(),
  decided: useEnvStore.getState().env?.project?.workdir?.decided,
  request: (hint, projectId) => useEnvStore.getState().requestWorkdirConfirmation(hint, projectId),
})

/** 诊断用：这次渲染是怎么被触发的。**与渲染行为无关**，只进 trace */
export type RenderRequestPolicy = 'immediate' | 'defer' | 'none' | 'sync'

export interface RenderState {
  /** 键见 renderKey()：一个面板变体一条 */
  byKey: Record<string, PanelRender>
  /**
   * 文件级：脚本已经领先于磁盘上的 PDF/PNG，显示必须走引擎而不是 /api/render。
   * AI 改完脚本、watcher 报出文件变更后置位。**与变体无关**，而且必须在
   * 「这个文件还一个变体都没渲染过」时也成立——同步器正是靠它决定要不要
   * 立刻重建。
   */
  tracked: Record<string, boolean>
  /**
   * 每个文件最近一次**画成功**的那个变体键。用途只有一个：面板改了一个值之后
   * 变体键当场就变了，新键还没有图——不接着显示上一张的话，画布会在每一次
   * 输入时闪回磁盘原图（heavy 脚本上就是几秒钟的闪烁），属性页与命中测试
   * 也会跟着空一拍。见 panelRender()。
   */
  latest: Record<string, string>
  /**
   * `latest` 是**按请求顺序**推进的，不是「谁最后返回谁说了算」。
   * 撤销之后新变体先回来、旧变体的响应姗姗来迟时，后者不许把显示拽回旧图。
   * 存的是那次成功所对应的请求序号。
   */
  latestSeq: Record<string, number>
  /**
   * 已采用面板（ADR 0139）**属性表专用**的上一版 manifest，键 = fileId + 采用 guard 后缀。
   * 只由真实的采用渲染成功写入；**不写 `latest`**（那里刻意不写是来源隔离）。
   * 只供 `sameGuardFallbackManifest` 读；来源失效（rejectArtifactRenders）/ 忘掉文件 / 清场时一并删。
   */
  adoptedManifest: Record<string, Manifest>
  /**
   * 每个文件**最近成功的若干个变体键**（新的在前，上限 RECENT_VARIANTS）。
   * 撤销 / 版本恢复的落点几乎总在这几档里：留着就能当场把精确 SVG 与 manifest
   * 换回来（选择框也跟着立刻复位），而不是文档已经退回、画面还挂着退回前那张。
   * 上限是硬的——不设上限等于把一次长编辑的每一版 SVG 全留在内存里。
   */
  recent: Record<string, string[]>
  /**
   * 文件级：引擎说这张 live Figure **与文档不一致**（撤掉的改动还原不回去，Codex #549
   * 第八轮）。成功响应的 `unrestored > 0` 置位、`= 0` 解除；被后端以
   * `native_figure_inconsistent` 拒绝的渲染同样置位。**不写进变体条目**：不一致是
   * 那一份 Figure 的事实，撤销落到一个早先画干净的变体上（命中缓存、不发请求）时，
   * 按变体读会把它读成「好了」。只有 native 面板读它（`nativePanelState`）。
   */
  inconsistent: Record<string, boolean>
  get: (key: string) => PanelRender
  patch: (key: string, next: Partial<PanelRender>) => void
  /**
   * 文件级「正在准备/构建」（SSE 的 preparing/started/done/failed，只带 fileId）。
   * **不写进变体条目**：manifest / status 属于某个具体变体，被一条文件级事件
   * 盖掉的话，同文件另一个副本会永远转着圈——它自己根本没在渲染，也就没人
   * 来把那个状态收掉。冷启动提示本来就是文件粒度的（worker 一个 stem 一份）。
   */
  building: Record<string, BuildingInfo>
  noteBuilding: (fileId: string, info: BuildingInfo | null) => void
  /**
   * 文件级：用户点了角标上的「停止」，这个文件的构建被放弃（`stopBuild`）。角标据此说「已停止」并给「重新运行」。
   * 任何一次新的渲染起跑、脚本变更（`markStale`）、`reset` 都清它——它只回答「用户停掉之后，有没有人再叫它动过」。
   */
  stopped: Record<string, boolean>
  /**
   * 停止这个文件正在进行的构建：丢掉在途请求与排队的待办、撤掉「构建中」，并通知后端硬杀工作进程。
   * 变体条目回到发请求之前的样子（有过一版就仍是那一版，没有就 idle）；**`wantPatches` 保留**——同步器据此
   * 不会把刚停掉的这一版又自动发出去，要等「重新运行」（`resumeBuild`）或下一次真实的改动。
   */
  stopBuild: (fileId: string) => void
  /** 「重新运行」：清掉已停止并按脚本变更同一条路径重排（`markStale`），同步器随即重新渲染 */
  resumeBuild: (fileId: string) => void
  /** 响应落定的兜底：这个文件没有变体还在渲染 / 在途时撤掉文件级「构建中」（SSE 终局事件丢了也不会一直挂着） */
  settleBuilding: (fileId: string) => void
  /** 渲染并取回 SVG（与 manifest 同一响应）；同键渲染中重复调用只保留最后一次待办。
   *  `policy` 只进诊断事件，**不影响任何渲染行为**——它是「这次是定稿还是防抖」
   *  的说明，缺省按 immediate 记。
   *  `epoch`：延迟发起的调用方在**排渲染那一刻**取的 `renderEpoch()`；与当前代际不符
   *  时整次作废。同步调用不传，按调用那一刻的代际算。 */
  render: (
    fileId: string,
    patches: unknown[],
    previewDpi?: number,
    policy?: RenderRequestPolicy,
    epoch?: number | PreviewOwner,
    artifactValidation?: AdoptionGuard | null,
    /** 缺省 foreground；`neighbour` 见 `lib/renderPurpose`（调度只住 `renderScheduler`，别处不要传）。 */
    purpose?: RenderPurpose,
    chart?: PanelChartState,
    chartSource?: ChartSourceRef,
    figureOrigin?: FigureOrigin,
    /** 计算图表的坐标合同（`panel.chartFrame?.renderProfile`）；/1 面板不传。 */
    renderProfile?: ChartRenderProfile,
  ) => Promise<void>
  /** 脚本变更：转入引擎跟踪并清掉该文件**全部变体**的 lastPatches */
  markStale: (fileIds: string[]) => void
  /**
   * 环境变了（装完缺的那个包、换了解释器）：把**所有因缺件失败**的面板
   * 重新排队。
   *
   * 少了这一步，「点一次「安装并继续」→ 图出来」这条主路根本走不完：
   * 失败那次的 `wantPatches` 仍等于当前 overrides，`useEngineSync` 会
   * 认为「这一版已经排过了」直接跳过，于是卡片停在原地，用户要么改点
   * 别的、要么刷新页面才看得到图（Codex 评审 P1）。
   *
   * 按**错误码**收面板而不是按脚本名：同一个环境上因缺包失败的可能不止
   * 一个面板，而装上那个包对它们是同一件好事。
   */
  retryEnvironmentFailures: () => void
  /** 丢掉某个文件的全部变体 */
  reset: (fileId: string) => void
  /**
   * 丢掉没人再引用的变体：`live` 是文档里现存面板的键集合。
   * 编辑期每改一个值就多一个变体条目（每条带一整份 SVG，imshow 面板能到
   * 几百 KB）——不清理的话一次长时间编辑就能把几百 MB 留在内存里。
   * 每个仍有面板的文件保留最近成功的那份、最近 RECENT_VARIANTS 档与在途的那份
   * （前者是 panelRender 的退路，后者是撤销的落点）。
   */
  prune: (live: Set<string>, files?: ReadonlySet<string>) => void
  /**
   * 让驻留的 SVG payload 回到预算之内（`SVG_RECENT_BUDGET_*`）。
   * **只丢 payload，不丢条目**——语义状态一个字都不动，见 `dropSvgPayload`。
   * 没超预算时**一个 set 都不发**。
   */
  evictSvgBudget: () => void
  /** 换项目：渲染态、跟踪表、在途账本一起归零 */
  /**
   * 在途的渲染整批作废（不清缓存）：渲染条件在请求飞行途中变了（改指表增 / 换 / 删，ADR 0106）——
   * 按旧条件画出来的回包晚到时会把刚标上的 stale 清掉、把旧图当权威。与换项目共用同一个代际：
   * 换代 + abort 在途请求 + 丢掉在途槽位，回包（成功 / 失败两支）对不上代际就整个丢弃。
   * 调用方随后 `markStale`，同步器按新条件重排。
   */
  invalidateInflight: () => void
  clear: () => void
}

/** 后端拒绝在「与文档不一致」的 native 图上编辑 / 导出时的稳定码（`runcodes.NATIVE_FIGURE_INCONSISTENT`） */
export const NATIVE_FIGURE_INCONSISTENT = 'native_figure_inconsistent'

/** 每个变体一份在途状态：busy 时只记最后一次待办，避免连发把 worker 淹没 */
const inflight = new Map<
  string,
  {
    busy: boolean
    fileId: string
    /** 只有调度器的画布预览才随消费者离开而失效；显式请求（写回等）有自己的所有者。 */
    preview?: PreviewOwner
    project: ReturnType<typeof captureProjectEpoch>
    unused?: boolean
    /** 同键排在后面的调用方也要等整条链落定，不能把「已经排队」当成渲染完成。 */
    settled?: Promise<void>
    finish?: () => void
    snapshotReady?: boolean
    snapshotResult?: Promise<boolean>
    queued: { patches: unknown[]; previewDpi?: number; seq: number; purpose: RenderPurpose } | null
    /** 此刻那次尝试的 abort（`invalidateInflight` 用；看门狗用的是同一个） */
    abort?: () => void
    /** 用户点了「停止」：这一次尝试的结局（无论回包还是中止）都不是失败，也不接着跑排队的 */
    stopped?: boolean
  }
>()

registerPendingFigureRender((panel) => {
  if (!inflight.size) return
  const key = renderKeyOf(panel)
  const slot = inflight.get(key)
  if (!slot?.busy || slot.unused || slot.stopped || !slot.project.still()) return
  const epoch = projectEpoch
  slot.settled ??= new Promise<void>((resolve) => { slot.finish = resolve })
  slot.snapshotResult ??= slot.settled.then(() =>
    slot.snapshotReady === true && !slot.unused && !slot.stopped && epoch === projectEpoch &&
    slot.project.still() && !inflight.has(key) && !!exactPanelRender(useRenderStore.getState(), panel))
  return slot.snapshotResult
})

/** 先撤销回包资格，再中止传输。同键立即重建时，旧请求的 finally 不得释放新的槽位。 */
function discardRender(key: string) {
  const slot = inflight.get(key)
  if (!slot) return
  inflight.delete(key)
  slot.queued = null
  slot.abort?.()
}

/**
 * 每个文件保留的近期精确变体档数。撤销一步、版本恢复一格几乎总落在这几档里，
 * 留着就不用为了「回到刚才那一版」再白跑一次引擎（heavy 脚本上是分钟级）。
 * 4 档 × 一份 SVG 是明确的内存上限，imshow 面板最坏约几 MB/文件。
 */
const RECENT_VARIANTS = 4

/* -------------------------------------------------------------------------- */
/*  SVG payload 的字节预算（issue #181 Session 04）                             */
/* -------------------------------------------------------------------------- */

/**
 * 上面那条 `RECENT_VARIANTS = 4` 是**条目数策略**，它管不住内存——
 * **条目数不是字节预算**。普通科研图一份 SVG 是几十到几百 KB，4 档合起来
 * 也就 1 MB 上下；而 #181 那一类图在 hybrid 之后仍可能是 8～12 MiB 一份，
 * 4 档 × 几个文件就是几百 MB 常驻在 JS 堆里——每一份都是「用户可能撤销回去」
 * 的合法缓存，`prune` 一个都不该清。
 *
 * 所以两条策略并存，各管一维：
 *
 * ```text
 * entry-count policy   RECENT_VARIANTS       管「留几档语义状态」
 * byte-budget policy   SVG_RECENT_BUDGET_*   管「留几档矢量 payload」
 * ```
 *
 * **超预算时丢掉的只有 `svg` 字符串本身**，条目留着：manifest / rev /
 * lastPatches / wantPatches / timings / preview 元数据 / status / stale
 * 一个字都不动。语义状态 ≠ SVG 源 payload——这是本节的全部要点。
 *
 * ⚠️ 这两个数量的是 **JS 侧驻留的 SVG 源文本 payload**，**不是 Chromium
 * 渲染进程的 DOM 内存预算**。同一份 SVG 展开成 DOM 之后的开销高一个数量级
 * 以上（#181 的 126 MB 文本 = 66 万个节点），那一侧由 ADR 0022 的硬闸
 * （`EDITOR_SVG_HARD_LIMIT_BYTES`）与 hybrid 档负责，与这里的预算无关。
 *
 * 数值的来路：单份 payload 的上限已经被硬闸钉在 16 MiB，所以**每文件预算取
 * 与硬闸同值**——「一个文件最多留得下一份最大的合法 SVG」是个说得清的口径，
 * 而普通图（几百 KB）在它之下能留满 4 档还富余一个数量级。全局取 4 倍：
 * 拼版文档常见 4～8 个图，热点通常只有一两个。
 */
export const SVG_RECENT_BUDGET_PER_FILE = 16 * 1024 * 1024
export const SVG_RECENT_BUDGET_GLOBAL = 64 * 1024 * 1024

/**
 * 这一份 payload 记多少字节。**不复制字符串**（见 `PanelRender.svgBytes`）。
 *
 * 优先信后端：`preview.svg_bytes` 就是 `stat().st_size`，与硬闸量的是同一个
 * 东西，两侧口径天然一致。老后端（没有 `preview` 字段）退回 `svg.length`
 * ——UTF-16 码元数，在 matplotlib 的路径数据上就是字节数，图内中文多时会
 * 低估，但那条路本来就是兼容分支，且真正的保护是硬闸而不是这套预算。
 */
export function svgPayloadBytes(svg: string, preview: PreviewMetadata): number {
  return preview.svg_bytes > 0 ? preview.svg_bytes : svg.length
}

/**
 * 此刻**驻留**的 SVG payload 字节数（全局 + 按文件）。
 *
 * 刻意做成**每次现算**而不是维护一本账：账本是第二份权威，而它与 `byKey`
 * 一旦分叉，没有任何信号会告诉你哪一份算数（少减一次 → 预算越收越紧、
 * 最后每次渲染都在驱逐；少加一次 → 预算形同虚设）。条目数被 `prune` 与
 * `RECENT_VARIANTS` 压在几十条量级，现算是几十次加法。
 *
 * 判据吃的是 `svg != null`，不是 `svgBytes > 0`：驱逐后忘了把 `svgBytes`
 * 归零的实现在这里也算不出多余的字节。
 */
export function residentSvgBytes(state: Pick<RenderState, 'byKey'>): {
  total: number
  byFile: Record<string, number>
} {
  let total = 0
  const byFile: Record<string, number> = {}
  for (const v of Object.values(state.byKey)) {
    if (v.svg == null) continue
    total += v.svgBytes
    byFile[v.fileId] = (byFile[v.fileId] ?? 0) + v.svgBytes
  }
  return { total, byFile }
}

/**
 * 画布上现存面板的变体键。`prune(live)` 每轮同步都会把它刷新一遍。
 *
 * 放在模块级而不是 store 里（与 `inflight` 同一地位）：它不是 UI 状态，
 * 写进 store 只会让每一轮同步都换掉一次 state 引用。
 *
 * 它的唯一用途是**驱逐时的 pin**：一个面板此刻挂着的那份 payload 绝不能被
 * 内存预算清掉（ADR 0022 §8 / Session 04 §7）——尤其在 Codex 内嵌画布里，
 * 那份 SVG 就是**唯一**能显示的东西，清掉 = 画布空白。
 */
const liveKeys = new Set<string>()
// 只回收曾经挂上画布、如今最后一个使用者也离开的文件。显式渲染可能先于插入面板。
let mountedFiles: ReadonlySet<string> = new Set()

/**
 * 这份 payload 能不能被驱逐。**三条 pin**，每条都对应一种「清了就没画面」：
 *
 *   1. `liveKeys` —— 画布上有面板正指着它；
 *   2. `latest[fileId]` —— 该文件的显示退路（新变体还没画出来时挂的就是它）；
 *   3. 在途 / 正在渲染 —— 结果还没回来，此刻画面上挂的仍是它这一份。
 */
function pinned(
  key: string,
  v: PanelRender,
  latest: Record<string, string>,
): boolean {
  return (
    liveKeys.has(key) ||
    latest[renderSourceOf(v)] === key ||
    v.status === 'rendering' ||
    inflight.get(key)?.busy === true
  )
}

/**
 * 驱逐次序。数字小的先丢：
 *
 * ```text
 * 0  不在 recent 里的历史 payload —— 没人会撤销到它（prune 迟早也会整条清掉）
 * 1  recent 里的老档            —— 撤销的落点，但排在「没人要的」之后
 * ```
 *
 * 同一档内按 `svgSeq` 升序，也就是**最久没更新的那份先丢**。用 `svgSeq` 而
 * 不是 `recent` 的下标，是因为全局预算要跨文件排序，而下标在文件之间不可比。
 */
function evictionRank(key: string, v: PanelRender, recent: Record<string, string[]>): number {
  return recent[renderSourceOf(v)]?.includes(key) ? 1 : 0
}

/** 可驱逐的条目，按「先丢谁」排好序 */
function evictionOrder(
  byKey: Record<string, PanelRender>,
  latest: Record<string, string>,
  recent: Record<string, string[]>,
  onlyFile?: string,
): string[] {
  return Object.entries(byKey)
    .filter(([k, v]) => v.svg != null && !pinned(k, v, latest))
    .filter(([, v]) => onlyFile == null || v.fileId === onlyFile)
    .sort(([ka, a], [kb, b]) => {
      const ra = evictionRank(ka, a, recent)
      const rb = evictionRank(kb, b, recent)
      return ra !== rb ? ra - rb : a.svgSeq - b.svgSeq
    })
    .map(([k]) => k)
}

/** 丢掉一份 payload：**只动 svg 三件套**，其余字段一个都不碰 */
function dropSvgPayload(v: PanelRender): PanelRender {
  return { ...v, svg: null, svgBytes: 0, svgEvicted: true, svgSeq: 0 }
}

/**
 * 渲染请求的全局单调序号。用途只有一个：判断一次成功回来的响应**是不是最新
 * 那次请求的**——乱序返回时旧变体不许把 `latest` 拽回去。
 */
let requestSeq = 0
/** 失败发生序号（见 `PanelRender.failSeq`）：模块级单调递增，换项目也不回退（比较的只是先后） */
let failureSeq = 0

/**
 * 项目代际（web/AGENTS.md「会在项目之间存活的 store 都有项目代际」）：`clear()` 换代（渲染条件在途中变了的
 * `invalidateInflight()` 也换这一代），
 * `render()` 在请求进来那一刻记下它，回包（成功与失败两支）先对代际——换过就整个丢弃：
 * 不写 byKey、不挪 latest、不弹 toast / 确认框。只对 pj 不够：同名文件在两个项目里键完全
 * 相同，而 A → B → A 来回切时 pj 又对上了，旧回包照样会落进「新的」A。
 */
let projectEpoch = 0

/**
 * 此刻的项目代际。**延迟发起渲染的调用方**（`renderScheduler` 的防抖计时器）在排渲染
 * 那一刻取它、到点时原样交给 `render()`：到点那一刻 `clear()` 可能早换过代了，
 * 那时再取就是新项目的代，旧项目排下的请求会一路畅通地写进新项目（Codex #597 P2）。
 */
export function renderEpoch(): number {
  return projectEpoch
}

/** 绕过 `render()` 直调 `engineRender()` 的在途计数（PNG 准入、重新对照、Type 3 试画），按 fileId 归属。 */
const directRenders = new Map<string, number>()

/**
 * 直调 `engineRender()` 的路径同样会触发后端 SSE `render.preparing` / `render.started` 把文件挂进
 * `building` 表。在途期间计入活跃，落定（无论成功或 409）时在同代次下兜底调一次 `settleBuilding`，
 * 避免 SSE 断线重连或丢终局事件后「正在准备图」永久卡住。
 */
export async function trackDirectRender<T>(fileId: string, run: () => Promise<T>): Promise<T> {
  const epochAtStart = projectEpoch
  directRenders.set(fileId, (directRenders.get(fileId) ?? 0) + 1)
  try {
    return await run()
  } finally {
    if (epochAtStart === projectEpoch) {
      const next = (directRenders.get(fileId) ?? 1) - 1
      if (next > 0) directRenders.set(fileId, next)
      else directRenders.delete(fileId)
      useRenderStore.getState().settleBuilding(fileId)
    }
  }
}

/**
 * 渲染请求看门狗：fetch 永不 settle（服务重启留下的半开连接、代理悬挂）时
 * busy 永远不释放，该面板从此渲染不动。
 *
 * **租约，不是总时长**（#1207，取代 #312 的「保持现状」）：冷启动 build 就在这条
 * 请求里，而引擎判「卡没卡死」看的是 worker 日志还在不在长（`pool.BUILD_IDLE_TIMEOUT`，
 * ADR 0050）。引擎在日志增长时发 `render.progress`（节流 5 s），`noteRenderProgress`
 * 把对应文件的租约续上：**距最近一次进度（或请求开始）`watchdogMs` 无动静才 abort**，
 * 总上限 `RENDER_HARD_CAP_MS` 对齐 `pool.BUILD_HARD_TIMEOUT`。会持续打印进度的脚本
 * 不论冷启动多久都等得到图；真正卡死的仍在一个窗口后被放弃。
 *
 * 窗口 N 仍按脚本 cost 取档（2 / 5 / 15 分钟，认不出按 medium）：它至少是进度节流
 * 间隔的 24 倍，丢几个事件不会误判；同时它也是**没有进度通道时的退路**——
 * SSE 断线（收不到进度）与 MCP 内嵌画布（iframe 里没有事件流）都退回「请求开始起 N
 * 分钟」，与改动前逐字相同，所以断线不会比以前更早判死（也没有"断线期间暂停计时"那种
 * 会让真悬挂永不释放的口子）。静默但在算的脚本（引擎允许 20 分钟静默）在窗口内
 * 打一行进度即可续期。
 *
 * 到点只 abort 这条 HTTP 请求：服务端 build 不停、可能仍在后台跑，所以超时文案
 * `errors:render.timeout` 说的是「服务可能仍在后台运行，可稍后重试」。重试若排在同一次
 * build 后面，引擎对等锁的请求同样扇出进度（`app._relay_build_progress`），
 * 它在窗口内收得到续期。桌面画布与 MCP 内嵌画布共用同一个 signal。
 */
const WATCHDOG_MS: Record<string, number> = {
  light: 2 * 60_000,
  medium: 5 * 60_000,
  heavy: 15 * 60_000,
}

/** 总上限，与 `pool.BUILD_HARD_TIMEOUT`（4 小时）同源；`tests/test_build_watchdog.py` 钉着两侧相等 */
export const RENDER_HARD_CAP_MS = 4 * 3600_000

function watchdogMs(fileId: string): number {
  // 调试后门：agent-browser 实测超时链路时把阈值压到秒级
  const dev = (window as { __MM_RENDER_TIMEOUT_MS__?: unknown }).__MM_RENDER_TIMEOUT_MS__
  if (typeof dev === 'number' && dev > 0) return dev
  const cost = useAssetStore.getState().byId[fileId]?.cost ?? ''
  return WATCHDOG_MS[cost] ?? WATCHDOG_MS.medium
}

/** 文件 → 引擎最近一次说「build 还在跑」的时刻。事件只带文件（build 是文件级的），按文件续租。 */
const lastRenderProgress = new Map<string, number>()

/** `render.progress` 到达：续上该文件所有在等的渲染请求（含排在同一次 build 后面的重试） */
export function noteRenderProgress(fileId: string): void {
  for (const slot of inflight.values()) if (slot.fileId === fileId) {
    lastRenderProgress.set(fileId, Date.now())
    break
  }
}

/**
 * 给一条渲染请求挂租约看门狗；返回清除函数与「为什么断」的查询。
 * 计时器到点先按租约重算：续过期就按新的到期点重新挂，而不是直接 abort。
 */
function armRenderWatchdog(fileId: string, windowMs: number, abort: () => void) {
  const startedAt = Date.now()
  let timer = 0
  let cause: 'idle' | 'cap' | null = null
  const arm = () => {
    const last = Math.max(startedAt, lastRenderProgress.get(fileId) ?? 0)
    const due = Math.min(last + windowMs, startedAt + RENDER_HARD_CAP_MS)
    timer = window.setTimeout(() => {
      const now = Date.now()
      if (now >= startedAt + RENDER_HARD_CAP_MS) cause = 'cap'
      else if (now - Math.max(startedAt, lastRenderProgress.get(fileId) ?? 0) >= windowMs) cause = 'idle'
      if (cause) abort()
      else arm()
    }, Math.max(0, due - Date.now()))
  }
  arm()
  return {
    clear: () => window.clearTimeout(timer),
    /** 断掉时报给用户的分钟数：租约窗口，或撞总上限时的总上限 */
    minutes: () => Math.round((cause === 'cap' ? RENDER_HARD_CAP_MS : windowMs) / 60_000),
    timedOut: () => cause !== null,
  }
}

// 只有本模块能把单次完整请求交还给 render。不能按文件名或渲染键缓存，
// 同名文件、同一组覆盖项也可能来自较早的一次执行。
const completedRedraw = Symbol('completedRedraw')
type FullRedraw = {
  key: string
  seq: number
  startedAt: number
  perfHandle: number
  response: EngineRenderResponse
  preview: ReturnType<typeof preparePreview>
}

function preparePreview(response: EngineRenderResponse, previous?: PanelRender) {
  // 只允许同一次响应的图与几何成对生效。否则下面合并同键条目时，
  // 缺图的定稿响应会留下旧 SVG，却把新元素框交给命中与写操作。
  const size = response.manifest?.size_mm
  if (!Number.isFinite(response.rev) || !Array.isArray(response.manifest?.elements) ||
      !Array.isArray(size) || size.length !== 2 || !size.every(value => Number.isFinite(value) && value > 0) ||
      (response.preview?.mode !== 'raster' && typeof response.svg !== 'string')) {
    throw new EngineError('The rendered SVG preview is invalid.', '', 'render_preview_invalid')
  }
  const guarded = resolvePreview(response)
  const prepared = guarded.svg == null ? null : prepareSvg(guarded.svg, previous)
  return { guarded, prepared }
}

function noteRenderRequest(fileId: string, key: string, policy?: RenderRequestPolicy, dpi?: number) {
  recordDiagnosticEvent({
    type: 'render.request',
    file: fileHash(fileId),
    variant: variantHash(key),
    policy: policy ?? 'immediate',
    preview_dpi: dpi ?? null,
  })
}

/** 先验缺字。若首图已经可用，单图自动重画直接发含执行证据的完整请求，
 * 仅在文档实际写入相同记号后同步交给常规发布路径，避免先撤掉命中权威再等第三次请求。 */
export function tryPdfRedraw(
  panel: PanelObject, patches: unknown[], loadSeq: number, current: (phase?: 'receive') => boolean,
  resized: (before: FigureDocument, after: FigureDocument) => void, single: boolean,
) {
  const owner = captureProjectEpoch(renderEpoch)
  const fileId = panel.fileId
  const sourceKey = renderKeyOf(panel)
  return trialAfterPreviews({ owner, fileId, sourceKey, loadSeq, panelId: panel.id, resized }, async (ctrl) => {
    const state = useRenderStore.getState()
    const source = state.get(sourceKey)
    if (!owner.still() || !current() || state.stopped[fileId] || source.status === 'error') return
    const watchdog = armRenderWatchdog(fileId, watchdogMs(fileId), () => ctrl.abort())
    let perfHandle = -1
    try {
      if (!single || source.status !== 'ready' || source.stale || engineTransport() ||
          artifactValidationIssue(panel) || adoptionGuardOf(panel) !== undefined ||
          sourceKey !== renderKey(fileId, [])) {
        const response = await trackDirectRender(
          fileId,
          () => untilAbort(engineRender(fileId, patches, { signal: ctrl.signal }), ctrl.signal),
        )
        return { manifest: response.manifest }
      }
      const key = renderKey(fileId, patches)
      const seq = ++requestSeq
      const fresh = () => {
        const now = useRenderStore.getState()
        return !ctrl.signal.aborted && owner.still() && !now.stopped[fileId] &&
          now.byKey[sourceKey] === source && now.byKey[key] === state.byKey[key] &&
          !inflight.has(key) && (now.latestSeq[fileId] ?? 0) < seq
      }
      const startedAt = Date.now()
      noteRenderRequest(fileId, key)
      perfHandle = perfRenderBegin(key, patches.length)
      const response = await trackDirectRender(
        fileId,
        () => untilAbort(engineRender(fileId, patches, {
          signal: ctrl.signal, includeFigureExecution: true,
        }), ctrl.signal),
      )
      if (!fresh() || !current('receive')) {
        perfRenderResponse(perfHandle, false, response.timings, response.svg?.length)
        return
      }
      const preview = preparePreview(response, source)
      perfRenderResponse(perfHandle, true, response.timings, response.svg?.length)
      const adopt = (live: PanelObject) => {
        if (!fresh() || live.id !== panel.id || live.script !== panel.script || renderKeyOf(live) !== key ||
            artifactValidationIssue(live) || adoptionGuardOf(live) !== undefined || engineTransport()) return
        void useRenderStore.getState().render(fileId, patches, undefined, 'immediate', {
          epoch: renderEpoch(), sameDocument: owner.still, hasFile: () => false,
          [completedRedraw]: { key, seq, startedAt, perfHandle, response, preview },
        })
      }
      return { manifest: response.manifest, fresh, adopt }
    } catch (error) {
      perfRenderResponse(perfHandle, false)
      throw error
    } finally {
      watchdog.clear()
    }
  })
}

export const useRenderStore = create<RenderState>((set, get) => ({
  byKey: {},
  tracked: {},
  latest: {},
  latestSeq: {},
  adoptedManifest: {},
  recent: {},
  building: {},
  stopped: {},
  inconsistent: {},

  get: (key) => get().byKey[key] ?? EMPTY,

  patch: (key, next) =>
    set((s) => {
      const previous = s.byKey[key]
      const entry = { ...(previous ?? EMPTY), ...next }
      // 状态更新也会换对象。只给持有同一份已验证 SVG 的新条目续上原始开头。
      const prefix = previous && svgPrefixes.get(previous)
      if (prefix && entry.svg && entry.svg === previous.svg) svgPrefixes.set(entry, prefix)
      return { byKey: { ...s.byKey, [key]: entry } }
    }),

  noteBuilding: (fileId, info) =>
    set((s) => {
      // 已停止：被杀掉的那次渲染在途的 SSE（preparing / started / progress）晚到时不许把「构建中」重新挂上；
      // 要等 `render()` 真的起跑新的一次（它先清掉 `stopped`）
      if (info && s.stopped[fileId]) return {}
      if (!info) {
        if (!(fileId in s.building)) return {}
        const building = { ...s.building }
        delete building[fileId]
        return { building }
      }
      return { building: { ...s.building, [fileId]: {
        ...info,
        phase: info.phase ?? 'rendering',
        stage: info.phase === 'preparing' ? laterStage(s.building[fileId]?.phase === 'preparing' ? s.building[fileId]?.stage : undefined, info.stage) : undefined,
        // worker 准备完只是换阶段，不是另一次等待；冷启动前半段也要算进去。
        startedAt: s.building[fileId]?.startedAt ?? Date.now(),
      } } }
    }),

  settleBuilding: (fileId) => {
    const live = (directRenders.get(fileId) ?? 0) > 0 || Object.entries(get().byKey).some(
      ([key, r]) => r.fileId === fileId && (r.status === 'rendering' || inflight.get(key)?.busy === true),
    )
    if (!live) {
      lastRenderProgress.delete(fileId)
      if (get().building[fileId]) get().noteBuilding(fileId, null)
    }
  },

  stopBuild: (fileId) => {
    cancelPreviewTasks(fileId)
    for (const [key, v] of Object.entries(get().byKey)) {
      if (v.fileId !== fileId) continue
      const slot = inflight.get(key)
      if (!slot?.busy) continue
      // 排队的待办一并丢掉：用户要的是「停」，不是「这一次作罢、下一次接着跑」
      slot.queued = null
      slot.stopped = true
      slot.abort?.()
    }
    set((s) => ({ stopped: { ...s.stopped, [fileId]: true } }))
    get().noteBuilding(fileId, null)
    // 后端硬杀工作进程；失败也不改变「已停止」——本地在途请求已经丢弃，重新运行时后端会再收拾旧会话
    void engineStop(fileId).catch(() => {})
  },

  resumeBuild: (fileId) => get().markStale([fileId]),

  render: async (fileId, patches, previewDpi, policy, epoch, artifactValidation, purpose = 'foreground', chart, chartSource, figureOrigin, renderProfile) => {
    // 排渲染时的项目已经不是当前项目：连请求都不发（发出去 pj 是新项目的，
    // 渲染的却是旧项目的 fileId 与 patches）
    const preview = typeof epoch === 'object' ? epoch : undefined
    const expectedEpoch = typeof epoch === 'number' ? epoch : preview?.epoch
    if (expectedEpoch !== undefined && expectedEpoch !== projectEpoch) return
    if (preview && !preview.sameDocument()) return
    // 完整 JSON 请求身份在入队时冻结；调用方后续换模型不能改写在途请求。
    if (chart || chartSource !== undefined || figureOrigin !== undefined) {
      const snapshot = JSON.parse(renderRequestIdentity(patches, chart, chartSource, figureOrigin, renderProfile)) as { patches: unknown[]; chart?: PanelChartState; chart_source?: ChartSourceRef; figure_origin?: FigureOrigin }
      patches = snapshot.patches
      chart = snapshot.chart
      chartSource = snapshot.chart_source
      figureOrigin = snapshot.figure_origin
    }
    const key = renderKey(fileId, patches, artifactValidation, chart, chartSource, figureOrigin, renderProfile)
    const family = sourceKey(fileId, figureOrigin)
    // 序号在**请求进来的那一刻**取，不是发出的那一刻：忙时排队的那次要带着
    // 自己的序号走完全程，否则一个早就该被覆盖的旧变体会因为「重试发得晚」
    // 而显得最新，把 latest 拽回去（撤销之后画面弹回对齐后的样子）。
    let completed = preview?.[completedRedraw]
    if (completed && (completed.key !== key || inflight.has(key))) return
    let seq = completed?.seq ?? ++requestSeq
    const epochAtStart = projectEpoch
    const previous = inflight.get(key)
    if (previous && (!previous.project.still() || (previous.preview && !previous.preview.sameDocument()))) {
      discardRender(key)
    }
    const slot = inflight.get(key) ?? {
      fileId, busy: false, preview, project: captureProjectEpoch(), queued: null,
    }
    const ownsSlot = () => epochAtStart === projectEpoch && inflight.get(key) === slot
    inflight.set(key, slot)
    if (!preview) slot.preview = undefined
    slot.unused = false
    if (slot.busy) {
      // 同一变体的重复请求：只有 dpi 可能不同（patches 相同才是同一个键），
      // 排在后面的那次说了算——松手后的定稿渲染必须盖住拖动中的低清那次
      // 同键只要有一次是前台，排队的那次就按前台发（后台补渲染不能把用户在等的请求降级）
      slot.queued = {
        patches,
        previewDpi,
        seq,
        purpose: purpose === 'foreground' || slot.queued?.purpose === 'foreground' ? 'foreground' : 'neighbour',
      }
      slot.settled ??= new Promise<void>((resolve) => { slot.finish = resolve })
      return slot.settled
    }
    slot.busy = true
    const patch = get().patch
    // 发请求那一刻的项目：失败回来时它决定「首开确认框」能不能弹（切了项目就不弹，
    // A 的问题不摆到 B 上）。同一条纪律：请求序号挡旧响应、发请求那一刻的 pj 挡串项目。
    const projectAtStart = currentProjectId()
    const executionOwner = slot.project
    // React 的清理 effect 可能晚于回包。提交前重读文档，不能只依赖上一轮 prune。
    const canAdopt = (allowHistory = false) => {
      if (!ownsSlot()) return false
      if (!executionOwner.still() || (slot.preview && !slot.preview.sameDocument())) {
        slot.unused = true
        return false
      }
      if (slot.preview?.live) slot.unused = !slot.preview.live()
      if (!slot.unused) return true
      // 撤销到已缓存的版本：飞回来的普通预览仍可供重做。只进自己的历史键，
      // 不更新显示退路、执行凭证或文件级状态。最后一张面板关闭后也不再留存。
      return allowHistory && !artifactValidation && !chart && !figureOrigin &&
        slot.preview?.hasFile() === true
    }

    try {
      let current = patches
      let dpi = previewDpi
      let currentPurpose = purpose
      for (;;) {
        slot.snapshotReady = false
        // 起跑新的一次：「已停止」到此为止（它只回答「停掉之后有没有人再叫它动过」）
        if (get().stopped[fileId]) set((s) => ({ stopped: { ...s.stopped, [fileId]: false } }))
        // 已经核验完整的重画只发布一次 ready，中间没有丢失点击目标的 rendering。
        const redraw = completed
        completed = undefined
        if (!redraw) patch(key, {
          fileId,
          ...(figureOrigin !== undefined ? { figureOrigin } : {}),
          artifactValidation: artifactValidation ?? undefined,
          ...(chart ? { chartRequest: chartRequestIdentity(chart, chartSource, renderProfile) } : {}),
          status: 'rendering',
          error: null,
          traceback: '',
          code: '',
          module: '',
        })
        // 诊断：**每一次真正发出去的尝试**各记一条。重试循环里也记——
        // 「同一个变体连发了三次」正是竞态类问题最直接的证据
        const startedAt = redraw?.startedAt ?? Date.now()
        if (!redraw) noteRenderRequest(fileId, key, policy, dpi)
        let perfHandle = -1
        const ctrl = new AbortController()
        slot.abort = () => ctrl.abort()
        const watchdog = armRenderWatchdog(fileId, watchdogMs(fileId), () => ctrl.abort())
        try {
          // SVG 与 manifest 同一响应（inline_svg）：第二跳 GET 读的是磁盘上
          // 那一份，另一个变体的渲染插进来就会与本次 manifest 错配
          // 装了替代传输就走它（Codex 内嵌画布 → MCP 的 tools/call），
          // 否则还是原来那条 HTTP。两侧最终落到同一个 worker.override，
          // 这里以下的逻辑一行都不分叉
          const source = artifactValidation === undefined ? {} : artifactRequestFields(subjectOf(fileId, current as PanelObject['overrides'], artifactValidation))
          // 只有「当前来源的普通渲染」才要正证：历史来源自己就是身份，声明式图表没有用户代码执行。
          const wantProof = figureOrigin === undefined && chart === undefined && chartSource === undefined && artifactValidation === undefined
          const opts = { signal: ctrl.signal, previewDpi: dpi, ...(currentPurpose === 'neighbour' ? { purpose: currentPurpose } : {}), ...source, ...(chart ? { chart } : {}), ...chartSourceFields(chartSource), ...(figureOrigin !== undefined ? { figure_origin: figureOrigin } : {}), ...(chart && renderProfile !== undefined ? { render_profile: renderProfile } : {}), ...(wantProof ? { includeFigureExecution: true } : {}) }
          const transport = engineTransport()
          if (figureOrigin !== undefined && !validFigureOrigin(figureOrigin, fileId)) throw new EngineError('Invalid historical Figure input.', '', 'svg_source_unavailable')
          if (figureOrigin !== undefined && (chart !== undefined || chartSource !== undefined || artifactValidation != null)) throw new EngineError('Historical Figure inputs cannot be combined with a current source selection.', '', 'svg_source_unavailable')
          if (figureOrigin !== undefined && transport && !transport.supportsFigureOriginRender) throw new EngineError('This host does not support historical Figure inputs.', '', 'svg_source_unavailable')
          if (artifactValidation && transport) throw new ArtifactValidationError('unsupported_render_state')
          if (transport && ((chart && !transport.supportsChartRender) || (chartSource !== undefined && !transport.supportsChartSourceRender))) {
            throw new EngineError('This host does not support computational chart rendering.', '', 'chart_render_unsupported')
          }
          // 性能探针（ADR 0075）：松手 → 图落定那段时间的第一个时刻
          perfHandle = redraw?.perfHandle ?? perfRenderBegin(key, current.length)
          const res = redraw?.response ?? await untilAbort(transport
            ? transport.render(fileId, current, opts)
            : engineRender(fileId, current, opts), ctrl.signal)
          if (!canAdopt(true)) {
            perfRenderResponse(perfHandle, false, res.timings, res.svg?.length)
            return
          }
          // 回包与「停止」赛跑、回包先到（传输层不认 abort 时也走这里）：用户已经说停，这一版不上屏，按停止收尾
          if (slot.stopped || watchdog.timedOut()) throw new RenderStoppedError()
          const sentOrigin = figureOrigin
          const adoptedOrigin = sentOrigin !== undefined ? verifyFigureOriginRender(sentOrigin, res) : undefined
          if (chart && (typeof res.chart_revision !== 'string' || !res.chart_revision || !res.manifest ||
            (res.preview?.mode !== 'raster' && !res.svg))) {
            throw new EngineError('The chart response has no paired SVG and geometry.', '', 'chart_render_pair_missing')
          }
          if (artifactValidation) {
            verifiedSource(res.artifact_source, fileId, policyOfGuard(artifactValidation), artifactValidation)
            // FRAME 渲染也给对照窗口提供几何，允许取回新结论。只有仍是用户核对过
            // 的那一版才能进入这把缓存键，不能用新的像素配旧的确认。
            if ('policy' in artifactValidation &&
                verdictFromResponse(res.source_backed).reconstructionSha256 !== artifactValidation.reconstructionSha256) {
              throw new ArtifactValidationError('reconstruction_changed')
            }
          }
          // 先过字节闸（ADR 0022），再验 XML。损坏的图不能推进几何、历史来源或执行凭证。
          const { guarded, prepared } = redraw?.preview ?? preparePreview(res, get().byKey[get().latest[family]])
          if (!redraw) perfRenderResponse(perfHandle, true, res.timings, res.svg?.length)
          // 在途期间换过项目：这份图属于旧项目，一个字都不落进当前项目（STATE-06）。
          // 性能探针照记「回包到了」，`applied` 留空——它确实没上屏
          if (!canAdopt(true) || ctrl.signal.aborted) return
          const observed = executionOwner.still() && observeFigureExecution(res.figure_snapshot_invalidation, projectAtStart)
          if (adoptedOrigin !== undefined && sentOrigin !== undefined && executionOwner.still()) {
            // The cold replay adopted the replayed receipt: re-point the
            // persisted input through the document coordinator's transaction.
            observeFigureOriginAdoption(sentOrigin, adoptedOrigin, projectAtStart)
          }
          // 正证只对「这次请求的这份 P」有效；它是首次编辑冻结基准 P 的唯一凭据。
          if (wantProof && !slot.unused && executionOwner.still()) {
            recordFigureExecutionProof(res.figure_execution, { pj: projectAtStart, fileId, overrides: current })
          }
          if (res.environment_switched) {
            // 内置环境缺包，Tavotto 自己找到并换用了项目的 .venv（ADR 0018）。
            // 一条轻量 toast 就够——**不弹阻断式对话框**：用户点的是「渲染」，
            // 不是「读一段技术说明」。完全不提示也不行，跑脚本的解释器换了，
            // 版本对不上时用户得知道去哪儿看。
            useUiStore.getState().setStatus(
              msg('render.projectEnvSwitched',
                  { path: res.environment_switched.python }, 'errors'), 'info')
            void useEnvStore.getState().refresh()
          }
          // /2 计算框（N5 第 3 步）：manifest 内嵌出口优先、响应顶层稳定出口兜底，
          // 经闭式形状判据收下；/1、老后端、畸形声明都没有它——显式写 undefined，
          // 不让同键条目上上一版的声明跨变体残留（patch 是浅合并）。
          const embeddedFrame = (res.manifest as { render_frame?: unknown } | null)?.render_frame
          const frameRaw = embeddedFrame ?? (res as { render_frame?: unknown }).render_frame
          const renderFrame = validComputedFrame(frameRaw) ? (frameRaw as ComputedRenderFrame) : undefined
          const next: Partial<PanelRender> = {
            fileId,
            ...(figureOrigin !== undefined ? { figureOrigin } : {}),
            projectId: projectAtStart,
            artifactValidation: artifactValidation ?? undefined,
            ...(chart ? { chartRequest: chartRequestIdentity(chart, chartSource, renderProfile), chartRevision: res.chart_revision } : {}),
            ...(redraw ? { wantPatches: renderRequestIdentity(current), code: '', module: '' } : {}),
            rev: res.rev,
            manifest: res.manifest,
            renderFrame,
            status: 'ready',
            error: null,
            projectEnv: null,
            dependencyRepair: null,
            confirmation: null,
            dependencyPreparation: null,
            missingInput: null,
            workdirHint: res.workdir_hint ?? null,
            traceback: '',
            warnings: res.warnings ?? [],
            timings: res.timings ?? {},
            stale: false,
            lastPatches: renderRequestIdentity(current, chart, chartSource, figureOrigin, renderProfile),
            deferredPatches: null,
            previewDpi: dpi ?? null,
          }
          // 沙盒里 glob 回空、脚本目录里有文件（图可能缺数据，#1254）：通知轨一条胶囊，同一份证据只提醒一次
          noticeWorkdirHint(workdirHintOwner(projectAtStart, key), res.workdir_hint, projectAtStart, workdirHintDeps())
          // 脚本写已有文件被拒（别的程序占着 / 只读），图照常出：通知轨一枚胶囊说这次没写进去，同一组文件只提醒一次
          noticeLockedWrites(lockedWriteOwner(projectAtStart, key), res.locked_writes, { ui: useUiStore.getState() })
          noticeKeptAside(keptAsideOwner(projectAtStart, key), res.kept_aside, { ui: useUiStore.getState() })
          noticeFailedWrites(failedWriteOwner(projectAtStart, key), res.failed_writes, { ui: useUiStore.getState() })
          next.preview = guarded.preview
          // 这一版刚画完，无论拿没拿到 SVG，它都不再是「被预算清掉的那一版」
          // ——留着 true 会让同步器一轮一轮地重排渲染（老后端从不返回 svg）。
          next.svgEvicted = false
          if (guarded.svg != null) {
            next.svg = prepared!.svg
            // 记账用**原文**的字节数：`prepareSvg` 只改了 <svg> 头上那几十字节，
            // 而后端给的 `preview.svg_bytes` 与硬闸量的是同一个东西
            next.svgBytes = svgPayloadBytes(guarded.svg, guarded.preview)
            next.svgSeq = seq
          } else if (guarded.preview.mode === 'raster') {
            // raster 是**这一版的裁决**：留着上一次的矢量 SVG 既占内存，
            // 又会让「画布上挂的是哪一版」说不清楚。后端没给 `svg` 而 mode
            // 仍是 vector（老服务端）时才走 else，保留上一版别刷成空白。
            next.svg = null
            next.svgBytes = 0
            next.svgSeq = 0
          }
          // 成功那一刻同时挪动该文件的「最近画好的那份」，并把这一档记进
          // 近期缓存。**晚到的旧请求只入库、不挪 latest**——撤销之后新变体
          // 已经上屏，旧变体的响应再回来不该把画面拽回去（同文件的另一个副本
          // 仍可能在等这份结果，所以不能整个丢掉）。
          set((s) => {
            if (artifactValidation) {
              const suffix = artifactKeySuffix(artifactValidation)
              return {
                byKey: { ...s.byKey, [key]: { ...(s.byKey[key] ?? EMPTY), ...next } },
                ...(suffix && next.manifest ? { adoptedManifest: { ...s.adoptedManifest, [`${fileId}${suffix}`]: next.manifest } } : {}),
              }
            }
            const entry = { ...(s.byKey[key] ?? EMPTY), ...next }
            if (prepared?.prefix) svgPrefixes.set(entry, prepared.prefix)
            const fresher = !slot.unused && seq >= (s.latestSeq[family] ?? 0)
            const recent = [
              key,
              ...(s.recent[family] ?? []).filter((k) => k !== key),
            ].slice(0, RECENT_VARIANTS)
            return {
              byKey: { ...s.byKey, [key]: entry },
              latest: fresher ? { ...s.latest, [family]: key } : s.latest,
              latestSeq: fresher ? { ...s.latestSeq, [family]: seq } : s.latestSeq,
              recent: { ...s.recent, [family]: recent },
              // 按响应到达的顺序记：会话对一张图串行执行，最后回来的就是它此刻的账
              inconsistent: slot.unused ? s.inconsistent : { ...s.inconsistent, [fileId]: (res.unrestored ?? 0) > 0 },
            }
          })
          // 刚往堆里加了一份 payload：立刻把驻留字节收回预算之内。
          // **在 set 之后单独走一趟**，不塞进上面那个 updater——驱逐要记诊断
          // 事件，而 state updater 里不该有副作用。没超预算时它一个 set 都不发。
          //
          // **这一趟收不干净**，而且是按设计收不干净：`pinned()` 认
          // `inflight.busy`，而此刻本键的 busy 还是 true（它要等外层 finally
          // 才松），于是刚存进去的这一份**永远不在自己这一趟的候选里**。
          // 最新那一版是 latest，本来就该 pin；但**晚到的旧变体**不是——它
          // 既不在画布上也不是 latest，却同样被自己的 busy 挡住。收尾那一趟
          // （外层 finally）才是让它收敛的那一次。
          slot.snapshotReady = observed && !slot.unused && ownsSlot()
          if (!slot.unused) perfRenderApplied(perfHandle)
          get().evictSvgBudget()
          recordDiagnosticEvent({
            type: 'render.success',
            file: fileHash(fileId),
            variant: variantHash(key),
            duration_ms: Date.now() - startedAt,
            // manifest 摘要**只有计数与图幅**：元素的 label 是图内文字
            element_count: res.manifest?.elements.length ?? 0,
            size_mm: res.manifest?.size_mm,
            warning_count: res.warnings?.length ?? 0,
            rev: res.rev,
          })
        } catch (err) {
          perfRenderResponse(perfHandle, false)
          // 诊断先记，**再**分「被新请求顶掉」还是「终态失败」——被顶掉的那次
          // 同样是一次真实的失败尝试，不记的话 trace 里就是一条有去无回的
          // render.request，读起来像卡死
          recordDiagnosticEvent({
            type: 'render.error',
            file: fileHash(fileId),
            variant: variantHash(key),
            duration_ms: Date.now() - startedAt,
            // **机器可读的 code**，不是 traceback、不是报错原文——
            // 那两样里装着用户的脚本与路径
            code: watchdog.timedOut() ? 'timeout' : slot.stopped ? 'stopped' : err instanceof EngineError ? err.code : 'unknown',
          })
          // 换过项目：旧项目的失败同样不落进当前项目（条目、确认框、排队的重试都不要）
          if (!canAdopt()) return
          // 用户点了「停止」：不是失败，不留错误块、不弹提示。变体条目回到发请求之前的样子（有过一版就仍是那一版，没有就 idle），
          // `wantPatches` 记成这一版——同步器据此不会立刻把它又发出去。停止之后才排进来的新请求照常往下跑
          if (slot.stopped) {
            slot.stopped = false
            if (slot.queued == null) {
              patch(key, {
                fileId,
                status: get().byKey[key]?.lastPatches != null ? 'ready' : 'idle',
                error: null,
                code: '',
                traceback: '',
                wantPatches: renderRequestIdentity(current, chart, chartSource, figureOrigin, renderProfile),
              })
              return
            }
          }
          if (err instanceof EngineError && executionOwner.still()) observeFigureExecution(err.figureSnapshotInvalidation, projectAtStart)
          // 后端说这一版是按旧改指表画的、表已经变了（ADR 0106 §五；别的窗口改的也算）：不是失败，
          // 不留错误块——标 stale，同步器按新表重排（本窗口自己改的表，`invalidateInflight` 通常已先丢掉它）
          if (err instanceof EngineError && err.code === INPUT_REMAP_CHANGED_CODE && slot.queued == null) {
            get().markStale([fileId])
            return
          }
          // 在途期间又排了新请求：直接跑最新那次，别停在旧请求的错误上
          // （否则 wantPatches 已等于新改动，同步器会永远跳过它）
          if (slot.queued != null) {
            current = slot.queued.patches
            dpi = slot.queued.previewDpi
            seq = slot.queued.seq
            currentPurpose = slot.queued.purpose
            slot.queued = null
            continue
          }
          // 后台补渲染被暂缓（会话池已满）：不是失败。回到发请求之前的样子——有过一版就仍是那一版（ready），
          // 没有就 idle；不留错误块、不弹提示。wantPatches 清掉、deferredPatches 记下，同步器不会以后台身份重发
          if (err instanceof EngineError && err.code === RENDER_DEFERRED_CODE) {
            patch(key, {
              fileId,
              status: get().byKey[key]?.lastPatches != null ? 'ready' : 'idle',
              error: null,
              code: '',
              wantPatches: null,
              deferredPatches: renderRequestIdentity(current, chart, chartSource, figureOrigin, renderProfile),
            })
            return
          }
          // 首开要先选运行目录（U03）：不是错误块，是一次确认——载荷交给 envStore，
          // `WorkdirConfirmDialog` 渲染它；条目上也留一份，「稍后」之后还能再开
          const confirmation =
            err instanceof EngineError ? (err.confirmation ?? null) : null
          if (confirmation) {
            useEnvStore.getState().requestWorkdirConfirmation(confirmation, projectAtStart)
          }
          // 跑前的依赖门（U04）：同样不是错误块，是一次授权——载荷交给依赖修复 store，
          // `DependencyPrepareDialog` 渲染它；条目上也留一份，「稍后」之后错误块里还能再开
          const dependencyPreparation =
            err instanceof EngineError ? (err.dependencyPreparation ?? null) : null
          if (dependencyPreparation) {
            useEnvStore
              .getState()
              .requestDependencyPreparation(dependencyPreparation, projectAtStart)
          }
          // 数据找不到（ADR 0106）：同样不是错误块，是请用户指认一次——载荷交给 envStore，
          // `MissingInputDialog` 渲染它；条目上也留一份，关掉之后错误块里还能再开
          const missingInput =
            err instanceof EngineError ? (err.missingInput ?? null) : null
          if (missingInput) {
            useEnvStore.getState().requestMissingInput(missingInput, projectAtStart)
          }
          if (err instanceof EngineError && err.code === NATIVE_FIGURE_INCONSISTENT) {
            set((s) => ({ inconsistent: { ...s.inconsistent, [fileId]: true } }))
          }
          if (artifactValidation && (err instanceof ArtifactValidationError || (err instanceof EngineError && err.code === 'artifact_source_unavailable'))) {
            rejectArtifactRenders(fileId, artifactValidation, err, key)
          }
          // 失败时保留旧 SVG，用户还能看到上一版
          patch(key, {
            fileId,
            status: 'error',
            failSeq: ++failureSeq,
            // 计算图的来源/配对可能已失效；终态失败后旧图只能显示。
            // 保留 lastPatches，避免同步器把这次失败当作尚未请求而自动重试。
            ...(chart || figureOrigin !== undefined || (err instanceof EngineError && err.code === 'render_preview_invalid')
              ? { stale: true } : {}),
            ...(artifactValidation ? { stale: true, manifest: null, svg: null, svgBytes: 0, svgSeq: 0 } : {}),
            code: err instanceof EngineError || err instanceof ArtifactValidationError ? err.code : '',
            module: err instanceof EngineError ? err.module : '',
            installRoute: err instanceof EngineError ? err.installRoute : undefined,
            projectEnv: err instanceof EngineError ? (err.projectEnv ?? null) : null,
            dependencyRepair:
              err instanceof EngineError ? (err.dependencyRepair ?? null) : null,
            confirmation,
            dependencyPreparation,
            missingInput,
            workdirHint: err instanceof EngineError ? (err.workdirHint ?? null) : null,
            error: watchdog.timedOut()
              ? msg('render.timeout', { minutes: watchdog.minutes() }, 'errors')
              // code 有文案时按当前语言包装（worker 的 error 原文是中文，
              // 英文界面直接透出 = 泄漏系统文案，issue #30 实测撞见）
              : engineErrorMsg(err),
            traceback: err instanceof EngineError ? err.traceback : '',
          })
          return
        } finally {
          watchdog.clear()
        }
        if (!ownsSlot() || slot.unused || slot.queued == null) break
        current = slot.queued.patches
        dpi = slot.queued.previewDpi
        seq = slot.queued.seq
        currentPurpose = slot.queued.purpose
        slot.queued = null
      }
    } finally {
      slot.busy = false
      slot.finish?.()
      if (ownsSlot()) {
        inflight.delete(key)
        // 无人再要的中间值既不推进 latest，也不能永远钉在 rendering。
        if (slot.unused && get().byKey[key]?.status === 'rendering') {
          patch(key, { status: get().byKey[key]?.lastPatches != null ? 'ready' : 'idle', wantPatches: null })
        }
      }
      // **松手之后再收一趟**：上面每一次成功都在自己的 busy pin 底下跑的
      // 驱逐，漏掉的恰好是自己这一份。晚到的旧变体（12 MiB）+ 已上屏的最新
      // 版（12 MiB）= 24 MiB 卡在 16 MiB 的每文件预算之上，而在下一次渲染
      // 之前没有任何东西会再触发一趟——「等下次」不是收敛。
      //
      // 排队链（`slot.queued`）里每一轮也各漏一份，同样由这一趟兜底：busy
      // 在整条链上一直是 true，那是对的（该键确实还在渲染），所以收敛点只能
      // 放在链走完之后。没超预算时它一个 set 都不发，代价是一次纯读。
      if (epochAtStart === projectEpoch) get().evictSvgBudget()
      // 这个变体落定了（busy 已松开）。右下角的失败卡（`RenderFailureCard`）直接读这里的条目，成功后条目不再是
      // error，卡自己消失，不需要在这里撤什么
      if (epochAtStart === projectEpoch) {
        // 文件级「构建中」只靠 SSE 的 render.done / render.failed 撤是单通道：事件流被代理 / 安全软件缓冲、
        // 断线重连、队列满丢事件时，响应早已回来，画布角标还挂着「首次构建中…」。SSE 是加速器不是唯一通道——
        // 这个文件没有变体还在渲染时，响应落定这一刻也撤一次（与上面 settle 同一个「无在途」判据；
        // 撤的是文件级提示，后到的 render.done 再撤是空操作）
        get().settleBuilding(fileId)
      }
    }
  },

  retryEnvironmentFailures: () => {
    const ids = new Set<string>()
    for (const v of Object.values(get().byKey)) {
      if (
        v.status === 'error' &&
        ((ENVIRONMENT_CODES as readonly string[]).includes(v.code) ||
          // 「脚本跑完没出图」在换了工作目录模式之后同样值得重跑（ADR 0047）
          (WORKDIR_CODES as readonly string[]).includes(v.code) ||
          // 跑前的依赖门（U04）：准备完成之后那次「需要先准备」也要重排
          v.code === DEPENDENCY_PREPARATION_CODE ||
          // 指认了数据位置 / 改写了脚本里的路径之后（ADR 0106 / 0110）：「找不到数据」那些面板重排——
          // 带载荷的都算（C++ 读取器是 script_error、先判空再 exit 是 script_exited）
          v.code === MISSING_INPUT_CODE ||
          v.missingInput != null ||
          // 沙盒里落空、脚本目录里找得到的引导（#1254）：换了运行目录之后这些面板同样值得重排
          v.workdirHint != null)
      ) {
        ids.add(v.fileId)
      }
    }
    // `markStale` 已经做了要做的三件事：清 lastPatches/wantPatches（否则
    // 同步器跳过）、置 stale、把文件级跟踪位打开（该文件可能一个变体都还
    // 没成功渲染过——冷启动就缺包的面板正是这种）。
    if (ids.size) get().markStale([...ids])
    // An untouched PNG may have stopped at an environment gate before joining the render store.
    retryArtifactEntry()
  },

  markStale: (fileIds) => {
    for (const id of fileIds) cancelPreviewTasks(id)
    invalidateArtifactEntry(fileIds)
    const review = useSourceBackedReview.getState()
    if (review.request && fileIds.includes(review.request.fileId)) review.clear()
    set((s) => {
      const byKey = { ...s.byKey }
      const tracked = { ...s.tracked }
      const recent = { ...s.recent }
      const stopped = { ...s.stopped }
      for (const id of fileIds) {
        delete stopped[id]
        // 脚本变了：近期档里那几张已经不是这个脚本的样子，留着只占内存。
        // `latest` 那一张仍留作显示退路（画布别闪白），但它已经不是权威
        // ——lastPatches 一并清掉，`exactPanelRender` 会当场拒绝它。
        delete recent[id]
        // 该文件可能一个变体都还没渲染过：跟踪位记在文件级，
        // 否则同步器根本看不到「这个面板需要按新脚本重建」
        tracked[id] = true
        let touched = 0
        for (const [k, v] of Object.entries(byKey)) {
          if (v.fileId !== id) continue
          delete recent[renderSourceOf(v)]
          discardRender(k)
          byKey[k] = { ...v, stale: true, lastPatches: null, wantPatches: null, deferredPatches: null,
            ...(v.status === 'rendering' ? { status: 'idle' as const } : {}),
            ...(v.artifactValidation ? { manifest: null, svg: null, svgBytes: 0, svgSeq: 0 } : {}) }
          touched++
        }
        recordDiagnosticEvent({
          type: 'render.stale',
          file: fileHash(id),
          variant_count: touched,
        })
      }
      return { byKey, tracked, recent, stopped }
    })
  },

  reset: (fileId) => {
    cancelPreviewTasks(fileId)
    set((s) => {
      const byKey = { ...s.byKey }
      for (const [k, v] of Object.entries(byKey)) {
        if (v.fileId !== fileId) continue
        delete byKey[k]
        discardRender(k)
      }
      const tracked = { ...s.tracked }
      const latest = { ...s.latest }
      const latestSeq = { ...s.latestSeq }
      const recent = { ...s.recent }
      for (const render of Object.values(s.byKey)) if (render.fileId === fileId) {
        const family = renderSourceOf(render)
        delete latest[family]
        delete latestSeq[family]
        delete recent[family]
      }
      delete tracked[fileId]
      const stopped = { ...s.stopped }
      delete stopped[fileId]
      delete latest[fileId]
      delete latestSeq[fileId]
      delete recent[fileId]
      const inconsistent = { ...s.inconsistent }
      delete inconsistent[fileId]
      const adoptedManifest = Object.fromEntries(Object.entries(s.adoptedManifest).filter(([k]) => !k.startsWith(`${fileId}\u0000`)))
      return { byKey, tracked, latest, latestSeq, adoptedManifest, recent, inconsistent, stopped }
    })
  },

  prune: (live, files) => {
    pruneScheduledRenders(live)
    // pin 名单先刷新，**在早退之前**：这一轮没得清不代表画布上挂的还是上一轮
    // 那几个变体，而驱逐正是靠它认「哪份 payload 现在有人在看」
    liveKeys.clear()
    for (const k of live) liveKeys.add(k)
    // 正在改同一个文件时让当前请求收尾，避免 abort HTTP 后服务端仍在画，
    // 前端却误以为可以一直送新任务。最后一个面板关掉才主动取消本地等待。
    // 变体还没排期时 byKey 里可能没有条目，不能据此断定文件已关闭。
    const consumers = files ?? new Set(Array.from(live, k => get().byKey[k]?.fileId).filter(Boolean))
    const closed = new Set([...mountedFiles].filter(file => !consumers.has(file)))
    mountedFiles = consumers
    for (const [key, slot] of inflight) {
      if (!slot.preview) continue
      slot.unused = !live.has(key)
      if (!slot.unused) continue
      slot.queued = null
      if (!consumers.has(slot.fileId)) {
        discardRender(key)
        get().patch(key, { status: get().byKey[key]?.lastPatches != null ? 'ready' : 'idle', wantPatches: null })
      }
    }
    const s = get()
    const keep = (key: string, v: PanelRender) =>
      live.has(key) ||
      // 撤销的落点：仍在使用的文件留几档精确变体，回退时当场换回精确图与 manifest
      (!closed.has(v.fileId) && (
        s.latest[renderSourceOf(v)] === key ||
        s.recent[renderSourceOf(v)]?.includes(key) === true
      )) ||
      v.status === 'rendering' ||
      inflight.get(key)?.busy === true
    const drop = Object.entries(s.byKey).filter(([k, v]) => !keep(k, v))
    // 没得清就**一个 set 都不发**：这个动作跟在渲染同步的 effect 后面，
    // 每次都写一遍 store 等于给自己造一个无限循环
    if (!drop.length) return
    const byKey = { ...s.byKey }
    for (const [k] of drop) {
      delete byKey[k]
      inflight.delete(k)
    }
    // 近期档索引跟着收敛：条目都清了还留着键会让下一轮 keep() 认一个空壳
    const recent = { ...s.recent }
    for (const [fileId, keys] of Object.entries(recent)) {
      const alive = keys.filter((k) => k in byKey)
      if (alive.length !== keys.length) recent[fileId] = alive
    }
    if (!closed.size) {
      set({ byKey, recent })
      return
    }
    const latest = { ...s.latest }
    const latestSeq = { ...s.latestSeq }
    const inconsistent = { ...s.inconsistent }
    const adoptedManifest = { ...s.adoptedManifest }
    for (const [key, entry] of drop) {
      if (!closed.has(entry.fileId)) continue
      const family = renderSourceOf(entry)
      if (latest[family] === key) {
        delete latest[family]
        delete latestSeq[family]
      }
      if (!recent[family]?.length) delete recent[family]
      // 不一致、脚本领先磁盘和用户停止是文件事实，不能被移除面板抹掉。
      if (inconsistent[entry.fileId] === false) delete inconsistent[entry.fileId]
    }
    for (const key of Object.keys(adoptedManifest)) {
      if (closed.has(key.split('\u0000', 1)[0])) delete adoptedManifest[key]
    }
    set({ byKey, recent, latest, latestSeq, inconsistent, adoptedManifest })
  },

  evictSvgBudget: () => {
    const s = get()
    let byKey = s.byKey
    const drop = (key: string, scope: 'file' | 'global') => {
      byKey = { ...byKey, [key]: dropSvgPayload(byKey[key]) }
      recordDiagnosticEvent({
        type: 'render.svg_evicted',
        file: fileHash(byKey[key].fileId),
        variant: variantHash(key),
        scope,
        bytes: s.byKey[key].svgBytes,
      })
    }
    // 第一趟按文件。每文件独立收敛，否则一个大文件能把别人的近期档全挤掉。
    for (const [fileId, bytes] of Object.entries(residentSvgBytes({ byKey }).byFile)) {
      if (bytes <= SVG_RECENT_BUDGET_PER_FILE) continue
      let left = bytes
      for (const key of evictionOrder(byKey, s.latest, s.recent, fileId)) {
        if (left <= SVG_RECENT_BUDGET_PER_FILE) break
        left -= byKey[key].svgBytes
        drop(key, 'file')
      }
    }
    // 第二趟按全局，跨文件按同一把尺子（svgSeq）排。
    let total = residentSvgBytes({ byKey }).total
    if (total > SVG_RECENT_BUDGET_GLOBAL) {
      for (const key of evictionOrder(byKey, s.latest, s.recent)) {
        if (total <= SVG_RECENT_BUDGET_GLOBAL) break
        total -= byKey[key].svgBytes
        drop(key, 'global')
      }
    }
    // **没驱逐就一个 set 都不发**：这个动作跟在每一次渲染成功后面，
    // 每次都写一遍 store 等于给同步 effect 造一轮空转
    if (byKey !== s.byKey) set({ byKey })
  },

  invalidateInflight: () => {
    projectEpoch += 1
    cancelPreviewTasks()
    directRenders.clear()
    for (const key of inflight.keys()) discardRender(key)
    lastRenderProgress.clear()
    const byKey = { ...get().byKey }
    for (const [key, v] of Object.entries(byKey)) {
      if (v.status === 'rendering' || (v.status === 'idle' && v.wantPatches != null)) {
        byKey[key] = { ...v, status: v.lastPatches != null ? 'ready' : 'idle', wantPatches: null }
      }
    }
    set({ byKey, building: {} })
  },

  clear: () => {
    projectEpoch += 1
    cancelPreviewTasks()
    directRenders.clear()
    lastRenderProgress.clear()
    for (const key of inflight.keys()) discardRender(key)
    liveKeys.clear()
    mountedFiles = new Set()
    set({
      byKey: {},
      tracked: {},
      latest: {},
      latestSeq: {},
      adoptedManifest: {},
      recent: {},
      building: {},
      stopped: {},
      inconsistent: {},
    })
  },
}))

/** Source failures revoke saved bytes; a visibility choice belongs only to its full variant key. */
export function rejectArtifactRenders(fileId: string, guard: AdoptionGuard, error: unknown, ownerKey?: string): void {
  const store = useRenderStore.getState()
  const message = engineErrorMsg(error)
  const variantOnly = message.key === 'artifact.backgroundVisibilityRequired'
  for (const [key, r] of Object.entries(store.byKey)) {
    if (r.fileId !== fileId || r.artifactValidation?.bytesSha256 !== guard.bytesSha256 || r.artifactValidation?.sizeBytes !== guard.sizeBytes) continue
    if (variantOnly && key !== ownerKey) continue
    // 来源驱动的确认失效只落在摘要对得上的那批渲染：同一 PNG 另一个实例若已重新确认（摘要不同），它的渲染不该被牵连
    if ('policy' in guard && classifyArtifactFailure(error).recoverability === 'needs_review' &&
        r.artifactValidation && 'policy' in r.artifactValidation &&
        r.artifactValidation.reconstructionSha256 !== guard.reconstructionSha256) continue
    discardRender(key)
    store.patch(key, {status:'error',code:'artifact_source_unavailable',error:message,
      stale:true,manifest:null,svg:null,svgBytes:0,svgSeq:0})
    for (const [id, png] of Object.entries(useMountedPngStore.getState().byPanel)) {
      if (png.key === key) useMountedPngStore.getState().clear(id)
    }
  }
  // 属性表退路缓存同样失效：来源出问题后不许再拿它冒充
  {
    const suffix = artifactKeySuffix(guard)
    if (suffix) {
      useRenderStore.setState((s) => {
        const k = `${fileId}${suffix}`
        if (!(k in s.adoptedManifest)) return s
        const { [k]: _drop, ...rest } = s.adoptedManifest
        return { adoptedManifest: rest }
      })
    }
  }
  // 来源驱动面板的确认失效：编辑保留、不自动换基，给「重新对照确认」这一个出路
  const failure = classifyArtifactFailure(error)
  if (failure.recoverability === 'needs_review') notifyReconstructionReview(fileId, guard, failure.reason)
}

export const emptyRender = EMPTY

/* -------------------------------------------------------------------------- */
/*  显示回退 ≠ 几何权威                                                        */
/* -------------------------------------------------------------------------- */

/**
 * 面板当前该**显示**的渲染态。
 *
 * 优先自己那份变体；它还没画出来（刚改完值、或刚被 markStale 清掉）时，
 * **manifest / SVG / rev 退回该文件最近画好的那份**——状态类字段
 * （status/error/warnings/timings）一律取自己的，退回的只是「暂时先接着显示
 * 上一张」。不这么做的话每一次输入都会闪回磁盘原图。
 *
 * ⚠️ 返回的 `manifest` **可能来自别的变体、甚至同文件另一个面板**。它只够用来
 * 列元素、判角标、认 role，**绝不能喂给任何几何写操作**——那条路一律走
 * `exactPanelRender` / `exactPanelManifest`。issue #131 就是这么来的：
 * 对齐拿上一版的墨迹 bbox 配当前版的锚点算落点，算出来的位置不属于任何一版。
 */
function invalidArtifactRender(issue: string, own: PanelRender | undefined): PanelRender {
  return { ...(own ?? EMPTY), status: 'error', stale: true, manifest: null, svg: null, svgBytes: 0,
    code: 'artifact_source_unavailable', error: engineErrorMsg(new ArtifactValidationError(issue)) }
}

export function panelRender(
  state: Pick<RenderState, 'byKey' | 'latest'>,
  panel: PanelObject,
  /** 正文所属项目；给了就只收这个项目发出的渲染（见 `panelDisplayView`）。 */
  pj?: string | null,
): PanelRender | undefined {
  const ownRaw = state.byKey[renderKeyOf(panel)]
  const own = pj === undefined ? ownRaw : previewRenderForProject(ownRaw, pj)
  const issue = figureOriginFor(panel) === undefined ? artifactValidationIssue(panel) : null
  if (issue) return invalidArtifactRender(issue, own)
  if (figureOriginFor(panel) === undefined && isAdoptedPanel(panel)) return own
  if (own?.manifest) return own
  const latestRaw = state.byKey[state.latest[renderSourceKey(panel)] ?? '']
  const latest = pj === undefined ? latestRaw : previewRenderForProject(latestRaw, pj)
  const prev = compatibleChartRender(latest, panel) ? latest : undefined
  return mergeRender(own, prev)
}

function compatibleChartRender(render: Pick<PanelRender, 'chartRequest' | 'figureOrigin'> | undefined, panel: PanelObject): boolean {
  return render?.chartRequest === chartRequestIdentity(panel.chart, panel.chartSource, panel.chartFrame?.renderProfile) &&
    sameFigureOrigin(render?.figureOrigin, figureOriginFor(panel))
}

function mergeRender(
  own: PanelRender | undefined,
  prev: PanelRender | undefined,
): PanelRender | undefined {
  if (!prev || prev === own) return own
  if (!own) return prev
  const svg = own.svg ?? prev.svg
  return {
    ...own,
    manifest: own.manifest ?? prev.manifest,
    ...(prev.chartRequest && !own.manifest ? {
      chartRequest: prev.chartRequest, chartRevision: prev.chartRevision, stale: own.stale || prev.stale,
    } : {}),
    svg,
    projectId: own.svg ? own.projectId : prev.projectId,
    rev: own.rev || prev.rev,
    // **表示法跟着 SVG 走**：退回来的是上一版那张图，那么「该怎么显示它」
    // 也得是上一版的答案。拿自己那份（还没画出来 = 默认 vector）去解读别人
    // 的 SVG，正是 raster 面板会在退回窗口里闪一下矢量图的那条路。
    preview: (own.svg ? own.preview : prev.preview) ?? VECTOR_PREVIEW,
  }
}

/**
 * 这个面板**此刻的**几何权威。判据四条，缺一不可：
 *
 *   1. 条目就是 `byKey[renderKeyOf(panel)]`——**不许退回 `latest[fileId]`**
 *      （那可能是上一版，也可能是同文件另一个副本的变体）；
 *   2. 真的有 manifest；
 *   3. `lastPatches` 与当前 overrides 逐字相等——这一版确实画出来过；
 *   4. 没被 `markStale` 标记（脚本改过，旧墨迹框可能整个不作数）。
 *
 * **刻意不要求 `status === 'ready'`**：同一个键重发一次（松手补定稿 dpi）
 * 会把状态打回 'rendering'，而键相同 = overrides 相同 = 几何不变，那份 manifest
 * 依旧对得上；普通 Python 渲染失败时同理，条目里留着的是**这一版**最后一次成功的结果。
 * 计算图的终态失败另置 stale：来源或配对已无法确认，成功重试后才恢复几何资格。
 */
export function exactPanelRender(
  state: Pick<RenderState, 'byKey'>,
  panel: PanelObject,
): PanelRender | null {
  return exactOf(state.byKey[renderKeyOf(panel)], panel)
}

function exactOf(own: PanelRender | undefined, panel: PanelObject): PanelRender | null {
  if ((figureOriginFor(panel) === undefined && artifactValidationIssue(panel)) || !own?.manifest || own.stale) return null
  if (!matchesRequestIdentity(panel, own.lastPatches)) return null
  if (!sameFigureOrigin(own.figureOrigin, figureOriginFor(panel))) return null
  if (panel.chart && (!own.chartRevision || !compatibleChartRender(own, panel))) return null
  return own
}

/** 面板此刻的完整请求身份是否与某条渲染记录在册的那次一致——`lastPatches` 的**唯一比法**。
 * chart / chartSource / figureOrigin / renderProfile 都参与身份，裸比 `JSON.stringify(overrides)`
 * 会把已画好的 chart 面板永远报成未应用（preflight、playground / mcp 宿主与 `exactOf` 同一把尺）。 */
export function matchesRequestIdentity(panel: PanelObject, lastPatches: string | undefined | null): boolean {
  return lastPatches === renderRequestIdentity(panel.overrides, panel.chart, panel.chartSource, figureOriginFor(panel), panel.chartFrame?.renderProfile)
}

/**
 * 清单里这个元素是带着哪些修改画出来的（按对象身份认出它所在的那条渲染记录，再读 `lastPatches`）。
 * `null` = 认不出来，或那条记录已作废——调用方当作「清单可能过期」。
 */
export function patchesBehindElement(
  state: Pick<RenderState, 'byKey'>,
  element: Manifest['elements'][number],
): PanelObject['overrides'] | null {
  const record = Object.values(state.byKey).find((r) => r.manifest?.elements.includes(element))
  if (!record?.lastPatches) return null
  const identity = JSON.parse(record.lastPatches)
  return Array.isArray(identity) ? identity : identity.patches
}

/** 几何权威的 manifest；拿不到就是「现在不许做几何写操作」 */
export function exactPanelManifest(
  state: Pick<RenderState, 'byKey'>,
  panel: PanelObject,
): Manifest | null {
  const render = exactPanelRender(state, panel)
  if (!render) return null
  return pngManifestOf(
    render.preview?.mode === 'raster' || render.svgEvicted ? null : render.manifest,
    renderKeyOf(panel), render.rev, render.manifest,
    useMountedPngStore.getState().byPanel[panel.id],
  )
}

/**
 * 面板的**结构性** manifest：只回答「这张图里有哪些元素、元素之间是什么结构关系」（如 `alias_covers`），
 * 不回答几何。所以与 `exactPanelManifest` 不同——不要求这一版已经画好：连续写入时（输入框打字、
 * 第二次点击赶在上一次渲染返回之前）当前变体的 manifest 还没回来，结构事实却没有变，退到该文件最近
 * 一次成功渲染的那份（`latest`，即画布上挂着的显示退路）。**绝不可拿它做几何写操作**
 * （`display-fallback-vs-geometry-authority.md`）。拿不到（还没渲染过）= `null`，调用方退化为不处理。
 */
export function structuralPanelManifest(
  state: { byKey: Record<string, Partial<Pick<PanelRender, 'manifest' | 'chartRequest' | 'figureOrigin'>> | undefined>; latest: Record<string, string> },
  panel: PanelObject,
): Manifest | null {
  const own = state.byKey[renderKeyOf(panel)]?.manifest
  if (own) return own
  const key = state.latest[renderSourceKey(panel)]
  const prev = key ? state.byKey[key] : undefined
  return (compatibleChartRender(prev, panel) && prev?.manifest) || null
}

/**
 * 画布上此刻挂着的那一版的来源。**判别联合**，不是一个带注释的可选字段：
 * `fallback` 分支在类型上就没有 `manifest`，退回来的墨迹框想流进写路径
 * 得先过 TypeScript 这一关。
 */
export type PanelDisplayView =
  | {
      kind: 'exact'
      currentKey: string
      sourceKey: string
      svg: string
      manifest: Manifest
      render: PanelRender
    }
  | {
      /**
       * 这一版画出来了，但**刻意没有矢量 SVG**（ADR 0022 的 raster 档）：
       * 画布挂的是这一版自己的位图。`manifest` 在——几何权威一个字都不放松。
       * 与 `fallback` 的区别是要害：那个是「暂时挂着**别人**的图」，
       * 这个是「挂着**自己**的图，只是画法不同」。
       */
      kind: 'raster'
      currentKey: string
      sourceKey: string
      svg: null
      manifest: Manifest
      render: PanelRender
    }
  | {
      /**
       * 这一版画出来了，manifest 与几何权威都在，但它的**矢量 payload 被内存
       * 预算清掉了**（`SVG_RECENT_BUDGET_*`）。显示上与 `raster` 同一档（位图），
       * 区别只在成因：那个是引擎的裁决，这个是前端的保留策略。
       *
       * 它必须是一个**独立的档**，不能掉进 `fallback`：掉进去的话诊断里的
       * `display_variant` 会指向另一个变体、`display_exact` 报 false，而画布上
       * 挂的其实就是这一版——「manifest 有、画面无」和「画面是别人的」是两种
       * 不同的错，两种都被 ADR 0022 §8 禁止。
       */
      kind: 'evicted'
      currentKey: string
      sourceKey: string
      svg: null
      manifest: Manifest
      render: PanelRender
    }
  | {
      kind: 'fallback'
      currentKey: string
      sourceKey: string
      svg: string
      manifest?: never
      render: PanelRender | undefined
    }
  | {
      kind: 'empty'
      currentKey: string
      sourceKey: null
      svg: null
      manifest?: never
      render: PanelRender | undefined
    }

/** 面板显示视图的纯面板侧查询键（不含 store 状态），用于按面板精细订阅而不在每次 store 变更时重复序列化 overrides。 */
interface PanelDisplayQuery {
  currentKey: string
  sourceBucket: string
  requestIdentity: string
  chartRequest: string | undefined
  origin: FigureOrigin | undefined
  adoptedNoOrigin: boolean
  invalidArtifact: boolean
  hasChart: boolean
}

function panelDisplayQuery(panel: PanelObject): PanelDisplayQuery {
  const origin = figureOriginFor(panel)
  const renderProfile = panel.chartFrame?.renderProfile
  const requestIdentity = renderRequestIdentity(panel.overrides, panel.chart, panel.chartSource, origin, renderProfile)
  const guard = origin === undefined ? adoptionGuardOf(panel) : undefined
  return {
    currentKey: `${panel.fileId} ${requestIdentity}${artifactKeySuffix(guard)}`,
    sourceBucket: sourceKey(panel.fileId, origin),
    requestIdentity,
    chartRequest: chartRequestIdentity(panel.chart, panel.chartSource, renderProfile),
    origin,
    adoptedNoOrigin: origin === undefined && isAdoptedPanel(panel),
    invalidArtifact: origin === undefined && !!artifactValidationIssue(panel),
    hasChart: !!panel.chart,
  }
}

function resolvePanelDisplayView(
  state: Pick<RenderState, 'byKey' | 'latest'>,
  q: PanelDisplayQuery,
  pj?: string | null,
): PanelDisplayView {
  const { currentKey } = q
  const ownRaw = state.byKey[currentKey]
  const own = pj === undefined ? ownRaw : previewRenderForProject(ownRaw, pj)
  const ownSameOrigin = own !== undefined && (own.figureOrigin === q.origin || sameFigureOrigin(own.figureOrigin, q.origin))
  const exact =
    !q.invalidArtifact &&
    own?.manifest &&
    !own.stale &&
    own.lastPatches === q.requestIdentity &&
    ownSameOrigin &&
    (!q.hasChart || (!!own.chartRevision && own.chartRequest === q.chartRequest))
      ? own
      : null
  if (exact?.svg) {
    return {
      kind: 'exact',
      currentKey,
      sourceKey: currentKey,
      svg: exact.svg,
      manifest: exact.manifest!,
      render: exact,
    }
  }
  if (exact?.svgEvicted) {
    // 这一版的 payload 被预算清掉了。**不许掉进下面的 fallback** ——那会让
    // 画布显示另一个变体的图，而几何权威仍是这一版（issue #131 同款错配）。
    // 显示由 PanelView 走位图链路补上；同步器会另行把这一版重画回来。
    return {
      kind: 'evicted',
      currentKey,
      sourceKey: currentKey,
      svg: null,
      manifest: exact.manifest!,
      render: exact,
    }
  }
  if (exact && exact.preview?.mode === 'raster') {
    // 没有 SVG **不等于**没画出来。这一档要是掉进下面的 fallback 分支，
    // 诊断里的 `display_variant` 会指向另一个变体，`display_exact` 报 false
    // ——画布上明明挂的就是这一版。
    return {
      kind: 'raster',
      currentKey,
      sourceKey: currentKey,
      svg: null,
      manifest: exact.manifest!,
      render: exact,
    }
  }
  if (q.adoptedNoOrigin) return { kind: 'empty', currentKey, sourceKey: null, svg: null, render: own }
  const sourceKey = own?.svg ? currentKey : (state.latest[q.sourceBucket] ?? '')
  const prevRaw = state.byKey[sourceKey]
  const prev = pj === undefined ? prevRaw : previewRenderForProject(prevRaw, pj)
  const prevCompatible =
    prev !== undefined &&
    prev.chartRequest === q.chartRequest &&
    (prev.figureOrigin === q.origin || sameFigureOrigin(prev.figureOrigin, q.origin))
  if (prev?.svg && prevCompatible) {
    return { kind: 'fallback', currentKey, sourceKey, svg: prev.svg, render: own ?? prev }
  }
  return { kind: 'empty', currentKey, sourceKey: null, svg: null, render: own }
}

/**
 * 面板此刻的显示视图。`exact` 只在「挂着的就是自己这一版、且它同时是几何
 * 权威」时给出——所以 `view.manifest` 拿得到就一定能写。
 */
export function panelDisplayView(
  state: Pick<RenderState, 'byKey' | 'latest'>,
  panel: PanelObject,
  /** 正文所属项目；给了就只收这个项目发出的渲染（A 的排版在 B 里打开时挡同名文件的 B 渲染）。 */
  pj?: string | null,
): PanelDisplayView {
  return resolvePanelDisplayView(state, panelDisplayQuery(panel), pj)
}

/**
 * 画布上**此刻挂着的**那一版 SVG 的键（与 panelDisplayView 严格同源）。
 * 预览平面靠它认领「我贴的这份预览是挂在哪一版 SVG 上的」——键一变，DOM
 * 节点就已经整个被换掉了，账本必须作废，否则还原会写到一批野引用上。
 */
export function activeRenderKey(
  state: Pick<RenderState, 'byKey' | 'latest'>,
  panel: PanelObject,
): string {
  const view = panelDisplayView(state, panel)
  return view.sourceKey ?? view.currentKey
}

/**
 * panelRender 的 hook 版；引用稳定（自己那份画好之后就是 store 里那个对象）。
 * 接受 null 是为了调用方不必为「还没选中面板」再套一层条件 hook。
 */
export function usePanelRender(
  panel: PanelObject | null | undefined,
  /** 正文所属项目；给了就只收这个项目发出的渲染（见 `panelDisplayView`）。 */
  pj?: string | null,
): PanelRender | undefined {
  const currentKey = panel ? renderKeyOf(panel) : ''
  const sourceBucket = panel ? renderSourceKey(panel) : ''
  const origin = panel ? figureOriginFor(panel) : undefined
  const issue = panel && origin === undefined ? artifactValidationIssue(panel) : null
  const allowFallback = !!panel && !issue && (origin !== undefined || !isAdoptedPanel(panel))
  const chartReq = panel ? chartRequestIdentity(panel.chart, panel.chartSource, panel.chartFrame?.renderProfile) : undefined
  const ownRaw = useRenderStore((s) => (panel ? s.byKey[currentKey] : undefined))
  // 本变体已有 manifest 时不读 latest，避免同文件兄弟变体渲染更新 latest 时连带重渲染本面板
  const prevRaw = useRenderStore((s) => {
    if (!allowFallback) return undefined
    const ownEntry = s.byKey[currentKey]
    const ownForPj = pj === undefined ? ownEntry : previewRenderForProject(ownEntry, pj)
    if (ownForPj?.manifest) return undefined
    const latestEntry = s.byKey[s.latest[sourceBucket] ?? '']
    return latestEntry !== undefined &&
      latestEntry.chartRequest === chartReq &&
      (latestEntry.figureOrigin === origin || sameFigureOrigin(latestEntry.figureOrigin, origin))
      ? latestEntry
      : undefined
  })
  const own = pj === undefined ? ownRaw : previewRenderForProject(ownRaw, pj)
  const prev = pj === undefined ? prevRaw : previewRenderForProject(prevRaw, pj)
  return useMemo(() => issue ? invalidArtifactRender(issue, own) : (own?.manifest ? own : mergeRender(own, prev)), [own, prev, issue])
}

/**
 * 已采用面板（ADR 0139）的**属性表专用**显示退路：新变体的 manifest 还没回来时，
 * 只许退到 `adoptedManifest`（真实采用渲染成功时按 fileId+guard 后缀写入，不碰 `latest`）里**同一个采用 guard**的上一版——
 * 同一份来源 / 同一次采用，只是 overrides 不同，元素清单（gid / 可编辑字段）不变。
 * guard 不同（换了来源字节、重新采用、另一副本）一律不退，返回 null：不许拿别的素材的 manifest 冒充。
 * 只供「列字段 / 认 role」的只读显示；几何仍只认 `exactPanelManifest`。
 * 为什么要有：逐字输入每个字都提交一次 override，新变体 manifest 回来前属性表若卸成构建提示，
 * 回来时重挂的文字框会全选，下一个字就替换了前一个（QA-WIN-35）。
 */
export function sameGuardFallbackManifest(
  state: Pick<RenderState, 'adoptedManifest'>,
  panel: PanelObject,
): Manifest | null {
  if (!isAdoptedPanel(panel) || artifactValidationIssue(panel)) return null
  const suffix = artifactKeySuffix(adoptionGuardOf(panel))
  if (!suffix) return null
  return state.adoptedManifest[`${panel.fileId}${suffix}`] ?? null
}

export function usePanelInspectorManifest(panel: PanelObject | null | undefined): Manifest | null {
  const render = usePanelRender(panel)
  const fallback = useRenderStore((s) => (panel ? sameGuardFallbackManifest(s, panel) : null))
  return render?.manifest ?? fallback
}

/**
 * **显示用** manifest：可能来自上一版或同文件另一个副本。
 * 只用于列元素 / 认 role / 画角标这类读操作。
 * 名字里的 `Display` 是刻意的——调用点上一眼就该看出这不是权威。
 * 要写几何（对齐、拖动、缩放、命中后改文档）一律用 `useExactPanelManifest`。
 */
export function usePanelDisplayManifest(panel: PanelObject | null | undefined): Manifest | null {
  const render = usePanelRender(panel)
  const png = useMountedPngStore((s) => panel ? s.byPanel[panel.id] : undefined)
  if (!render?.manifest || !panel) return null
  return pngManifestOf(null, renderKeyOf(panel), render.rev, render.manifest, png) ?? render.manifest
}

/**
 * `panelDisplayView` 的 hook 版。画布用它把「此刻挂的是哪一版、是不是精确的」
 * 落进 DOM（`data-display` / `data-display-key`）——这既是诊断线索，也是 e2e
 * 唯一能诚实断言「撤销之后画面真的换了」的观测点：撤销命中缓存时**根本不会
 * 发渲染请求**，拿 HTTP 往返当代理会把正确行为判成红。
 */
export function usePanelDisplayView(
  panel: PanelObject | null | undefined,
  pj?: string | null,
): PanelDisplayView | null {
  // 预计算面板侧查询键，避免无关面板写 store 时在 selector 里重复序列化 overrides；
  // 经 useShallow 按字段浅比较，只有本面板最终解析出的显示视图真变了才触发重渲染。
  const query = panel ? panelDisplayQuery(panel) : null
  return useRenderStore(
    useShallow((s) => (query ? resolvePanelDisplayView(s, query, pj) : null)),
  )
}

/** 当前变体的 canonical 渲染态；几何写入还须经 useExactPanelManifest 选择已上屏的 PNG。 */
export function useExactPanelRender(panel: PanelObject | null | undefined): PanelRender | null {
  const currentKey = panel ? renderKeyOf(panel) : ''
  const own = useRenderStore((s) => (panel ? s.byKey[currentKey] : undefined))
  return useMemo(
    () => panel ? exactOf(own, panel) : null,
    [own, panel],
  )
}

/** 几何权威的 manifest；null = 正在同步，几何交互一律禁用 */
export function useExactPanelManifest(panel: PanelObject | null | undefined): Manifest | null {
  const render = useExactPanelRender(panel)
  const png = useMountedPngStore((s) => panel ? s.byPanel[panel.id] : undefined)
  if (!render || !panel) return null
  return pngManifestOf(
    render.preview?.mode === 'raster' || render.svgEvicted ? null : render.manifest,
    renderKeyOf(panel), render.rev, render.manifest, png,
  )
}

/** 预览只消费实际响应所属项目的 SVG；嵌入宿主旧种子只在当前项目沿用。 */
export function previewRenderForProject(render: PanelRender | null | undefined, pj: string | null): PanelRender | undefined {
  return render && (render.projectId === pj || (render.projectId === undefined && pj === currentProjectId()))
    ? render : undefined
}

/** Freeze real renderer sources synchronously; the compositor consumes the same references. */
function panelSource(o: PanelObject, pj: string | null): PanelSource {
  if (hasFigureSnapshotPreview(o)) {
    // This is an explicit leaving moment, not the current editable renderer.
    // Freeze ref/project/ordered patches now; an unrelated cached SVG is no proof.
    const input = structuredClone({ id: o.fileId, patches: o.overrides, reference: o.figureSnapshot })
    const png = engineTransport() ? Promise.resolve(null)
      : enginePreviewPng(input.id, input.patches, TIMELINE_THUMB_PX, undefined,
        { figure_snapshot: input.reference }, pj).catch(() => null)
    return { png }
  }
  if (o.figureOrigin !== undefined) {
    const input = structuredClone({ id: o.fileId, patches: o.overrides, origin: o.figureOrigin })
    const render = previewRenderForProject(exactPanelRender(useRenderStore.getState(), o), pj)
    const transport = engineTransport()
    const pending = !validFigureOrigin(input.origin, input.id) || o.chart !== undefined || o.chartSource !== undefined
      ? Promise.reject(new EngineError('Invalid historical Figure input.', '', 'svg_source_unavailable'))
      : transport
      ? !transport.supportsFigureOriginRender || !transport.previewPngSnapshot
        ? Promise.reject(new EngineError('This host does not support historical Figure inputs.', '', 'svg_source_unavailable'))
        : transport.previewPngSnapshot(input.id, input.patches, TIMELINE_THUMB_PX, undefined, undefined, undefined, input.origin)
      : enginePreviewPngSnapshot(input.id, input.patches, TIMELINE_THUMB_PX, undefined, { figure_origin: input.origin }, pj)
    const png = pending.then(async frame => {
      if (!frame.manifest || !sameFigureOrigin(input.origin, frame.figureOrigin)) {
        if (frame.url.startsWith('blob:')) URL.revokeObjectURL(frame.url)
        return null
      }
      if (!frame.url.startsWith('blob:')) return frame.url
      try {
        const blob = await (await fetch(frame.url)).blob()
        return await new Promise<string | null>(resolve => {
          const reader = new FileReader()
          reader.onload = () => resolve(typeof reader.result === 'string' ? reader.result : null)
          reader.onerror = () => resolve(null)
          reader.readAsDataURL(blob)
        })
      } finally { URL.revokeObjectURL(frame.url) }
    }).catch(() => null)
    return { svg: render?.svg ?? undefined, png }
  }
  // current 已换但 clear 之前仍握有旧项目的真实 SVG；认响应归属，不认此刻全局 pj。
  const here = pj === currentProjectId()
  const candidate = o.chartSource !== undefined
    ? exactPanelRender(useRenderStore.getState(), o) : panelRender(useRenderStore.getState(), o)
  const render = previewRenderForProject(candidate, pj)
  if (o.chartSource !== undefined) {
    // 发起时冻结整份请求和项目；不能等别的图片解码完后再拿新项目里的同名文件。
    const input = structuredClone({ id: o.fileId, chart: o.chart, patches: o.overrides, source: o.chartSource })
    // /2 面板的位图必须按它自己的 profile 出：漏发时后端默认 /1，合成器却拿 /2 的
    // crop / 落位去套那批像素——两张不同的图被悄悄拼在一起。
    const profile = o.chartFrame?.renderProfile
    const transport = engineTransport()
    const pending = !input.chart
      ? Promise.reject(new EngineError('A chart source requires a chart.', '', 'chart_model_invalid'))
      : transport
      ? !transport.supportsChartRender || !transport.supportsChartSourceRender || !transport.previewPngSnapshot
        ? Promise.reject(new EngineError('This host does not support chart sources.', '', 'chart_render_unsupported'))
        : transport.previewPngSnapshot(input.id, input.patches, TIMELINE_THUMB_PX, undefined, input.chart, input.source, undefined, profile)
      : enginePreviewPngSnapshot(input.id, input.patches, TIMELINE_THUMB_PX, undefined,
        { chart: input.chart, ...chartSourceFields(input.source), ...(profile !== undefined ? { render_profile: profile } : {}) }, pj)
    const png = pending.then(async frame => {
      if (!frame.manifest || !frame.chartRevision) {
        if (frame.url.startsWith('blob:')) URL.revokeObjectURL(frame.url)
        return null
      }
      // 位图与精确那一版同一身份：精确渲染在册时 revision 必须相等，不能拿任意
      // 非空 revision 就收（否则 /1 的像素能冒充 /2 的当前变体）。
      if (render?.chartRevision !== undefined && frame.chartRevision !== render.chartRevision) {
        if (frame.url.startsWith('blob:')) URL.revokeObjectURL(frame.url)
        return null
      }
      if (!frame.url.startsWith('blob:')) return frame.url
      // 保留可重复消费的冻结图源，释放宿主 blob，即使 SVG 先成功也不会泄漏。
      try {
        const blob = await (await fetch(frame.url)).blob()
        return await new Promise<string | null>((resolve) => {
          const reader = new FileReader()
          reader.onload = () => resolve(typeof reader.result === 'string' ? reader.result : null)
          reader.onerror = () => resolve(null)
          reader.readAsDataURL(blob)
        })
      } finally { URL.revokeObjectURL(frame.url) }
    }).catch(() => null)
    return { svg: render?.svg ?? undefined, png }
  }
  const mtime = here ? useAssetStore.getState().byId[o.fileId]?.mtime : undefined
  const url = panelSrc(o.fileId, o.fileKind, 400, mtime, pj) || undefined
  if (!render?.svg && !url) return null
  return { svg: render?.svg ?? undefined, url }
}

export function captureThumbSources(doc: FigureDocument, pj: string | null = currentProjectId()): ThumbSources {
  const sources = new Map<string, PanelSource>()
  try {
    for (const o of doc.objects) if (o.type === 'panel' && !o.hidden) sources.set(o.id, panelSource(o, pj))
  } catch {
    return null
  }
  return sources
}

// Store only the function here; no document/render state is read during module initialization.
installMomentSources(captureThumbSources)
