/**
 * 预览平面（transient preview）——与文档 / 历史平面严格分离的那一半。
 *
 * 分工（数据流唯一出处，改这里之前先读 docs 的 Phase F 一节与 CLAUDE.md）：
 *
 *   pointerdown  → beginPreview()：记下这一版 SVG 的身份与被碰元素的**原始**
 *                  transform / style，什么都还没改
 *   pointermove  → previewTransform / previewStyle：只动 DOM，rAF 合并成一帧。
 *                  **不 commit、不进历史、不发后端**
 *   pointerup    → commitPreview()：把最后一帧的值交给调用方写正式 override
 *                  （documentStore.commit → 一条历史），预览**继续挂着**
 *   权威 SVG 回来 → reattachPreview() 发现渲染键已变 → 预览连同旧 DOM 一起消失
 *   pointercancel→ cancelPreview()：DOM 还原，不写 override、不进历史、不渲染
 *
 * 两条纪律：
 *
 * 1. **临时 transform 永远从 base 现算，不做字符串累加。**
 *    旧实现直接 `setAttribute('transform', 'translate(…)')`，把 matplotlib
 *    自己的 transform 整个盖掉——`<image>` 的 `scale(1 -1) translate(…)` 就是
 *    这么被抹掉的（位图预览会上下翻）。现在写的是 `translate(…) <原始>`：
 *    平移发生在父坐标系里，原始变换原样保留。
 *
 * 2. **预览状态挂在「面板 + 这一版 SVG」上，不挂在 session 上。**
 *    连着拖两个元素时，第二次 begin 不能把第一次的预览位移当成 base
 *    （那会双倍位移，而且第一个元素的预览会在权威渲染回来之前弹回去）。
 */
import { useSyncExternalStore } from 'react'
import { perfSpan } from '@/perf/core'
import {
  adapterFor,
  applyStyleEditInto,
  type MarkerFollows,
  canStyleEditApply,
  restoreStyleEdits,
  type StyleEdit,
} from '@/lib/svgStyle'
import { svgPreviewCoordinates } from '@/lib/svgPreviewCoordinates'
import { findSvgElementById, svgPreviewTargets } from '@/lib/svgPreviewTargets'
import {
  newTiming,
  traceAuthority,
  traceCommit,
  traceFrame,
  type PreviewTiming,
} from '@/lib/previewTrace'
import { panelHash, previewHash, recordDiagnosticEvent, variantHash, variantHashOrNull } from '@/diagnostics'

/**
 * 历史粒度。
 *   gesture ：一次连续拖动 / scrub / 输入会话 = 一条历史（默认）
 *   granular：每个有语义的控件变化各进一条历史，后端渲染仍可延迟到操作结束
 * 两种模式下**都必须经过 documentStore.commit**，区别只在事务边界。
 */
export type HistoryMode = 'gesture' | 'granular'

/**
 * 全局默认历史粒度。默认 gesture——一次拖动几百个 pointermove 各压一条撤销，
 * 撤销栈直接不可用。granular 留给「每个控件变化都要能单独撤销」的场合：
 * 它**只改事务边界，不改渲染策略**，后端渲染照样推迟到手势结束。
 * 目前没有界面开关（也不该有一个随手能拨错的开关），走这两个函数设置。
 */
let historyMode: HistoryMode = 'gesture'

export const getHistoryMode = (): HistoryMode => historyMode
export const setHistoryMode = (m: HistoryMode): void => {
  historyMode = m
}

export interface PreviewPatch {
  gid: string
  prop: string
  value: unknown
}

/** 挂在某个面板的**某一版 SVG** 上的预览；SVG 一换整份作废 */
interface PanelPreview {
  panelId: string
  renderKey: string
  explicitFills?: ReadonlySet<string>
  /** DOM 比单次手势活得久。每个已提交的属性只保留最后一份依据，失败或交班后仍能撤销。 */
  backing: Map<string, string>
  /** 实际目标 ID → 这一版 SVG 里它原本的 transform（语义 gid 可有多个目标） */
  baseTransforms: Map<string, string | null>
  /**
   * gid → 采 base 时那个 DOM 节点本身。reattach 靠它分辨「React 真的重插了
   * SVG」还是「只是又渲染了一遍 React 组件」——认错的代价是重新采 base 时
   * 把**已经挪过的位置**当成原位，位移翻倍且再也还原不回去。
   */
  baseNodes: Map<string, Element>
  /** 语义 gid 的目标快照；不把实际目标再登记成一份预览意图。 */
  transformTargets: Map<string, Element[]>
  styleTargets: Map<string, Element[]>
  /** gid → 当前预览位移（figure 分数、y 向下） */
  transforms: Map<string, [number, number]>
  /** gid → 当前预览缩放（倍数 + figure 分数的不动点）；只有图例整体缩放写它 */
  scales: Map<string, PreviewScale>
  /** 样式改动的可逆账本（每个元素只记最早那次的整条 style 原文） */
  edits: StyleEdit[]
  /** 与 edits 同步维护的元素集合，跨帧 O(1) 去重，避免高密度节点上的 O(N^2) 合并 */
  editedEls: Set<Element>
  /** `gid|prop` → 当前预览值，供重新挂载时重放 */
  styles: Map<string, PreviewPatch & { role: string; markers?: MarkerFollows }>
  /**
   * gid → 覆盖层上的预览线（figure 分数、y 向下）：拖形状时只有一端跟随的箭头
   * 形状变了、SVG 平移会骗人，改画一条虚线。它是**预览平面的一部分**，与这一版
   * SVG 同生共死——松手后留着，直到权威渲染换上来（或取消 / 被顶掉时还原）才消失；
   * 挂在交互状态上的话 `end()` 一收它就没了，慢图上旧箭头会先露出来。
   */
  lines: Map<string, { a: [number, number]; b: [number, number] }>
  sizeMm: readonly number[] | undefined
}

