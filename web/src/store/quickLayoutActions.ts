/**
 * 一键排版的**落地**（ADR 0199，高级功能 `quick-layout`）。求解与核对都在后端（`/api/pro/quick-layout/plan`，
 * **只算不写**）；这里只做四件事：收集选区、发请求、回来核对「图还是出发时那样」、**一次 commit**。
 *
 * 纪律照 `issueFixActions`（ADR 0080）：
 *
 * * **一次排版一条历史**：所有面板的覆盖、摆放与标签在同一个 `commit` 里落下，⌘Z 一步撤回。
 * * **直接落地，不出修改方案卡**（维护者 2026-11-30 定；ADR 0206 修订，PR 4 的「先出卡」撤回）：求解回来核对通过就 commit，
 *   「已排好 · 撤销」胶囊是反悔的口；`ai.change_plan.enabled` 只管改图助手，不管一键排版。
 * * **等待期间文档被改过就丢弃**：发请求前记下每张相关面板的整个对象、页面与规范，回来对不上就不写，
 *   并把共享 worker 按此刻的列表重放（后端说通过时 worker 停在候选上）。
 * * **失败什么都不改**：不弹窗、不报红，一句话说「没排好」；请求抛了 / 形状不对是「不知道」，同样重放。
 * * **只走 documentStore**：dirty、undo、autosave 与手改一模一样；这里没有任何权益判断（置灰只是画法，
 *   权威在后端，ADR 0199 §九）。
 * * 标签对象与免费的「添加序号标签」同一个构造（`actions.makeSubLabel`）。
 */
import { current, isDraft } from 'immer'
import { create } from 'zustand'
import { emitActivity } from '@/lib/activity'
import { effectiveOverride } from '@/lib/effectiveOverride'
import { releaseOwned } from '@/lib/styleOwned'
import { literal, msg, t as translate, type UiMessage } from '@/i18n'
import { quickLayoutPlan, type LayoutPlacement, type QuickLayoutRequest, type QuickLayoutResponse } from '@/lib/api'
import { ArtifactValidationError, refuseArtifactOperation } from '@/lib/artifactValidation'
import { ellipsizeName } from '@/lib/middleEllipsis'
import { pageColumnsOf } from '@/lib/pageColumns'
import { engineTransport } from '@/lib/engineTransport'
import { takeCheckpoint } from '@/lib/timelineCheckpoint'
import { isSubLabel } from '@/lib/stylePresets'
import { PRO_NAME } from '@/lib/brand'
import { canvasTextDefaults } from '@/lib/typography'
import type { CanvasObject, FigureDocument, PanelObject, PanelOverride, TextObject } from '@/types/document'
import { panelRotation } from '@/types/document'
import { makeSubLabel, movableTargets, pendingPdfRedraw } from './actions'
import { useDocumentStore } from './documentStore'
import { finishActiveGesture } from './gestureCoordinator'
import { licenseHas, useLicenseStore } from './licenseStore'
import { followPreviewSizes } from './previewQueue'
import { currentSpec } from './issueFixActions'
import { exactPanelManifest, useRenderStore } from './renderStore'
import { requestRender } from './renderScheduler'
import { alignNewFigures } from './styleBinding'
import { useRuntimeAssetStore } from './runtimeAssetStore'
import { useSelectionStore } from './selectionStore'
import { useUiStore, type StatusAction } from './uiStore'
import {
  readQuickLayoutPrefs,
  resolveCanvasMode,
  type QuickLayoutCanvasMode,
  type QuickLayoutTarget,
} from '@/lib/quickLayoutPrefs'
import { quickLayoutValid } from '@/lib/quickLayoutGrid'
import { nearPanelBox } from '@/lib/subLabelPlacement'
import type { QuickLayoutSpecChange } from '@/lib/api'
import type { QuickLayoutMemo } from '@/types/document'

const hist = (key: string): UiMessage => msg(`history.${key}`, undefined, 'workspace')
const note = (key: string, values?: Record<string, unknown>): UiMessage =>
  msg(`status.${key}`, values, 'workspace')

/**
 * 「撤销」走 `runUndoRedo`（唯一的撤销入口，让位判据在那里）。它的模块（`hooks/useKeyboard`）反过来
 * import 命令面板、命令面板 import 本模块，静态 import 会成环——所以由 `useKeyboard` 在模块加载时把它交进来。
 */
let undoRunner: (() => void) | null = null
export function setQuickLayoutUndoRunner(run: () => void): void {
  undoRunner = run
}

/**
 * 按钮的忙碌态（请求期间）与拖分隔线的预览轮廓（mm，只画淡色框；松手后等方案期间留着，方案回来 / 失败时清掉）。
 * 运行时状态，不进文档；一次只跑一轮
 */
export const useQuickLayoutStore = create<{
  busy: boolean
  preview: Record<string, Box> | null
  /** 拖动中正由图本身（而不是淡色轮廓）跟手的那几张图的 id：这些不再画轮廓 */
  live: readonly string[] | null
  /** 正在拖的那条分隔线（mm）：拖动中把手跟着走、读出两侧的宽（高）；松手后等方案期间留着 */
  drag: GutterDragView | null
}>(() => ({
  busy: false,
  preview: null,
  live: null,
  drag: null,
}))

/** 拖动中的分隔线：位置（已含位移）、沿线范围、把手所在的比例位置、两侧尺寸 */
export interface GutterDragView {
  axis: 'col' | 'row'
  pos: number
  from: number
  to: number
  along: number
  sizes: [number, number]
}

/** 拖分隔线的画面跟手层：方案 commit 之后告诉它最终的框（它负责保持到图真正落位） */
export interface QuickLayoutCommitObserver {
  onCommitted(boxes: Record<string, [number, number, number, number]>): void
}

export type QuickLayoutOutcome =
  | 'applied'
  /** 排完与现在看不出差别：文档一个字没动 */
  | 'unchanged'
  | 'busy'
  | 'too_few'
  | 'stale'
  | 'failed'
  | 'not_licensed'

/** 成功胶囊多留一会儿：那一行灰字要读得完（带动作的胶囊本来不自己走） */
const DONE_DISMISS_MS = 10_000

const same = (v: unknown): string => JSON.stringify(v ?? null)
/** 一个对象「用户看得见的那部分」：`figureSnapshot` 是渲染回来后台补记的凭据，图没变它也会变，不算用户改过 */
const sameObject = (o: object): string => same({ ...o, figureSnapshot: undefined })

type Box = [number, number, number, number]
const boxOf = (p: PanelObject): Box => [p.x, p.y, p.w, p.h]

/**
 * 求解器按「整张图」摆放与校验（字号 / 轴线对齐 / 间距）。被裁剪的图（`crop` = 相对整图的 0–1 比例框）
 * 页面上的框只是可见部分，显示比例 = 可见框 / crop.w，所以规划请求发整图框，落位再换回可见框，比例尺才与校验的一致。
 */
export function fullBoxOf(p: PanelObject): Box {
  return fullFromVisible(p.crop, boxOf(p))
}

/** 页面上的可见框 -> 整图框（`visibleBox` 的逆）；没裁剪原样。拖分隔线的预览 / 网格记忆里都是可见框，发求解器前走这里 */
export function fullFromVisible(crop: PanelObject['crop'], b: Box): Box {
  if (!crop) return b
  const [x, y, vw, vh] = b
  const w = vw / crop.w
  const h = vh / crop.h
  return [x - crop.x * w, y - crop.y * h, w, h]
}

/** 求解器的整图框 -> 页面上的可见框（`fullBoxOf` 的逆）；没裁剪原样 */
function visibleBox(crop: PanelObject['crop'], b: Box): Box {
  if (!crop) return b
  const [x, y, w, h] = b
  return [x + crop.x * w, y + crop.y * h, w * crop.w, h * crop.h]
}

/**
 * 这张图能不能参与求解（改图幅 / 轴位置）：有图内编辑入口的脚本出图，没旋转 / 翻转，不是位图，不是 native，
 * 不是 artifact / 来源驱动的图。其余的只当固定盒子。判据只在这里，后端对 native / 重复图另有一道。
 */
export function resizable(p: PanelObject): boolean {
  // 有图内编辑入口（脚本出图，`obj.script`）就能排：渲染与几何由引擎在请求里自己做，
  // 不要求前端此刻已有精确 manifest（没进过图内编辑的图前端本来就没有）
  return p.fileKind !== 'raster' && !!p.script && placeable(p)
}

/** 格子版面板多认位图照片和旋转 / 翻转过的图：占一格，不重画的那些只移动和等比缩放 */
export function gridEligible(p: PanelObject): boolean {
  return (p.fileKind === 'raster' || !!p.script) && usable(p)
}

/** 格子版里整块参排（`rigid`）的图：旋转 / 翻转 / 裁剪过。页面上看得见的框原样发、原样收 */
export function isRigid(p: PanelObject): boolean {
  return panelRotation(p) !== 0 || !!p.flipH || !!p.flipV || !!p.crop
}

function placeable(p: PanelObject): boolean {
  return panelRotation(p) === 0 && !p.flipH && !p.flipV && usable(p)
}

function usable(p: PanelObject): boolean {
  if (!p.fileId) return false
  if (useRuntimeAssetStore.getState().byId[p.fileId]?.profile === 'native') return false
  try {
    refuseArtifactOperation(p)
  } catch (err) {
    if (err instanceof ArtifactValidationError) return false
    throw err
  }
  return true
}

/**
 * 锁定的图、含锁定成员的分组里的图一律按固定处理（不改位置 / 尺寸 / overrides / 标签）：
 * 判据直接取 `movableTargets`，与拖动 / 方向键同一套。
 */
export function unlocked(panels: readonly PanelObject[]): Set<string> {
  return new Set(movableTargets(panels.map((p) => p.id)).objects.map((o) => o.id))
}

const allPanels = (doc: FigureDocument) => doc.objects.filter((o): o is PanelObject => o.type === 'panel')

/** 选中 ≥ 2 张图就排选中的，否则排当前画布上的全部（ADR 0199 §一） */
export function involvedPanels(doc: FigureDocument): PanelObject[] {
  const all = allPanels(doc)
  const ids = new Set(useSelectionStore.getState().ids)
  const picked = all.filter((p) => ids.has(p.id))
  return picked.length >= 2 ? picked : all
}

/**
 * 作用范围里只有一张可排的图（ADR 0199 §十二：按钮做「图内排版」，下拉里的列数不适用）。
 * 与 `runPlan` 用同一组判据（`involvedPanels` / `unlocked` / `resizable`）；主坐标轴数量由后端渲染后确定。
 */
export function inFigureScope(doc: FigureDocument, eligible = resizable): boolean {
  const involved = involvedPanels(doc)
  const free = unlocked(involved)
  return involved.filter((p) => free.has(p.id) && eligible(p)).length === 1
}

/** 子图标签字母：优先按返回的标签顺序（(a)(b)…），退到面板顺序 */
function letterOf(ref: string, res: Extract<QuickLayoutResponse, { ok: true }>): string {
  const numbered = res.panels.find((p) => p.key === ref)?.index
  if (numbered !== undefined) return String.fromCharCode(97 + numbered)
  let i = res.labels.findIndex((l) => l.key === ref)
  if (i < 0) i = res.panels.findIndex((p) => p.key === ref)
  return String.fromCharCode(97 + Math.max(0, i))
}

const SPEC_ORDER: QuickLayoutSpecChange[] = [
  'font_family',
  'font_size',
  'line_width',
  'tick_direction',
  'legend_frame',
  'text_weight',
  'other',
]

/** 「已按「规范名」改了字体、字号…」：类别按固定顺序，没改动 = 没有这一项 */
function specLine(res: Extract<QuickLayoutResponse, { ok: true }>, specName: string): string | undefined {
  const got = new Set(res.spec_changes)
  const cats = SPEC_ORDER.filter((c) => got.has(c))
  if (!cats.length) return undefined
  const sep = translate('status.quickLayoutSpecSep', { ns: 'workspace' })
  const what = cats.map((c) => translate(`status.quickLayoutSpec.${c}`, { ns: 'workspace' })).join(sep)
  const spec = specName.trim() || translate('status.quickLayoutSpecFallback', { ns: 'workspace' })
  return translate('status.quickLayoutSpecDone', { ns: 'workspace', spec, what })
}

/** 助手的意图没完全排成时说一句（ADR 0235）：组件说没排成 = 按原因类别各一句；档 1 做不到的主图跨格 / 比较组也各一句 */
export function intentLine(res: Extract<QuickLayoutResponse, { ok: true }>): string | undefined {
  const it = res.intent
  if (!it) return undefined
  let kind: 'Group' | 'Span' | 'Shape' | 'Outdated' | 'Emphasis' | undefined
  if (!it.applied) {
    const r = it.reason ?? ''
    kind =
      r === 'pro_outdated'
        ? 'Outdated'
        : r === 'group_not_aligned'
          ? 'Group'
          : r === 'span_unknown_ref' || r === 'span_bad' || r === 'span_too_big' || r === 'no_fit'
            ? 'Span'
            : 'Shape'
  } else if (it.dropped?.includes('compare')) kind = 'Group'
  // 方位没落实（旧组件不认 side）与档 1 做不到主图跨格同一句：都是要更新组件、已按顺序排好
  else if (it.dropped?.includes('emphasis') || it.dropped?.includes('placement')) kind = 'Emphasis'
  return kind ? translate(`status.quickLayoutIntent${kind}`, { ns: 'workspace' }) : undefined
}

/** 画布回合里那一句「实际版面」要的数（ADR 0235 2026-12-09 修订）：后端按求解结果算的事实 + 主图此刻的序号字母 */
export interface ArrangedLayout {
  rows: number
  cols: number
  main?: { label: string; span: [number, number]; side: LayoutPlacement | null }
}

const SIDES: ReadonlySet<unknown> = new Set(['left', 'top', 'right', 'bottom'])

export function arrangedLayoutOf(res: Extract<QuickLayoutResponse, { ok: true }>): ArrangedLayout | undefined {
  // 没有意图（按当前位置排）时回包里没有 `intent.layout`：行列取自回包的网格，不点主图
  const f = res.intent?.layout ?? (res.grid ? { rows: res.grid.rows, cols: res.grid.per_row?.length ? Math.max(...res.grid.per_row) : res.grid.cols } : undefined)
  const count = (v: unknown): v is number => typeof v === 'number' && Number.isInteger(v) && v >= 1
  // 形状不对 = 说不出版面（不说比说错强），不是「版面为空」
  if (!f || !count(f.rows) || !count(f.cols)) return undefined
  const m = 'main' in f ? f.main : undefined
  if (m && !(typeof m.key === 'string' && Array.isArray(m.span) && m.span.length === 2 && m.span.every(count) && (m.side === null || SIDES.has(m.side)))) return undefined
  return {
    rows: f.rows,
    cols: f.cols,
    ...(m ? { main: { label: letterOf(m.key, res), span: m.span, side: m.side } } : {}),
  }
}

/** 要点名的那张偏小的图；两条建议（加宽画布、减少列数）都做不到时不提 */
function smallPlot(res: Extract<QuickLayoutResponse, { ok: true }>): { figure: PanelObject; wider: boolean } | undefined {
  const o = useDocumentStore.getState().doc.objects.find((x) => x.id === res.small_plot_ref)
  if (o?.type !== 'panel') return undefined
  // 规范里还有比这一页更宽的栏位，才建议加宽画布
  const wider = pageColumnsOf(currentSpec()).some((c) => c.w > res.page.w + 0.1)
  const g = res.grid
  const perRow = g ? (g.per_row?.length ? Math.max(...g.per_row) : g.cols) : 1
  return wider || perRow > 1 ? { figure: o, wider } : undefined
}