export interface PreviewSession {
  id: number
  panelId: string
  /** 建立 session 那一刻画布上挂的是哪一版渲染 */
  baseRenderKey: string
  baseRev: number
  historyMode: HistoryMode
  startedAt: number
  commitStartedAt: number | null
  /** 已提交、等着权威渲染追上来的那组正式 patch */
  pendingCommit: PreviewPatch[] | null
  /** 只有这个键的权威渲染回来才算「追上了」 */
  awaitKey: string | null
  cancelled: boolean
  /** 已经收尾（提交完成或已取消）；留着只是为了让 reattach 认领 */
  settled: boolean
  /** 精确几何起手的单元素平移，用于识别同步期间继续拖的是同一对象。 */
  move: { gid: string; role: string; dragProp: string; identity: unknown } | null
  timing: PreviewTiming
}

let session: PreviewSession | null = null
let seq = 0
const panels = new Map<string, PanelPreview>()

/* -------------------------------------------------------------------------- */
/*  DOM 查找                                                                   */
/* -------------------------------------------------------------------------- */

/** 面板的内联 SVG。**一切 DOM 操作都必须先经过它**：预览绝不能越界到别的面板 */
export function findPanelSvg(panelId: string): SVGSVGElement | null {
  if (typeof document === 'undefined') return null
  const wrap = document.querySelector(`[data-element-svg="${cssEscape(panelId)}"]`)
  return wrap?.querySelector('svg') ?? null
}

/**
 * gid 对应的节点。**查不到不是异常**：manifest 的伪元素（误差棒 / 柱形系列 /
 * 刻度组）在 SVG 里根本没有 gid，`<image>` 的 gid 也不在 `<g>` 上——
 * 调用方据此回退到覆盖层预览 + 后端渲染，绝不抛错。
 */
export function findGidNode(svg: SVGSVGElement | null, gid: string): Element | null {
  return findSvgElementById(svg, gid)
}