function sizeAdvice(res: Extract<QuickLayoutResponse, { ok: true }>): string | undefined {
  const limit = res.height_advice_mm
  if (!limit || res.page.h <= limit) {
    const small = smallPlot(res)
    if (!small) return undefined
    const name = figureName(small.figure.id)
    return translate(small.wider ? 'status.quickLayoutNoteSmallPlot' : 'status.quickLayoutNoteSmallPlotFull', { ns: 'workspace', name })
  }
  const rounded = Math.round(res.page.h * 10) / 10
  return translate('status.quickLayoutNoteHeight', {
    ns: 'workspace',
    height: rounded > limit ? rounded : res.page.h,
    limit,
  })
}

function figureName(panelId: string): string {
  const o = useDocumentStore.getState().doc.objects.find((x) => x.id === panelId)
  return o?.type === 'panel' ? ellipsizeName(o.fileId.split('/').pop() ?? o.fileId, (t) => t.length, NAME_CHARS) : ''
}

/** 胶囊上的「查看该图」：选中那张图；换了文档 / 画布、图换过文件就什么都不做 */
function showFigureAction(culprit: PanelObject): StatusAction {
  const at = contextNow()
  return {
    label: note('quickLayoutShowFigure'),
    run: () => {
      if (!sameContext(at)) return
      const current = useDocumentStore.getState().doc.objects.find((o) => o.id === culprit.id)
      if (current?.type === 'panel' && current.fileId === culprit.fileId) useSelectionStore.getState().set([culprit.id])
    },
  }
}

/** 排成了、但提示里点了名的那张画得偏小 */
function smallFigureAction(res: Extract<QuickLayoutResponse, { ok: true }>): StatusAction | undefined {
  const limit = res.height_advice_mm
  if (limit && res.page.h > limit) return
  const small = smallPlot(res)
  return small && showFigureAction(small.figure)
}

function noteLine(res: Extract<QuickLayoutResponse, { ok: true }>, specName: string): UiMessage | undefined {
  const seen = new Set<string>()
  const lines: string[] = []
  const intent = intentLine(res)
  if (intent) lines.push(intent)
  const spec = specLine(res, specName)
  if (spec) lines.push(spec)
  const inFigure = res.mode === 'figure'
  for (const n of res.notes) {
    const id = `${n.code}:${n.ref}`
    if (seen.has(id)) continue
    seen.add(id)
    // 个别标签为绕开图里原地不动的元素偏移不同：维护者暂不要文案，只认这个码、不出一行
    if (n.code === 'label_offset_varied') continue
    if (n.code === 'columns_reduced') {
      lines.unshift(translate('status.quickLayoutNoteColumns', { ns: 'workspace', count: n.count ?? 1 }))
      continue
    }
    if (n.code === 'in_figure') {
      // 排在最前面：先说这次排的是图里面
      lines.unshift(translate('status.quickLayoutNoteInFigure', { ns: 'workspace' }))
      continue
    }
    if (n.code === 'crowded') {
      // 排成了但这张图里的字还挤着：照实点名
      const fileId = figureName(n.ref)
      if (fileId) lines.push(translate('status.quickLayoutNoteCrowded', { ns: 'workspace', name: fileId }))
      continue
    }
    // 图内排版只有一张图：不按「图 a」点名
    const key =
      n.code === 'equal_aspect'
        ? 'status.quickLayoutNoteEqualAspect'
        : inFigure
          ? 'status.quickLayoutNoteSpecNotFixedFigure'
          : 'status.quickLayoutNoteSpecNotFixed'
    lines.push(translate(key, { ns: 'workspace', label: letterOf(n.ref, res) }))
  }
  const advice = sizeAdvice(res)
  if (advice) lines.unshift(advice)
  // 多条也只占一行：用「；」连成一句。成文那一刻的语言（胶囊几秒就走，不跟着切语言重翻）
  return lines.length ? literal(lines.join('；')) : undefined
}

function say(message: UiMessage, tone: 'info' | 'done', opts?: { subline?: UiMessage; dismissMs?: number; action?: StatusAction; secondaryAction?: StatusAction }) {
  useUiStore.getState().setStatus(message, tone, opts)
}

/** 等参与排版、还没出过图的那几张出第一张图（最多 SETTLE_MS），再让画布样式对齐新图（ADR 0081，免费能力）。 */
const SETTLE_MS = 30_000
/** 一次操作出发时所在的文档 / 载入 / 画布：每个 await 回来都对着它核，换了就放弃 */
export interface OpContext {
  documentId: string
  loadSeq: number
  canvasId: string
}
export const contextNow = (): OpContext => {
  const s = useDocumentStore.getState()
  return { documentId: s.documentId, loadSeq: s.loadSeq, canvasId: s.activeCanvasId }
}
export const sameContext = (a: OpContext): boolean => {
  const b = contextNow()
  return a.documentId === b.documentId && a.loadSeq === b.loadSeq && a.canvasId === b.canvasId
}

/** 首图可见时，图幅和项目文字设置可能还在试画。等它落定后再读取整份覆盖列表。 */
function waitForOriginal(ctx: OpContext, ready: Promise<boolean>): Promise<boolean | null> {
  return new Promise(resolve => {
    const finish = (adopted: boolean | null) => {
      clearTimeout(timer)
      unsubscribe()
      resolve(adopted)
    }
    const unsubscribe = useDocumentStore.subscribe(() => {
      if (!sameContext(ctx)) finish(null)
    })
    const timer = setTimeout(() => finish(null), SETTLE_MS)
    void ready.then(finish)
  })
}

export async function settleNewFigures(ctx: OpContext, scope = involvedPanels): Promise<boolean> {
  const participating = () => scope(useDocumentStore.getState().doc)
  const started = performance.now()
  const initial = participating()
  const original = pendingPdfRedraw(initial)
  if (original) {
    // 首图补正实际尺寸不是用户的改动，跟着换到补正后的文档。
    let clicked = useDocumentStore.getState().doc
    const unfollow = followPreviewSizes((id, before, after) => {
      if (before === clicked && initial.some(p => p.id === id)) clicked = after
    })
    const adopted = await waitForOriginal(ctx, original).finally(unfollow)
    if (!sameContext(ctx)) return false
    // null = 没等到。试画没写入时，只有点击之后文档原样才接着排（等的时候改过图就放弃）。
    const fresh = adopted !== null && (adopted || useDocumentStore.getState().doc === clicked)
    if (!fresh || same(initial.map(o => o.id)) !== same(participating().map(o => o.id))) {
      say(note('quickLayoutStale'), 'info')
      return false
    }
  }
  const ready = (id: string) => {
    const cur = useDocumentStore.getState().doc.objects.find((o) => o.id === id)
    return !cur || cur.type !== 'panel' || !!exactPanelManifest(useRenderStore.getState(), cur)
  }
  const involvedNow = original ? participating() : initial
  const free = unlocked(involvedNow)
  const pending = involvedNow.filter((p) => free.has(p.id) && resizable(p) && !ready(p.id))
  if (pending.length) {
    for (const p of pending) requestRender(p)
    await new Promise<void>((resolve) => {
      const done = () => pending.every((p) => ready(p.id))
      if (done()) return resolve()
      const timer = setTimeout(() => {
        unsubscribe()
        resolve()
      }, Math.max(0, SETTLE_MS - (performance.now() - started)))
      const unsubscribe = useRenderStore.subscribe(() => {
        if (!done()) return
        clearTimeout(timer)
        unsubscribe()
        resolve()
      })
    })
  }
  // 等待期间切了文档 / 画布 / 项目：不对新活动的那份做任何事
  if (!sameContext(ctx)) return false
  alignNewFigures()
  return true
}

/**
 * 点「一键排版」。`target` / `gapMm` 来自工具条的小下拉（或命令面板读同一份偏好）；排列、画布与「按规范修」读同一份偏好。
 * 回的结局给用例与调用方看；用户看到的只有一枚胶囊。
 */
export async function runQuickLayout(target: QuickLayoutTarget, gapMm: number): Promise<QuickLayoutOutcome> {
  if (useQuickLayoutStore.getState().busy) return 'busy'
  // 离散动作：先把还开着的手势收干净（与 setFigureFrame 同）
  finishActiveGesture()

  // 先让画布样式落到新放上来的图上，再按落好样式之后的字号排（2026-11-20 走查：刚放上的图还没出第一张图，
  // 一键排版抢在样式前面算完，样式随后才套上，轴标题变粗变大，算好的对齐与留白就不作数了）
  const ctx = contextNow() // 第一个 await 之前取基线，整条链路都对着它核
  useQuickLayoutStore.setState({ busy: true })
  let settled = false
  try {
    settled = await settleNewFigures(ctx)
  } finally {
    useQuickLayoutStore.setState({ busy: false })
  }
  if (!settled) return 'stale' // 静默放弃：文档一个字没动，不说话

  const prefs = readQuickLayoutPrefs()
  const docAtStart = useDocumentStore.getState().doc
  return runPlan({
    involved: involvedPanels(docAtStart),
    target,
    gapMm,
    columns: prefs.columns,
    canvas: resolveCanvasMode(prefs.canvas, docAtStart.page.userSized),
    fixSpec: prefs.fixSpec,
    matchAxisText: prefs.matchAxisText,
    memoFixSpec: prefs.fixSpec,
    label: 'quickLayout',
    checkpoint: true,
    announce: true,
    ctx,
  })
}

/**
 * 多图排版助手的「直接排」（ADR 0235 第 3 期，高级功能 `quick-layout`）：按助手给的意图把**范围内的图**排好——
 * 与工具条一键排版同一条链路（同一个后端、同一次 commit、⌘Z 一步撤回、自动检查点、「已排好 · 撤销」胶囊），
 * 区别只在范围（调用方给的那几张）与意图（`intent`，面板用画布对象 id）。没有授权 = 不发请求（只看建议）。
 */
export async function runQuickLayoutArrange(
  scopeIds: readonly string[],
  /** 不给 = 按当前位置排（与工具条按钮同） */
  intent: QuickLayoutRequest['intent'] | undefined,
  /** 落地之后（已 commit）拿到按求解结果算的版面：画布回合据它说一句，不用模型事先写的话 */
  onLanded?: (layout: ArrangedLayout | undefined) => void,
): Promise<QuickLayoutOutcome> {
  if (!quickLayoutLicensed()) return 'not_licensed'
  if (useQuickLayoutStore.getState().busy) return 'busy'
  finishActiveGesture()
  const ctx = contextNow()
  const ids = new Set(scopeIds)
  const scope = (doc: FigureDocument) => allPanels(doc).filter(p => ids.has(p.id))
  useQuickLayoutStore.setState({ busy: true })
  let settled = false
  try {
    settled = await settleNewFigures(ctx, scope)
  } finally {
    useQuickLayoutStore.setState({ busy: false })
  }
  if (!settled) return 'stale'
  const prefs = readQuickLayoutPrefs()
  const doc = useDocumentStore.getState().doc
  return runPlan({
    involved: scope(doc),
    target: prefs.target,
    gapMm: prefs.gapMm,
    columns: null,
    canvas: resolveCanvasMode(prefs.canvas, doc.page.userSized),
    fixSpec: prefs.fixSpec,
    matchAxisText: prefs.matchAxisText,
    memoFixSpec: prefs.fixSpec,
    label: 'quickLayout',
    checkpoint: true,
    announce: true,
    ctx,
    intent,
    ...(onLanded ? { onLanded: (res: Extract<QuickLayoutResponse, { ok: true }>) => onLanded(arrangedLayoutOf(res)) } : {}),
  })
}

/** 有 `quick-layout` 授权（与工具条一键排版同一判据） */
export function quickLayoutLicensed(): boolean {
  return licenseHas(useLicenseStore.getState().status, 'quick-layout')
}

/**
 * 把**当前画布**上的图排到给定页宽（投稿核对，ADR 0216：一块画布上有几张图时改宽度是一键排版的事）。
 * 与工具条一键排版同一条链路（同一个后端、同一次 commit、⌘Z 一步撤回），区别只在：页宽是给定的、不按画布规范修字（期刊可能不是画布绑的那本）、
 * 不出修改方案卡也不说话（调用方自己的对话框里有结果）。排的是画布上全部的图（不看选区）。
 */
export async function runQuickLayoutToWidth(widthMm: number): Promise<QuickLayoutOutcome> {
  if (useQuickLayoutStore.getState().busy) return 'busy'
  finishActiveGesture()
  const ctx = contextNow()
  useQuickLayoutStore.setState({ busy: true })
  let settled = false
  try {
    settled = await settleNewFigures(ctx, allPanels)
  } finally {
    useQuickLayoutStore.setState({ busy: false })
  }
  if (!settled) return 'stale'
  const prefs = readQuickLayoutPrefs()
  const doc = useDocumentStore.getState().doc
  return runPlan({
    involved: allPanels(doc),
    target: 'page',
    gapMm: prefs.gapMm,
    columns: prefs.columns,
    canvas: 'fit',
    fixSpec: false,
    memoFixSpec: false,
    label: 'quickLayout',
    checkpoint: true,
    announce: false,
    ctx,
    pageW: widthMm,
  })
}

/**
 * 拖分隔线松手：用记着的网格（`doc.quickLayout`）与新的行 / 列比例重排一次——**不再按规范修**（`fix_spec: false`，
 * 约 0.4 s），一次 commit、一条历史「调整排版比例」。记忆已失效 / 有别的一轮在跑 = 什么都不做。
 * 失败只是一句话，图一个字没动（调用方负责收掉预览轮廓——这里的 finally 已经清了）。
 */
export async function runQuickLayoutRatios(
  ratios: { cols: number[]; rows: number[]; rows_mm?: number[] },
  observer?: QuickLayoutCommitObserver,
): Promise<QuickLayoutOutcome> {
  if (useQuickLayoutStore.getState().busy) return 'busy'
  const doc = useDocumentStore.getState().doc
  const memo = doc.quickLayout
  if (!quickLayoutValid(memo, doc.objects)) {
    useQuickLayoutStore.setState({ preview: null, drag: null })
    return 'stale'
  }
  const byId = new Map(doc.objects.map((o) => [o.id, o] as const))
  const cellPanels = Object.keys(memo.cells).map((id) => byId.get(id) as PanelObject)
  const fixedPanels = (memo.fixedIds ?? [])
    .map((id) => byId.get(id))
    .filter((o): o is PanelObject => o?.type === 'panel')
  // 记着的网格里的图现在都得还能排；排不了（被旋转 / 换成位图了）= 这份记忆不作数
  const free = unlocked(cellPanels)
  if (!cellPanels.every((p) => resizable(p) && free.has(p.id))) {
    useQuickLayoutStore.setState({ preview: null, drag: null })
    return 'stale'
  }
  return runPlan({
    involved: [...cellPanels, ...fixedPanels],
    target: memo.target,
    gapMm: memo.gapMm,
    columns: memo.cols,
    canvas: memo.canvas,
    fixSpec: false,
    memoFixSpec: memo.fixSpec,
    ratios,
    label: 'quickLayoutRatios',
    checkpoint: false,
    announce: false,
    observer,
  })
}