function cssEscape(v: string): string {
  return typeof CSS !== 'undefined' && CSS.escape ? CSS.escape(v) : v.replace(/["\\]/g, '\\$&')
}

/* -------------------------------------------------------------------------- */
/*  session 生命周期                                                           */
/* -------------------------------------------------------------------------- */

export interface BeginOptions {
  panelId: string
  /** 现在画布上挂着的那一版渲染的键（renderKeyOf 或 latest 的退路） */
  renderKey: string
  rev?: number
  historyMode?: HistoryMode
  /** manifest 的 size_mm，linewidth 的 pt→user unit 换算要用 */
  sizeMm?: readonly number[]
  /** 单根柱的显式填充在后端优先于组色。 */
  explicitFills?: ReadonlySet<string>
}

export function beginPreview(opts: BeginOptions): number {
  // 上一轮还挂着（提交完还没等到权威渲染）：只是**交班**，绝不还原 DOM——
  // 还原等于让刚拖完的元素在权威渲染回来之前先弹回原位
  if (session && !session.settled) retire(session)

  const panel = panelStateFor(opts.panelId, opts.renderKey, opts.sizeMm)
  panel.sizeMm = opts.sizeMm ?? panel.sizeMm
  panel.explicitFills = opts.explicitFills

  session = {
    id: ++seq,
    panelId: opts.panelId,
    baseRenderKey: opts.renderKey,
    baseRev: opts.rev ?? 0,
    historyMode: opts.historyMode ?? historyMode,
    startedAt: performance?.now?.() ?? Date.now(),
    commitStartedAt: null,
    pendingCommit: null,
    awaitKey: null,
    cancelled: false,
    settled: false,
    move: null,
    timing: newTiming(opts.panelId),
  }
  recordDiagnosticEvent({
    type: 'preview.begin',
    session: previewHash(session.id),
    panel: panelHash(session.panelId),
    render_variant: variantHash(session.baseRenderKey),
    history_mode: session.historyMode,
  })
  return session.id
}

function panelStateFor(
  panelId: string,
  renderKey: string,
  sizeMm?: readonly number[],
): PanelPreview {
  const cur = panels.get(panelId)
  // 这一版 SVG 已经换过了：旧账本对应的节点早就不在文档里，直接丢掉重开
  if (cur && cur.renderKey === renderKey) return cur
  if (cur) clearPendingFrame(panelId)
  const next: PanelPreview = {
    panelId,
    renderKey,
    backing: new Map(),
    baseTransforms: new Map(),
    baseNodes: new Map(),
    transformTargets: new Map(),
    styleTargets: new Map(),
    transforms: new Map(),
    scales: new Map(),
    edits: [],
    editedEls: new Set(),
    styles: new Map(),
    lines: new Map(),
    sizeMm,
  }
  panels.set(panelId, next)
  if (cur && (cur.lines.size || dirtyLinePanels.has(panelId))) bumpLines(panelId)
  return next
}

/** 交班：session 收尾但 DOM 上的预览留着（等权威渲染来换） */
function retire(s: PreviewSession): void {
  s.settled = true
  recordDiagnosticEvent({
    type: 'preview.retire',
    session: previewHash(s.id),
    panel: panelHash(s.panelId),
    // 提交过 = 正常交班；没提交就被顶掉 = 拖到一半又去拖别的
    reason: s.pendingCommit == null ? 'authority_swapped' : 'committed',
    duration_ms: Math.max(0, Math.round((performance?.now?.() ?? Date.now()) - s.startedAt)),
  })
  if (s.pendingCommit == null) {
    // 没提交就被顶掉的（拖到一半又去拖别的）：那份预览没有正式值撑腰，
    // 留在画布上就是「看得见但撤销不了」，必须还原
    restorePanel(s.panelId)
  }
}

/**
 * 取消：DOM 还原到 base，不写 override、不进历史、不触发渲染。
 * pointercancel / lostpointercapture / 没真的移动过 都走这条。
 */
export function cancelPreview(): void {
  if (!session) return
  session.cancelled = true
  session.settled = true
  recordDiagnosticEvent({
    type: 'preview.cancel',
    session: previewHash(session.id),
    panel: panelHash(session.panelId),
    reason: 'pointer_cancel',
    duration_ms: Math.max(0, Math.round((performance?.now?.() ?? Date.now()) - session.startedAt)),
  })
  restorePanel(session.panelId)
  session = null
}

/**
 * 提交：调用方已经（或即将）用这组 patch 写正式 override。
 * 预览**继续挂在 DOM 上**，直到 awaitKey 那一版权威 SVG 换上来。
 */
export function commitPreview(patches: PreviewPatch[], awaitKey: string | null): void {
  if (!session) return
  const panel = panels.get(session.panelId)
  for (const patch of patches) {
    panel?.backing.set(JSON.stringify([patch.gid, patch.prop]), patchId(patch))
  }
  session.pendingCommit = patches
  session.awaitKey = awaitKey
  session.commitStartedAt = performance?.now?.() ?? Date.now()
  traceCommit(session.timing)
  recordDiagnosticEvent({
    type: 'preview.commit',
    session: previewHash(session.id),
    panel: panelHash(session.panelId),
    render_variant: variantHash(session.baseRenderKey),
    await_variant: variantHashOrNull(awaitKey),
    patch_count: patches.length,
  })
}

/** 当前 session（只读，测试与调试用） */
export function previewSession(): Readonly<PreviewSession> | null {
  return session
}

export function markPreviewMove(move: NonNullable<PreviewSession['move']>): void {
  if (session && !session.settled) session.move = move
}

/** 某个面板当前挂着的预览位移（覆盖层跟随用） */
export function previewTransformOf(panelId: string, gid: string): [number, number] | null {
  return panels.get(panelId)?.transforms.get(gid) ?? null
}

/* ---- 覆盖层预览线（订阅式：OverlaySvg 要跟着重画）---- */
let linesVersion = 0
const dirtyLinePanels = new Set<string>()
const lineListeners = new Set<() => void>()

function bumpLines(panelId?: string): void {
  // 帧落地 / 全量 reset 消费所有 dirty；单面板收尾只消费它自己的。
  // A 等图时 B 可已排队移动：A 换图不能吞掉 B 在 DOM 写好之后的通知。
  if (panelId == null) dirtyLinePanels.clear()
  else dirtyLinePanels.delete(panelId)
  linesVersion++
  for (const fn of lineListeners) fn()
}

function clearPendingFrame(panelId: string): void {
  for (const [key, op] of pending) if (op.panelId === panelId) pending.delete(key)
}

/** 面板的预览账本整份作废（还原 / 权威换上来 / 版本换了）：连同预览线一起 */
function dropPanel(panelId: string): void {
  clearPendingFrame(panelId)
  // 最后一根线可能已排队删除，当前表虽空，上一帧覆盖层仍需立即撤下。
  const had = !!panels.get(panelId)?.lines.size || dirtyLinePanels.has(panelId)
  panels.delete(panelId)
  if (had) bumpLines(panelId)
}

const NO_LINES: ReadonlyMap<string, { a: [number, number]; b: [number, number] }> = new Map()

/** 某个面板当前挂着的预览线（没有就是一个共享的空表） */
export function previewLinesOf(
  panelId: string,
): ReadonlyMap<string, { a: [number, number]; b: [number, number] }> {
  return panels.get(panelId)?.lines ?? NO_LINES
}

const subscribeLines = (fn: () => void) => {
  lineListeners.add(fn)
  return () => {
    lineListeners.delete(fn)
  }
}

/** 覆盖层订阅：线变更每帧发布一次，整份作废即时发布 */
export function usePreviewLines(
  panelId: string,
): ReadonlyMap<string, { a: [number, number]; b: [number, number] }> {
  useSyncExternalStore(subscribeLines, () => linesVersion)
  return previewLinesOf(panelId)
}

/**
 * 此刻挂着预览线的面板（按预览账本，不按「图内编辑态是哪块面板」）。松手后、权威渲染
 * 回来之前用户点了别的对象，`elementPanelId` 被清掉，而这块面板上的预览账本还在——
 * 覆盖层必须照这张表画，不能跟着编辑态走。
 */
export function usePreviewLinePanels(): string[] {
  const v = useSyncExternalStore(subscribeLines, () => linesVersion)
  void v
  return [...panels].filter(([, p]) => p.lines.size).map(([id]) => id)
}

/**
 * 设 / 清一条预览线（`ends = null` 清掉）；无 session 时是 no-op。
 * 与 `previewTransform` 同一个账本，所以同一套收尾：提交后留到权威渲染换上来。
 */
export function previewLine(
  gid: string,
  ends: { a: [number, number]; b: [number, number] } | null,
): void {
  if (!session || session.settled) return
  const p = panels.get(session.panelId)
  if (!p) return
  if (ends) p.lines.set(gid, ends)
  else if (!p.lines.delete(gid)) return
  dirtyLinePanels.add(session.panelId)
  requestPreviewFrame()
}

/** 此刻有预览账本的面板（快照，不订阅） */
export function previewPanelIds(): string[] {
  return [...panels.keys()]
}

/**
 * 面板被隐藏（或删掉）：它的预览账本整份作废，会话若挂在它上面一并收尾。
 *
 * 隐藏时 ObjectView 卸载 PanelView，`reattachPreview` 的 effect 再也不会为这版 SVG 跑——
 * 松手后在等权威渲染的那份预览没人收，而覆盖层按账本画的预览线会悬在一块看不见的面板
 * 上（#553 评审）。DOM 已随 PanelView 卸掉，这里只清账：再显示时从新 SVG 重来，没有残留。
 * 不在账上的面板是 no-op。
 */
export function discardPanelPreview(panelId: string): void {
  if (session?.panelId === panelId) {
    recordDiagnosticEvent({
      type: 'preview.retire',
      session: previewHash(session.id),
      panel: panelHash(panelId),
      reason: 'reset',
      duration_ms: Math.max(0, Math.round((performance?.now?.() ?? Date.now()) - session.startedAt)),
    })
    session.settled = true
    session = null
  }
  if (panels.has(panelId)) restorePanel(panelId)
}

/* -------------------------------------------------------------------------- */
/*  钢笔的草稿路径（ADR 0185 M1）                                               */
/* -------------------------------------------------------------------------- */

/**
 * 钢笔画到一半的那条路径：**预览平面的一部分**——不 commit、不进历史、不发后端，覆盖层（`OverlaySvg`）订阅它画。
 * 完成一条路径时由画布层清掉它、再做唯一的那一次 commit。坐标是页面 mm。
 */
export interface PathDraftPreview {
  closed: boolean
  nodes: readonly { p: readonly [number, number]; in: readonly [number, number]; out: readonly [number, number] }[]
  /** 最后一个点 → 指针的橡皮筋线；按着鼠标时没有 */
  rubber: readonly [readonly [number, number], readonly [number, number]] | null
  /** 指针在起点上、再点一下就闭合 */
  closeHint: boolean
}

let pathDraft: PathDraftPreview | null = null
let pathDraftVersion = 0
const pathDraftListeners = new Set<() => void>()

/** 设 / 清钢笔草稿（`null` 清掉） */
export function previewPathDraft(d: PathDraftPreview | null): void {
  if (d === pathDraft) return
  pathDraft = d
  pathDraftVersion++
  for (const fn of pathDraftListeners) fn()
}

/** 此刻的钢笔草稿（快照，不订阅） */
export const pathDraftPreview = (): PathDraftPreview | null => pathDraft

const subscribePathDraft = (fn: () => void) => {
  pathDraftListeners.add(fn)
  return () => {
    pathDraftListeners.delete(fn)
  }
}

/** 覆盖层订阅钢笔草稿 */
export function usePreviewPathDraft(): PathDraftPreview | null {
  useSyncExternalStore(subscribePathDraft, () => pathDraftVersion)
  return pathDraft
}

/** 测试与切项目用：清干净，不碰 DOM（DOM 由 React 自己收） */
export function resetPreview(): void {
  session = null
  previewPathDraft(null)
  const hadLines = [...panels.values()].some((p) => p.lines.size)
  panels.clear()
  if (hadLines || dirtyLinePanels.size) bumpLines()
  pending.clear()
  if (rafId != null) cancelRaf(rafId)
  rafId = null
}

/* -------------------------------------------------------------------------- */
/*  还原                                                                       */
/* -------------------------------------------------------------------------- */

function restorePanel(panelId: string): void {
  const p = panels.get(panelId)
  if (!p) return
  const svg = findPanelSvg(panelId)
  for (const [id, base] of p.baseTransforms) {
    const node = p.baseNodes.get(id)
    if (!node || !svg?.contains(node)) continue
    if (base == null) node.removeAttribute('transform')
    else node.setAttribute('transform', base)
  }
  restoreStyleEdits(p.edits)
  dropPanel(panelId)
}

/* -------------------------------------------------------------------------- */
/*  逐帧写 DOM（rAF 合并）                                                     */
/* -------------------------------------------------------------------------- */

/** 绕不动点 (ox, oy)（figure 分数、y 向下）等比缩放 s 倍 */
export interface PreviewScale {
  s: number
  ox: number
  oy: number
  /** 居中排版的字宽修正（SVG pt），属于缩放，不让覆盖层当成一次拖动。 */
  dxPt?: number
}

type PendingOp =
  | {
      kind: 'transform'
      panelId: string
      gid: string
      dfx: number
      dfy: number
      scale?: PreviewScale
    }
  | { kind: 'style'; panelId: string; gid: string; role: string; prop: string; value: unknown; markers?: MarkerFollows }

const pending = new Map<string, PendingOp>()
let rafId: number | null = null

const scheduleRaf = (fn: () => void): number =>
  typeof requestAnimationFrame === 'function' ? requestAnimationFrame(fn) : (setTimeout(fn, 0) as unknown as number)
const cancelRaf = (id: number): void => {
  if (typeof cancelAnimationFrame === 'function') cancelAnimationFrame(id)
  else clearTimeout(id as unknown as ReturnType<typeof setTimeout>)
}

/** 同步中排队的相对位移，只属于预览平面，不能用作几何写入依据。 */
export interface QueuedTranslation {
  panelId: string
  gid: string
  node: Element | null
  base: string | null
  committedBase: string | null
  lastApplied: string | null
  delta: [number, number]
  frame: number | null
  /** 实际目标账本；上面的单节点字段仅镜像首目标，兼容既有调用方。 */
  targets: Map<string, QueuedTranslationTarget>
}

interface QueuedTranslationTarget {
  node: Element
  base: string | null
  committedBase: string | null
  lastApplied: string | null
}

export function queuedTranslation(panelId: string, gid: string): QueuedTranslation {
  return { panelId, gid, node: null, base: null, committedBase: null, lastApplied: null, delta: [0, 0], frame: null, targets: new Map() }
}

function restoreTransform(node: Element, base: string | null) {
  if (base == null) node.removeAttribute('transform')
  else node.setAttribute('transform', base)
}

function syncQueuedFirst(q: QueuedTranslation): void {
  const first = q.targets.values().next().value
  q.node = first?.node ?? null
  q.base = first?.base ?? null
  q.committedBase = first?.committedBase ?? null
  q.lastApplied = first?.lastApplied ?? null
}

function resolveQueuedTargets(q: QueuedTranslation) {
  const svg = findPanelSvg(q.panelId)
  const targets = svgPreviewTargets(svg, q.gid, 'transform')
  if (!targets) return null
  const bases = targets.nodes.map(node => svgPreviewCoordinates(svg, node))
  if (bases.some(basis => !basis)) return null
  const next = new Map<string, QueuedTranslationTarget>()
  for (const node of targets.nodes) {
    const id = node.getAttribute('id')!
    const previous = q.targets.get(id)
    next.set(id, previous?.node === node ? previous : {
      node, base: node.getAttribute('transform'), committedBase: null, lastApplied: null,
    })
  }
  q.targets = next
  syncQueuedFirst(q)
  return { targets: [...next.values()], bases }
}

export function flushQueuedTranslation(q: QueuedTranslation): void {
  if (q.frame != null) cancelRaf(q.frame)
  q.frame = null
  const resolved = resolveQueuedTargets(q)
  if (!resolved) return
  const [dx, dy] = q.delta
  for (let i = 0; i < resolved.targets.length; i++) {
    const target = resolved.targets[i], { width: w, height: h } = resolved.bases[i]!
    target.lastApplied = dx || dy ? `translate(${dx * w},${dy * h})${target.base ? ` ${target.base}` : ''}` : target.base
    restoreTransform(target.node, target.lastApplied)
  }
  syncQueuedFirst(q)
}

export function updateQueuedTranslation(q: QueuedTranslation, delta: [number, number]): void {
  q.delta = delta
  if (q.frame == null) q.frame = scheduleRaf(() => flushQueuedTranslation(q))
}

/** 提交前先移去排队位移，再让普通预览账本采权威 SVG 的 base。 */
export function prepareQueuedTranslationCommit(q: QueuedTranslation): void {
  flushQueuedTranslation(q)
  for (const target of q.targets.values()) {
    if (target.node.isConnected) restoreTransform(target.node, target.base)
    target.committedBase = target.node.getAttribute('transform')
  }
  syncQueuedFirst(q)
}

export function captureQueuedTranslationCommit(q: QueuedTranslation): void {
  if (!resolveQueuedTargets(q)) return
  for (const target of q.targets.values()) {
    target.base = target.node.getAttribute('transform')
    target.lastApplied = target.base
  }
  syncQueuedFirst(q)
}

export function rebaseQueuedTranslation(q: QueuedTranslation): void {
  if (q.frame != null) cancelRaf(q.frame)
  q.frame = null
  const current = svgPreviewTargets(findPanelSvg(q.panelId), q.gid, 'transform')
  // 同一 SVG 字符串可以复用 DOM 节点；先去掉已被权威接管的那次预览。
  for (const target of q.targets.values()) {
    if (current?.nodes.includes(target.node)) restoreTransform(target.node, target.committedBase)
  }
  q.targets.clear()
  q.node = null
}

export function cancelQueuedTranslation(q: QueuedTranslation): void {
  if (q.frame != null) cancelRaf(q.frame)
  q.frame = null
  // 另一条预览/撤销路径可能已经还原了节点，不能用旧 base 再盖回去。
  const svg = findPanelSvg(q.panelId)
  for (const target of q.targets.values()) {
    if (svg?.contains(target.node) && target.node.getAttribute('transform') === target.lastApplied) restoreTransform(target.node, target.base)
  }
}

function schedule(key: string, op: PendingOp): void {
  pending.set(key, op)
  if (session) session.timing.preview_move_count++
  requestPreviewFrame()
}

/** DOM 预览与覆盖层预览线共用一条 rAF 队列。 */
function requestPreviewFrame(): void {
  if (rafId != null) return
  rafId = scheduleRaf(() => {
    rafId = null
    flushPreviewFrame()
  })
}

/**
 * 把攒下的预览操作写进 DOM。一次 rAF 一帧——连着几十个 pointermove
 * 只落一次 DOM 写入。测试里直接调它，不必等真实的动画帧。
 */
export function flushPreviewFrame(): void {
  if (!pending.size && !dirtyLinePanels.size) return
  const ops = [...pending.values()]
  pending.clear()
  perfSpan('raf.preview_write', () => {
    for (const op of ops) {
      if (op.kind === 'transform') writeTransform(op)
      else writeStyle(op)
    }
  })
  // 在同帧 DOM 位移写好后，再让覆盖层一次读到所有箭头的最新端点。
  if (dirtyLinePanels.size) bumpLines()
  if (session) traceFrame(session.timing)
}

function writeTransform(op: Extract<PendingOp, { kind: 'transform' }>): void {
  const p = panels.get(op.panelId)
  if (!p) return
  const svg = findPanelSvg(op.panelId)
  const targets = svgPreviewTargets(svg, op.gid, 'transform')
  // 不同语义对象可共用实际目标；重放顺序须与最后一次 DOM 写入顺序相同。
  p.transforms.delete(op.gid)
  p.transforms.set(op.gid, [op.dfx, op.dfy])
  if (op.scale) p.scales.set(op.gid, op.scale)
  else p.scales.delete(op.gid)
  if (!targets) return
  const bases = targets.nodes.map(node => svgPreviewCoordinates(svg, node, p.sizeMm))
  if (bases.some(basis => !basis)) return // 任一目标坏了，整次操作不写 DOM。
  p.transformTargets.set(op.gid, targets.nodes)
  for (let i = 0; i < targets.nodes.length; i++) {
    const node = targets.nodes[i], id = node.getAttribute('id')!
    if (!p.baseTransforms.has(id)) {
      p.baseTransforms.set(id, node.getAttribute('transform'))
      p.baseNodes.set(id, node)
    }
    const base = p.baseTransforms.get(id) ?? null
    const basis = bases[i]!
    const vb = [basis.width, basis.height]
    const tx = op.dfx * vb[0]
    const ty = op.dfy * vb[1]
    // **永远从 base 现算**：`translate(…) <原始>` 让平移落在父坐标系里，
    // matplotlib 自己的 scale/translate（`<image>` 上就有）原样保留。
    // 带缩放时写成绕不动点的 matrix（同样落在父坐标系、同样前置于原始变换）
    const own = op.scale
      ? (() => {
          const { s: k, ox, oy, dxPt = 0 } = op.scale
          const e = ((basis.originX ?? 0) + ox * vb[0]) * (1 - k) + tx + dxPt
          const f = ((basis.originY ?? 0) + oy * vb[1]) * (1 - k) + ty
          return `matrix(${k},0,0,${k},${e},${f})`
        })()
      : `translate(${tx},${ty})`
    node.setAttribute('transform', base ? `${own} ${base}` : own)
  }
}

function resolveStyle(p: PanelPreview, gid: string, role: string, prop: string, value: unknown) {
  const svg = findPanelSvg(p.panelId)
  const targets = svgPreviewTargets(svg, gid, 'style')
  if (!targets?.nodes.length) return null
  const kind = adapterFor(role, prop, {
    mapped: targets.mapped,
    semanticGidPresent: targets.mapped ? !!findGidNode(svg, gid) : true,
    separateBars: targets.separateBars,
  })
  if (!kind) return null
  // 同一组里单改过的柱保留其填充。其他可见柱必须全部可改，不能只预览一部分。
  const nodes = targets.separateBars ? targets.nodes.filter(node => !p.explicitFills?.has(node.id)) : targets.nodes
  const bases = nodes.map(node => svgPreviewCoordinates(svg, node, p.sizeMm))
  if (!nodes.length || bases.some(basis => !basis)) return null
  if (targets.separateBars && !nodes.every((node, i) => canStyleEditApply(node, kind, value, bases[i]!))) return null
  return { kind, nodes, bases, all: targets.nodes }
}

function writeStyle(op: Extract<PendingOp, { kind: 'style' }>): void {
  const p = panels.get(op.panelId)
  if (!p) return
  const target = resolveStyle(p, op.gid, op.role, op.prop, op.value)
  if (!target) return
  const styleKey = `${op.gid}|${op.prop}`
  p.styles.delete(styleKey)
  p.styles.set(styleKey, { gid: op.gid, prop: op.prop, value: op.value, role: op.role, markers: op.markers })
  p.styleTargets.set(styleKey, target.all)
  // 每个元素的 base（整条 style 原文）只记最早那一次：同一条属性被拖着改
  // 十次，账本里仍然只有 matplotlib 给的那份原文（editedEls 保证 O(1) 去重）
  for (let i = 0; i < target.nodes.length; i++) {
    applyStyleEditInto(target.nodes[i], target.kind, op.value, { ...target.bases[i]!, markers: op.markers }, p.edits, p.editedEls)
  }
}

/* -------------------------------------------------------------------------- */
/*  对外的预览入口                                                             */
/* -------------------------------------------------------------------------- */

/** 平移预览（figure 分数位移，y 向下）；无 session 时是 no-op */
export function previewTransform(gid: string, dfx: number, dfy: number): void {
  if (!session || session.settled) return
  schedule(`t:${gid}`, { kind: 'transform', panelId: session.panelId, gid, dfx, dfy })
}

/**
 * 把已提交、还在等权威渲染的预览**改挂**到另一版 SVG 上：账本换成 `baseKey` 那一版、
 * 只留 `translate` 里的平移，等待目标改成 `awaitKey`。
 *
 * 用处（图例整体缩放钉对角）：第一版成图到了，实测对角偏了 δ——这一版的图例大小
 * 是对的，只差位置。在它换进 DOM **之前**改挂上一个 δ 的平移、改等补正后的那一版，
 * 画面就从预览直接过渡到终态，中间那一版的偏差用户看不见。必须在渲染 store 的
 * 同步回调里调用（早于 React 换 DOM），`reattachPreview` 会在新 DOM 上重放它。
 * 没有同一面板的在途会话时返回 false。
 */
export function retargetPreview(
  panelId: string,
  baseKey: string,
  translate: Record<string, [number, number]>,
  awaitKey: string,
): boolean {
  if (!session || session.panelId !== panelId || session.settled || session.cancelled) return false
  const p = panels.get(panelId)
  if (!p) return false
  clearPendingFrame(panelId)
  p.renderKey = baseKey
  p.baseTransforms.clear()
  p.baseNodes.clear()
  p.transformTargets.clear()
  p.styleTargets.clear()
  p.transforms = new Map(Object.entries(translate))
  p.scales.clear()
  p.edits = []
  p.editedEls.clear()
  p.styles.clear()
  session.awaitKey = awaitKey
  return true
}

/** 标题原始分组必须无变换。只容许同一节点上由我们写入的上一帧缩放。 */
export function plainScaleBase(panelId: string, gid: string, node: Element): boolean {
  const p = panels.get(panelId)
  if (p?.transforms.has(gid)) {
    return p.scales.has(gid) && p.baseNodes.get(gid) === node && p.baseTransforms.get(gid) === null
  }
  return !node.hasAttribute('transform')
}

/** 字号越过固定锚点范围时撤掉该项（包括还没写入 DOM 的那帧），其他预览不动。 */
export function clearPreviewScale(panelId: string, gid: string): void {
  const key = `t:${gid}`
  const queued = pending.get(key)
  if (queued?.kind === 'transform' && queued.panelId === panelId && queued.scale) pending.delete(key)
  const p = panels.get(panelId)
  if (!p?.scales.delete(gid)) return
  p.transforms.delete(gid)
  const node = p.baseNodes.get(gid)
  if (node && findPanelSvg(panelId)?.contains(node)) restoreTransform(node, p.baseTransforms.get(gid) ?? null)
}

/**
 * 等比缩放预览：绕不动点 (ox, oy)（figure 分数、y 向下）放大 s 倍。供后端确认
 * 锚点不动的单行标题和图例整体缩放用。图例的字号、边距、行距、示意线长度按同一个倍数走（见
 * `lib/legendScale`），画出来几乎就是线性缩放；子图缩放**不**用它（matplotlib
 * 重排后刻度和字号不跟着线性缩放，假预览会骗人）。
 */
export function previewScale(gid: string, s: number, ox: number, oy: number, dxPt = 0): void {
  if (!session || session.settled) return
  schedule(`t:${gid}`, {
    kind: 'transform',
    panelId: session.panelId,
    gid,
    dfx: 0,
    dfy: 0,
    scale: { s, ox, oy, dxPt },
  })
}

/**
 * 样式预览。**返回 false = 这一次预览不会发生，调用方必须原路走后端。**
 *
 * 四种 false：不在能力表里（白名单，见 lib/svgStyle.ts）／没有进行中的会话／
 * gid 在这一版 SVG 里根本不存在／**这个 artist 上没有可改的叶子**。
 *
 * 第三种是真实存在的一大类——误差棒、柱形系列、刻度组都是 manifest 的伪元素，
 * matplotlib 给它们的成员发的是自动 id。第四种同样常见：能力表按 role+prop 发，
 * 而同一个 role 的两个 artist 在 SVG 上可以长得完全不同——`fill=False` 的
 * PathPatch 写的是 `fill: none`，改 facecolor 一个叶子都碰不到。
 *
 * 这里**必须同步算一遍**：光看能力表就回 true 的话，调用方会据此把渲染策略
 * 降成 `'none'`，于是用户拖着改颜色**整轮什么都不会发生**——比改动前
 * （每次都发后端）还糟。
 */
export function previewStyle(
  gid: string,
  role: string,
  prop: string,
  value: unknown,
  /** 改曲线颜色时哪些标记颜色跟着走（`lib/markerFollows`） */
  follows?: MarkerFollows,
): boolean {
  const kind = adapterFor(role, prop)
  if (!kind) return false
  if (!session || session.settled) return false
  const p = panels.get(session.panelId)
  const target = p && resolveStyle(p, gid, role, prop, value)
  if (!target) return false
  const markers = prop === 'color' ? follows : undefined
  if (!target.nodes.some((node, i) => canStyleEditApply(node, target.kind, value, { ...target.bases[i]!, markers }))) return false
  schedule(`s:${gid}|${prop}`, { kind: 'style', panelId: session.panelId, gid, role, prop, value, markers })
  return true
}

/* -------------------------------------------------------------------------- */
/*  与权威渲染的接合                                                           */
/* -------------------------------------------------------------------------- */

/**
 * PanelView 每次内联 SVG 变化后调用。三种情形：
 *
 *  a. 换上来的正是等的那一版（renderKey === awaitKey）→ 预览完成使命，
 *     账本作废（DOM 早就随 innerHTML 一起换掉了，没什么可还原的）；
 *  b. 还是原来那一版（renderKey === 预览挂靠的那版）→ React 重新插了一遍
 *     同一份 SVG（面板重挂、标签页切回来）：**把预览重放上去**，
 *     否则用户会看到自己刚拖完的元素凭空弹回原位；
 *  c. 换成了别的版本（别的变体、脚本重建）→ 预览失去依据，静默作废。
 */
export function reattachPreview(panelId: string, renderKey: string): void {
  const p = panels.get(panelId)
  const s = session && session.panelId === panelId ? session : null

  if (s?.awaitKey && renderKey === s.awaitKey) {
    traceAuthority(s.timing)
    recordDiagnosticEvent({
      type: 'preview.retire',
      session: previewHash(s.id),
      panel: panelHash(panelId),
      // 等到了自己那一版权威渲染：这是 preview 会话**唯一**的正常终点
      reason: 'committed',
      duration_ms: Math.max(0, Math.round((performance?.now?.() ?? Date.now()) - s.startedAt)),
    })
    dropPanel(panelId)
    session = null
    return
  }
  if (!p) return
  if (p.renderKey !== renderKey) {
    // 已经不是预览挂靠的那一版：DOM 节点全换了，账本里的引用都是野的
    dropPanel(panelId)
    if (s) session = null
    return
  }
  // 同一版 SVG：先分辨 DOM 到底换没换。节点还是原来那几个 = React 只是重跑了
  // 一遍组件，预览原封不动挂着，**什么都不做**——此时重新采 base 会把已经
  // 挪过的位置当成原位（位移翻倍，还原也还不回去）
  const svg = findPanelSvg(panelId)
  if (!svg) return
  if (domIntact(p, svg)) return
  // 部分目标重挂时，其余节点仍带着上一帧预览；先恢复这些节点再采 base，
  // 不把已经移动/刷过样式的 DOM 当作新原稿而重复应用。
  for (const [id, node] of p.baseNodes) {
    if (svg.contains(node)) restoreTransform(node, p.baseTransforms.get(id) ?? null)
  }
  restoreStyleEdits(p.edits.filter(edit => svg.contains(edit.el)))
  p.baseTransforms.clear()
  p.baseNodes.clear()
  p.transformTargets.clear()
  p.styleTargets.clear()
  p.edits = []
  p.editedEls.clear()
  for (const [gid, [dfx, dfy]] of [...p.transforms]) {
    writeTransform({ kind: 'transform', panelId, gid, dfx, dfy, scale: p.scales.get(gid) })
  }
  for (const st of [...p.styles.values()]) {
    writeStyle({ kind: 'style', panelId, gid: st.gid, role: st.role, prop: st.prop, value: st.value, markers: st.markers })
  }
}

/**
 * 文档变了之后来认领：**已提交、还在等权威渲染的预览，它代表的正式值还在不在文档里。**
 *
 * 松手后预览挂着等「拖动那一版」的权威 SVG（`awaitKey`）。这期间撤销（或重置元素、
 * 历史跳转）把那几条 override 拿掉了：面板的渲染键回到缓存里的旧变体，而那份 SVG
 * 字符串恰好就是画布上正挂着的显示退路——`svgHtml` 不变、`reattachPreview` 不跑，
 * 拖动那一版晚到时也只入库。于是画布一直挂着文档里已经没有的位移，选择框（按 exact
 * manifest 画在原位）、文档、画面三方各说各话（QA STATE-04-B1）。
 *
 * 判据是「挂在这版图上的手势提交的 patch（`commitElementPreview` 只交手势新写 / 改写的，
 * 不含手势之前就有的无关 override）是否仍逐条在文档里」，而**不是**「文档的键还等不等于
 * awaitKey」：松手后又改了别的东西（键变了、但拖动那条还在）时，新一版权威渲染照样
 * 带着这次拖动，预览必须继续挂着，撤掉就是先弹回原位再跳回来。
 * 不成立 → 结束会话、把这块面板上的预览全部还原到当前 DOM 的 base（同一面板上更早
 * 交班、仍在等图的预览一并还原：宁可暂时显示旧图，也不显示文档里没有的东西）。
 * 拖动进行中（还没提交）不归这里管。
 */
export function settleUnbackedCommit(panelId: string, overrides: readonly PreviewPatch[]): void {
  const panel = panels.get(panelId)
  if (!panel?.backing.size) return
  const s = session?.panelId === panelId ? session : null
  if (s && !s.pendingCommit) return
  const current = new Set(overrides.map(patchId))
  for (const id of panel.backing.values()) {
    if (!current.has(id)) {
      discardPanelPreview(panelId)
      return
    }
  }
}

/** patch 的身份（gid + prop + 值）：「这条正式值还在不在文档里」只按这一份比 */
export const patchId = (p: PreviewPatch): string => `${p.gid}\u0000${p.prop}\u0000${JSON.stringify(p.value)}`

/** 账本里记着的那些节点是不是还在文档里、还是同一批（= DOM 没被重插） */
function domIntact(p: PanelPreview, svg: SVGSVGElement): boolean {
  if (!p.baseNodes.size && !p.edits.length) return false
  for (const [gid, node] of p.baseNodes) {
    if (findGidNode(svg, gid) !== node) return false
  }
  for (const [gid, nodes] of p.transformTargets) {
    const current = svgPreviewTargets(svg, gid, 'transform')?.nodes
    if (!current || current.length !== nodes.length || current.some((node, i) => node !== nodes[i])) return false
  }
  for (const [key, nodes] of p.styleTargets) {
    const gid = p.styles.get(key)?.gid
    const current = gid ? svgPreviewTargets(svg, gid, 'style')?.nodes : null
    if (!current || current.length !== nodes.length || current.some((node, i) => node !== nodes[i])) return false
  }
  for (const e of p.edits) {
    if (!e.el.isConnected) return false
  }
  return true
}

/**
 * 一般渲染失败保留有文档依据的预览。响应本身损坏时原样保留最后一张可信图，
 * 不把临时缩放当作正确画面。两者都保留文档与历史，用户可撤销或重试。
 */
export function settleFailedAuthority(panelId: string, code?: string): void {
  if (session?.panelId === panelId) {
    recordDiagnosticEvent({
      type: 'preview.retire',
      session: previewHash(session.id),
      panel: panelHash(panelId),
      reason: 'authority_failed',
      duration_ms: Math.max(
        0,
        Math.round((performance?.now?.() ?? Date.now()) - session.startedAt),
      ),
    })
    session.settled = true
    session = null
  }
  if (code === 'render_preview_invalid') restorePanel(panelId)
}