export interface PlanRun {
  /** 哪些图参与求解；缺省 `resizable`（格子版面板另认位图照片） */
  eligible?: (p: PanelObject) => boolean
  /** 哪些图整块参排（只有格子版传，见 `isRigid`） */
  rigid?: (p: PanelObject) => boolean
  involved: PanelObject[]
  target: QuickLayoutTarget
  gapMm: number
  columns: number | null
  canvas: QuickLayoutCanvasMode
  fixSpec: boolean
  matchAxisText?: boolean
  /** 写进网格记忆的 `fixSpec`（拖分隔线重排请求里是 false，记忆里仍是那一次排版的选择） */
  memoFixSpec: boolean
  ratios?: { cols: number[]; rows: number[]; rows_mm?: number[] }
  label: 'quickLayout' | 'quickLayoutRatios'
  /** 排版时间线的自动检查点（拖分隔线不打：一次拖动一次撤销就够了） */
  checkpoint: boolean
  /** 成功后说「已排好 · 撤销」（拖分隔线静默） */
  announce: boolean
  /** 拖分隔线的跟手层：commit 之后交最终的框 */
  observer?: QuickLayoutCommitObserver
  /** 出发时的文档 / 画布基线（没给 = 进 runPlan 这一刻取） */
  ctx?: OpContext
  /** 排到这个页宽（mm，配 `target: 'page'` + `canvas: 'fit'`）：投稿核对「排到 121 mm」用；没给 = 当前页宽 */
  pageW?: number
  /** 多图排版助手的意图（ADR 0235；面板用画布对象 id）：随请求发，后端核对 */
  intent?: NonNullable<QuickLayoutRequest['intent']>
  /** commit 之后回调（多图排版助手拿版面事实用） */
  onLanded?: (res: Extract<QuickLayoutResponse, { ok: true }>) => void
}

/** 只用来跳过肯定没有编号的图。完整性、实际位置、是否是数据标注均由后端用真实渲染核对。 */
function mayHavePanelLetter(value: unknown): boolean {
  const text = String(value).trim()
  return /^\(?[a-z]\)?\.?$/i.test(text) || /^\([a-z]\)[ \t]+\S/i.test(text) || /^\$\\mathbf\{[a-zA-Z]\}\$$/.test(text)
}

/** 固定的图可能自带 (a)(b)，带上文件与改动让后端读。 */
function letterSource(p: PanelObject): { id?: string; patches?: unknown[] } {
  if (!p.fileId || !p.script || p.fileKind === 'raster') return {}
  const known = exactPanelManifest(useRenderStore.getState(), p)
  if (known && !known.elements.some((e) => e.editable?.some((f) => f.prop === 'text' && mayHavePanelLetter(f.value)))) return {}
  return { id: p.fileId, patches: p.overrides }
}

function pageLetters(objects: CanvasObject[]) {
  return objects
    .filter((o): o is TextObject => o.type === 'text' && !o.hidden && isSubLabel(o))
    .map((o) => ({ text: o.text.trim(), x: o.x, y: o.y }))
}

/** 一次请求出发时记下的东西：请求体与「回来后还是不是那一份」的判据。格子版面板与直接排版共用 */
export interface PreparedPlan {
  run: PlanRun
  body: QuickLayoutRequest
  involved: PanelObject[]
  solvable: PanelObject[]
  fixed: PanelObject[]
  ctx: OpContext
  profileLabel: string
  sentKeys: Set<string>
  isMoved: () => boolean
  /** 把共享 worker 按这几张图**此刻**的列表重放（只在同一份载入的文档里做） */
  replay: (ids: Iterable<string>) => void
}

/** 能发请求就给出 `PreparedPlan`；不能（已说过话）给结局 */
export function preparePlan(run: PlanRun): PreparedPlan | QuickLayoutOutcome {
  const { involved, target, gapMm, columns, canvas: canvasMode, fixSpec } = run
  const start = useDocumentStore.getState()
  const docAtStart = start.doc
  const ctx = run.ctx ?? contextNow()
  if (!sameContext(ctx)) return 'stale'

  const free = unlocked(involved)
  const eligible = run.eligible ?? resizable
  const solvable = involved.filter((p) => free.has(p.id) && eligible(p))
  // 只有一张可排的图也发：后端渲出 B0 后区分单主轴与组图（ADR 0199 §十二）
  if (solvable.length < 1) {
    say(note('quickLayoutNoAxes'), 'info')
    return 'too_few'
  }
  if (engineTransport()) {
    // 内嵌画布 / playground 里没有后端事务：不发请求，图一个字没动
    say(note('quickLayoutFailed'), 'info')
    return 'failed'
  }
  const solvableIds = new Set(solvable.map((p) => p.id))
  const fixed = involved.filter((p) => !solvableIds.has(p.id))
  // 组里一段普通文字被锁定，也会让未改动的图变成固定图。位置和覆盖相同仍须复核。
  const eligibilityChanged = () => {
    const movable = unlocked(involved)
    return involved.some((p) => solvableIds.has(p.id) !== (movable.has(p.id) && eligible(p)))
  }

  // 只排选中的几张时，没选中的图原地不动：也要避开，不许盖住
  const involvedIds = new Set(involved.map((p) => p.id))
  const bystandersIn = (objects: CanvasObject[]) =>
    objects.filter((o): o is PanelObject => o.type === 'panel' && !o.hidden && !involvedIds.has(o.id))
  const obstacles = [...fixed, ...bystandersIn(docAtStart.objects)].map((p) => ({
    key: p.id, box: boxOf(p), ...letterSource(p),
  }))
  const checkedLetters = new Set(obstacles.filter((f) => f.id).map((f) => f.key))
  const pageLabels = pageLetters(docAtStart.objects)
  const labelsAtStart = same(pageLabels)

  // B0：整个对象（含覆盖与摆放）。回来按它比
  const b0 = new Map(involved.map((p) => [p.id, sameObject(p)]))
  // 参与占号的固定图还要比发出去的改动。已知未带序号时只关心换图和文字变动，
  // 改无关样式、调换层次不应拦截。按发出时读了哪些图比较，避免渲染缓存更新误报。
  const bystandersKey = (objects: CanvasObject[]) =>
    same(bystandersIn(objects).sort((a, b) => (a.id < b.id ? -1 : 1)).map((p) => [
      p.id, boxOf(p), p.fileId, p.fileKind, p.script,
      checkedLetters.has(p.id) ? p.overrides : p.overrides.filter((o) => o.prop === 'text' || o.prop === 'visible'),
    ]))
  const bystandersAtStart = bystandersKey(docAtStart.objects)
  const pageAtStart = same(docAtStart.page)
  const specAtStart = same(currentSpec())
  const profile = currentSpec()

  const body: QuickLayoutRequest = {
    panels: solvable.map((p) => {
      const rigid = !!run.rigid?.(p)
      return {
        key: p.id, id: p.fileId, patches: p.overrides, box: rigid ? boxOf(p) : fullBoxOf(p),
        ...(p.layoutAspects?.length ? { layout_aspects: p.layoutAspects } : {}),
        // `view`：宿主据此算最小字宽度和绘图区比例
        ...(rigid ? { rigid: true, view: { rotation: panelRotation(p), crop: p.crop ?? null } } : {}),
      }
    }),
    fixed: obstacles,
    page_labels: pageLabels,
    page: { w: run.pageW ?? docAtStart.page.w, h: docAtStart.page.h, margin: docAtStart.page.margin ?? 0 },
    target,
    gap_mm: gapMm,
    profile,
    label_pt: canvasTextDefaults().sizePt,
    fix_spec: fixSpec,
    ...(fixSpec && run.matchAxisText && solvable.length > 1 ? { match_axis_text: true } : {}),
    columns,
    canvas: canvasMode,
    ...(run.ratios ? { ratios: run.ratios } : {}),
    ...(run.intent ? { intent: run.intent } : {}),
  }

  const sentKeys = new Set(body.panels.map((p) => p.key))
  const replay = (ids: Iterable<string>) => {
    const now = useDocumentStore.getState()
    if (now.loadSeq !== ctx.loadSeq || now.documentId !== ctx.documentId) return
    for (const id of ids) {
      const p = now.doc.objects.find((o) => o.id === id)
      if (p?.type === 'panel' && p.fileKind !== 'raster') requestRender(p, true)
    }
  }
  const isMoved = (): boolean => {
    const cur = useDocumentStore.getState()
    return (
      cur.loadSeq !== ctx.loadSeq ||
      cur.documentId !== ctx.documentId ||
      cur.activeCanvasId !== ctx.canvasId ||
      // 别的手势的事务开着：commit 会把整个排版并进那条事务（取消拖动就连排版一起丢），这次结果作废
      cur.txn != null ||
      same(cur.doc.page) !== pageAtStart ||
      same(currentSpec()) !== specAtStart ||
      same(pageLetters(cur.doc.objects)) !== labelsAtStart ||
      bystandersKey(cur.doc.objects) !== bystandersAtStart ||
      [...b0].some(([id, before]) => {
        const o = cur.doc.objects.find((x) => x.id === id)
        return !o || sameObject(o) !== before
      }) ||
      eligibilityChanged()
    )
  }
  return { run, body, involved, solvable, fixed, ctx, profileLabel: profile.label, sentKeys, isMoved, replay }
}

/** 回来之后：这次用到的每一样输入都还是出发时那一份，才写（一次 commit） */
export function landPlan(prepared: PreparedPlan, res: QuickLayoutResponse): QuickLayoutOutcome {
  const { run, involved, solvable, fixed, ctx, sentKeys, isMoved, replay } = prepared
  const canvasMode = run.canvas
  if (!res.ok) {
    if (res.replay_required) replay(sentKeys)
    if (res.code === 'not_licensed') {
      // 置灰只是画法；这里只悄悄刷新授权状态，不多说一句
      void useLicenseStore.getState().load()
      return 'not_licensed'
    }
    // 操作按钮只能回到发请求的那张画布，即便新画布上正好也有同名对象。
    if (!sameContext(ctx)) return 'stale'
    sayFailure(res, run, solvable, isMoved)
    return res.code === 'too_few' ? 'too_few' : 'failed'
  }

  // 返回里出现没发过的图 = 方案不合规，整份作废（不做部分应用）
  if (res.panels.some((p) => !sentKeys.has(p.key)) || res.labels.some((l) => !sentKeys.has(l.key))) {
    replay(sentKeys)
    say(note('quickLayoutFailed'), 'info')
    return 'failed'
  }

  if (isMoved()) {
    replay(sentKeys)
    say(note('quickLayoutStale'), 'info')
    return 'stale'
  }

  // 页面上落的是可见框（被裁剪的图 = 整图框按 crop 取一块）；网格记忆 / 跟手层也都按页面上的框记
  // 整块参排的图回来的就是页面上的框，不再按 crop 换算
  const rigidKeys = new Set(res.panels.filter((p) => p.rigid).map((p) => p.key))
  const cropOf = new Map(involved.filter((p) => !rigidKeys.has(p.id)).map((p) => [p.id, p.crop] as const))
  const shown = (key: string, b: Box): Box => visibleBox(cropOf.get(key), [...b] as Box)
  const memo = memoOf(res, sentKeys, run, canvasMode, fixed, shown)
  const okRes = res
  /** 写文档（一次 commit）+ 重渲染 + 胶囊。直接落地与「应用」共用这一处 */
  const land = (): QuickLayoutOutcome => {
    if (run.announce && landsUnchanged(useDocumentStore.getState().doc, okRes, memo)) {
      // 已经整齐：不写文档、不留历史与检查点；worker 停在候选上，重放回原来那份
      replay(sentKeys)
      const advice = sizeAdvice(okRes)
      say(note('quickLayoutUnchanged'), 'info', { subline: advice ? literal(advice) : undefined, action: smallFigureAction(okRes) })
      return 'unchanged'
    }
    // 排版时间线的自动检查点（ADR 0101 / 0199 §七）：快照同步取，落地之前；没排成、没改动就不留。失败不打扰
    if (run.checkpoint) void takeCheckpoint({ auto: true }).catch(() => undefined)
    commitPlan(okRes, run.label, memo)
    run.onLanded?.(okRes)
    run.observer?.onCommitted(Object.fromEntries(okRes.panels.map((p) => [p.key, shown(p.key, p.box)])))
    // 重渲染：返回的每张图；后端说热态不干净时，其余发出去的也按全量列表重放一次
    const rendered = new Set(okRes.panels.map((p) => p.key))
    const after = useDocumentStore.getState()
    for (const id of okRes.replay_required ? sentKeys : rendered) {
      const p = after.doc.objects.find((o) => o.id === id)
      // 位图只移动和缩放，没有可重渲染的脚本
      if (p?.type === 'panel' && p.fileKind !== 'raster') requestRender(p, true)
    }
    return finishApplied(okRes, run, prepared.profileLabel)
  }
  return land()
}

/** 发请求、回来核对、一次 commit：一键排版与拖分隔线重排共用这一处 */
async function runPlan(run: PlanRun): Promise<QuickLayoutOutcome> {
  const prepared = preparePlan(run)
  if (typeof prepared === 'string') return prepared

  useQuickLayoutStore.setState({ busy: true })
  try {
    let res: QuickLayoutResponse | null = null
    try {
      res = await quickLayoutPlan(prepared.body)
    } catch {
      res = null // 不知道：服务端可能已通过、worker 停在候选上，下面一律重放
    }
    if (!res) {
      prepared.replay(prepared.sentKeys)
      say(note('quickLayoutFailed'), 'info')
      return 'failed'
    }
    return landPlan(prepared, res)
  } finally {
    useQuickLayoutStore.setState({ busy: false, preview: null, live: null, drag: null })
  }
}

/** 点名时文件名最多这么多字（中间省略，保头保尾） */
const NAME_CHARS = 24

/** 只建议尚未试过的下一档栏宽。明确指定的投稿宽度、助手或分隔线请求都不改目标。 */
function nextLayoutWidth(run: PlanRun, pageWidth: number): number | undefined {
  if (run.pageW != null || run.intent || run.ratios || run.onLanded) return
  if (run.target !== 'single' && run.target !== 'page') return
  const profile = currentSpec()
  const widths = pageColumnsOf(profile).map((c) => c.w).sort((a, b) => a - b)
  // 与引擎 target_width 一致：单栏优先读规范的 single，缺省时取最窄的有效栏位。
  const single = profile.widths_mm?.single
  const current = run.target === 'page' ? pageWidth
    : typeof single === 'number' && Number.isFinite(single) && single > 0 ? single : widths[0]
  return widths.find((w) => w > current + 0.1)
}

/**
 * 没排成：一句话说清原因，能替用户走下一步的带一个按钮（不许无声失败、也不许只说「再试一次」）。
 * 固定画布放不下时允许按内容重排，已按内容排时允许试下一档宽度。都由用户点击才发请求。
 * 点得出是哪张图的 → 「查看该图」选中它（属性栏里有修复入口）。
 */
export function sayFailure(
  res: Extract<QuickLayoutResponse, { ok: false }>,
  run: PlanRun,
  solvable: PanelObject[],
  isMoved: () => boolean,
): void {
  const doc = useDocumentStore.getState().doc
  // 固定的位图也可能在选择里。只有一张图送去排版时，图内验收失败即能指回它。
  const single = solvable.length === 1 && (res.code === 'figure_obstacle' || res.code === 'not_converged')
  const refs = res.refs?.length ? res.refs : single ? [solvable[0].id] : []
  const culprit = refs.map((id) => doc.objects.find((o) => o.id === id))
    .find((o): o is PanelObject => o?.type === 'panel' && solvable.some((p) => p.id === o.id && p.fileId === o.fileId))
  const name = culprit ? ellipsizeName(culprit.fileId.split('/').pop() ?? culprit.fileId, (t) => t.length, NAME_CHARS) : ''
  const at = contextNow()
  const show = culprit && showFigureAction(culprit)
  // 画布已经随内容调整时，不再建议「让画布随内容调整」
  const tooSmall = run.canvas === 'fit' ? 'quickLayoutPageTooSmallFit' : 'quickLayoutPageTooSmall'
  if (res.code === 'page_too_small' && run.announce && !isMoved()) {
    const width = run.canvas === 'fit' ? nextLayoutWidth(run, doc.page.w) : undefined
    if (run.canvas === 'fit' && width == null) return say(note(tooSmall), 'info', { action: show })
    const refit: StatusAction = {
      label: width == null ? note('quickLayoutRefit') : note('quickLayoutTryWidth', { width }),
      run: () => {
        if (isMoved() || useQuickLayoutStore.getState().busy) return
        const ids = new Set(run.involved.map((p) => p.id))
        const involved = useDocumentStore.getState().doc.objects.filter((o): o is PanelObject => o.type === 'panel' && ids.has(o.id))
        const next: PlanRun = { ...run, involved, canvas: 'fit', ctx: at }
        if (width != null) {
          next.target = 'page'
          next.pageW = width
        }
        void runPlan(next)
      },
    }
    return say(note(tooSmall), 'info', { action: refit })
  }
  if (culprit && res.code === 'render_failed') return say(note('quickLayoutRenderFailed', { name }), 'info', { action: show })
  if (culprit && res.code === 'not_converged' && res.why === 'legend_overlap')
    return say(note('quickLayoutLegendOverlap', { name }), 'info', { action: show })
  if (culprit && res.code === 'not_converged' && single) return say(note('quickLayoutFigureCrowded', { name }), 'info', { action: show })
  if (culprit && res.code === 'not_converged') return say(note('quickLayoutCrowded', { name }), 'info', { action: show })
  if (res.code === 'figure_obstacle') return say(note('quickLayoutFigureObstacle'), 'info', { action: show })
  const key =
    res.code === 'too_few' && res.why === 'no_axes'
      ? 'quickLayoutNoAxes'
      : res.code === 'too_few'
      ? 'quickLayoutTooFew'
      : res.code === 'page_too_small'
        ? tooSmall
        : res.code === 'pro_outdated'
          ? 'quickLayoutProOutdated'
          : res.code === 'unavailable'
            ? 'quickLayoutUnavailable'
            : 'quickLayoutFailed'
  say(note(key, { pro: PRO_NAME }), 'info')
}

/** 落地之后的收尾：活动信号、「已排好 · 撤销」胶囊（拖分隔线静默）。*/
function finishApplied(
  res: Extract<QuickLayoutResponse, { ok: true }>,
  run: PlanRun,
  specName: string,
): QuickLayoutOutcome {
  emitActivity({ kind: run.announce ? 'quick_layout.applied' : 'quick_layout.ratios_applied' })
  if (!run.announce) return 'applied'
  // 「撤销」只在同一文档 / 画布、且栈顶还是这一条历史时撤；之后又改了别的，撤的就是别的了，只收胶囊
  const entry = useDocumentStore.getState().past.at(-1)
  const doneCtx = contextNow()
  const undo: StatusAction = {
    label: note('quickLayoutUndo'),
    run: () => {
      const cur = useDocumentStore.getState()
      if (sameContext(doneCtx) && entry && cur.past.at(-1) === entry) undoRunner?.()
      // 只收自己这一条（旁边留着的那条由通知轨收）：`setStatus(null)` 会连别的错误一起清掉
      else if (useUiStore.getState().statusAction === undo) useUiStore.getState().dismissStatus('main')
    },
  }
  say(note('quickLayoutDone'), 'done', { subline: noteLine(res, specName), dismissMs: DONE_DISMISS_MS, action: undo, secondaryAction: smallFigureAction(res) })
  return 'applied'
}

/** 网格记忆：后端回了网格、且格子里的图都是发出去的才记；否则这一轮不留记忆（旧的也清掉） */
function memoOf(
  res: Extract<QuickLayoutResponse, { ok: true }>,
  sentKeys: Set<string>,
  run: PlanRun,
  canvas: QuickLayoutCanvasMode,
  fixed: PanelObject[],
  shown: (key: string, b: Box) => Box,
): QuickLayoutMemo | undefined {
  const g = res.grid
  if (!g) return undefined
  // 主图跨格的网格：分隔线与「拖分隔线重排」还不认跨格（格子不是一图一格），不留网格记忆——这一轮结果照常落，只是没有分隔线
  if (g.spans && Object.keys(g.spans).length) return undefined
  const ids = Object.keys(g.cells)
  if (!ids.length || ids.some((id) => !sentKeys.has(id))) return undefined
  const boxes: QuickLayoutMemo['boxes'] = {}
  for (const p of res.panels) if (g.cells[p.key]) boxes[p.key] = shown(p.key, p.box)
  if (ids.some((id) => !boxes[id])) return undefined
  return {
    rows: g.rows,
    cols: g.cols,
    cells: Object.fromEntries(ids.map((id) => [id, [g.cells[id][0], g.cells[id][1]] as [number, number]])),
    colRatios: [...g.col_ratios],
    rowRatios: [...g.row_ratios],
    boxes,
    target: run.target === 'auto' ? 'double' : run.target, // 有网格的都是多图：自动就是双栏
    gapMm: run.gapMm,
    canvas,
    fixSpec: run.memoFixSpec,
    ...(fixed.length ? { fixedIds: fixed.map((p) => p.id) } : {}),
  }
}

/**
 * 一次 commit：每张返回的图换上最终的全量覆盖并落到新摆放，再追加标签（顺序 = 返回的 labels 顺序，(a)(b)…）。
 *
 * 图幅变了时，渲染回来 `useEngineSync` 会按「新图幅 / 旧原生图幅」把页面尺寸再乘一遍（缩放比不变，
 * `syncPanelNativeSize`）。所以这里先把 w / h 摆成「乘完正好是 box」的值——与 `setFigureFrameScaled` 同一个办法；
 * 求解器给的 box 与图幅等大（缩放 = 1），渲染一回来页面上的框就是 box。
 */
function commitPlan(
  res: Extract<QuickLayoutResponse, { ok: true }>,
  label: 'quickLayout' | 'quickLayoutRatios',
  memo: QuickLayoutMemo | undefined,
): void {
  useDocumentStore.getState().commit(hist(label), (d) => applyPlanToDoc(d, res, memo))
}

/**
 * 后端「只算不写」的一张图的结果落进文档草稿：全量覆盖 + 整图框（mm）。一键排版与投稿核对（ADR 0216）共用这一处，
 * 写法与手改一致：改过的那几条从「样式写的」登记里注销（ADR 0081 §十三），页面上落可见框（被裁剪的图按 crop 取一块）。
 */
export function landPanelResult(
  d: FigureDocument,
  obj: PanelObject,
  patches: readonly PanelOverride[],
  box: readonly [number, number, number, number],
): void {
  const next: PanelOverride[] = patches.map((x) => ({ ...x }))
  // 这次改过 / 删掉的那几条从「样式写的」登记里注销（ADR 0081 §十三）：与手改一致，脚本重跑不让位
  const eff = (list: PanelOverride[], x: PanelOverride) => effectiveOverride(list, x.gid, x.prop)
  const written = [...obj.overrides, ...next].filter((x) => {
    const a = eff(obj.overrides, x)
    const b = eff(next, x)
    return !a || !b || JSON.stringify(a.value) !== JSON.stringify(b.value)
  })
  obj.overrides = next
  releaseOwned(d, obj, written)
  const [x, y, w, h] = visibleBox(obj.crop, [...box] as Box)
  const fullW = obj.crop ? w / obj.crop.w : w
  const fullH = obj.crop ? h / obj.crop.h : h
  const size = effectiveOverride(next, 'figure', 'size_mm')?.value
  const [sw, sh] = Array.isArray(size) ? (size as unknown[]) : []
  obj.x = x
  obj.y = y
  if (obj.nativeW > 0 && obj.nativeH > 0 && typeof sw === 'number' && typeof sh === 'number' && sw > 0 && sh > 0) {
    // 整图在页面上按 nativeW / sw 缩放，可见框 = 它乘 crop 比例（crop 不动，渲染回来的 native 同步不改比例）
    obj.w = ((fullW * obj.nativeW) / sw) * (obj.crop?.w ?? 1)
    obj.h = ((fullH * obj.nativeH) / sh) * (obj.crop?.h ?? 1)
  } else {
    obj.w = w
    obj.h = h
  }
}

/** 「看不出差别」的上限（mm），与后端 `quicklayout.SAME_MM` 同一个数 */
const SAME_MM = 0.3

/** 这份方案落下去，画布与现在看不出差别：图里面没变（后端说的）、摆放 / 页面 / 序号也都在 0.3 mm 以内 */
export function landsUnchanged(
  doc: FigureDocument,
  res: Extract<QuickLayoutResponse, { ok: true }>,
  memo: QuickLayoutMemo | undefined,
): boolean {
  if (res.unchanged !== true) return false
  const near = (a: number, b: number) => Math.abs(a - b) <= SAME_MM
  for (const p of res.panels) {
    const o = doc.objects.find((x) => x.id === p.key)
    if (o?.type !== 'panel' || !(p.rigid ? boxOf(o) : fullBoxOf(o)).every((v, i) => near(v, p.box[i]))) return false
  }
  const after = structuredClone(doc)
  applyPlanToDoc(after, res, memo)
  if (!near(after.page.w, doc.page.w) || !near(after.page.h, doc.page.h)) return false
  const letters = (d: FigureDocument) => d.objects.filter((o): o is TextObject => o.type === 'text' && isSubLabel(o))
  const was = letters(doc)
  const now = letters(after)
  return was.length === now.length && now.every((n) => was.some((w) => w.text === n.text && near(w.x, n.x) && near(w.y, n.y)))
}

/** 把排版方案写进一份文档草稿（真提交与「应用之后」的预览拷贝共用这一个改写，不会各算各的） */
export function applyPlanToDoc(
  d: FigureDocument,
  res: Extract<QuickLayoutResponse, { ok: true }>,
  memo: QuickLayoutMemo | undefined,
): void {
  // 旧的子图标签（「(a)」这类，与样式系统同一判据 `isSubLabel`）落在**这次真拿到新标签的那几张图**
  // 原来的范围里（被裁剪的图按整图框，求解器的标签相对整图摆；外扩 `SUB_LABEL_CLEAR_MM`，与「序号」按钮同一个判据）的，换成这次算好位置的新标签：重复点不叠标签，手加的 (a)(b) 也跟着落到对的地方。
  // 固定的图（位图 / 旋转…）后端不回标签，它的旧标签原样留着
  const labelled = new Set(res.labels.map((l) => l.key))
  const before = d.objects
    .filter((o): o is PanelObject => o.type === 'panel' && labelled.has(o.id))
    .map((o) => (res.panels.some((p) => p.key === o.id && p.rigid) ? boxOf(o) : fullBoxOf(o)))
  // 落在没参与排版的图里的序号是那张图的，不因为挨得近就换掉
  const placed = new Set(res.panels.map((p) => p.key))
  const others = d.objects.filter((o): o is PanelObject => o.type === 'panel' && !o.hidden && !placed.has(o.id)).map(boxOf)
  const within = (x: number, y: number, boxes: number[][]) =>
    boxes.some(([bx, by, bw, bh]) => x >= bx && x <= bx + bw && y >= by && y <= by + bh)
  const near = (x: number, y: number) =>
    !(within(x, y, others) && !within(x, y, before)) &&
    before.some(([bx, by, bw, bh]) => nearPanelBox(x, y, { x: bx, y: by, w: bw, h: bh }))
  d.objects = d.objects.filter((o) => !(o.type === 'text' && isSubLabel(o) && near(o.x, o.y)))
  // 参与排版的图离开它们原来的布局组：否则尺寸一变，自动重排（`startLayoutAutoReflow`）120 ms 后
  // 会按旧组的排布把方案盖掉。与「取消成组」同写法：成员少于 2 个的布局组连同约束一起移除；同一次 commit，⌘Z 一并回去
  const moving = new Set(res.panels.map((p) => p.key))
  const gids = new Set<string>()
  for (const o of d.objects) {
    if (moving.has(o.id) && o.groupId && d.layoutGroups?.some((g) => g.id === o.groupId)) {
      gids.add(o.groupId)
      o.groupId = undefined
    }
  }
  if (gids.size && d.layoutGroups) {
    const dead = new Set(
      d.layoutGroups.filter((g) => gids.has(g.id) && d.objects.filter((o) => o.groupId === g.id).length < 2).map((g) => g.id),
    )
    for (const o of d.objects) if (o.groupId && dead.has(o.groupId)) o.groupId = undefined
    d.layoutGroups = d.layoutGroups.filter((g) => !dead.has(g.id))
    if (!d.layoutGroups.length) delete d.layoutGroups
  }
  for (const p of res.panels) {
    const obj = d.objects.find((o) => o.id === p.key)
    if (obj?.type !== 'panel') continue
    if (p.rigid) {
      // 只挪位置、等比缩放：改动、旋转、翻转、裁剪都不动
      ;[obj.x, obj.y, obj.w, obj.h] = p.box
      continue
    }
    landPanelResult(d, obj, p.patches, p.box)
    // 排版替这张图放开过比例的轴（格子版才回）：整份覆盖写回，空 = 去掉
    if (p.layout_aspects?.length) obj.layoutAspects = [...p.layout_aspects]
    else if (p.layout_aspects) delete obj.layoutAspects
  }
  // 预演传普通文档，提交传 Immer 草稿。合并期刊要求时要克隆规范快照，不能传代理。
  const binding = d.profile && isDraft(d.profile) ? current(d.profile) : d.profile
  res.labels.forEach((l, i) => {
    d.objects.push(makeSubLabel(l.index ?? i, l.x, l.y, binding))
  })
  // 页面跟着内容收紧（同一条历史，⌘Z 一次撤回）
  // 注意：这里**不**置 `page.userSized`——那是「用户自己定过画布大小」的记号，排版自己写的不算
  // 没参与排版的对象（只排选中一部分时的别的图 / 标注 / 形状，固定的图）原地不动：页面至少要包得住它们，
  // 否则导出按页面裁掉原来看得见的内容（页边口径与请求里发的 margin 一致）
  const margin = d.page.margin ?? 0
  let needW = res.page.w
  let needH = res.page.h
  for (const o of d.objects) {
    if (moving.has(o.id) || o.hidden) continue
    needW = Math.max(needW, o.x + o.w + margin)
    needH = Math.max(needH, o.y + o.h + margin)
  }
  d.page.w = needW
  d.page.h = needH
  // 网格记忆与排版同一次提交（⌘Z 一起回去）；这一轮没有网格 = 旧的也不再作数
  if (memo) d.quickLayout = memo
  else delete d.quickLayout
}
