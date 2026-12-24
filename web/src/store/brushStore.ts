/**
 * 样式刷（ADR 0250）的动作层：拿起 / 放下、点图套用、编辑中的草稿与保存。
 *
 * 套用的次序（等渲染时换文档、删图、撤销、按 Esc、连点几张图）由 `scripts/dev/startup_models/StyleBrush.tla` 逐条验证：
 * - 只写用户点的那张图；换了文档、图没了、按了 Esc 之后一律不写；
 * - 只按那张图此刻的精确元素表算，算与写在同一个同步段里；
 * - 写之前先收掉开着的连续编辑；拖动还没松手就等它结束，不并进它的事务；
 * - 每次点击最多写一次（一条历史），且一定有结果：写了、没什么可写、没能写。
 *
 * 套用到整张画布 / 整份排版（`applyBrushToAll`，次序由 `StyleBrushBatch.tla` 验证）：先逐张读，全部读到（或读不到）之后
 * 在同一个同步段里一起算、一起写，每块画布一条历史。写之前停下，一处都不会改；读过的图又变了就重读那一张。
 */
import { create } from 'zustand'
import { msg, t, type UiMessage } from '@/i18n'
import { backendErrorText, engineSpecfix, type Manifest, type ProfileRecord } from '@/lib/api'
import { pagePtLens } from '@/lib/stylePresets'
import { elementOverflow } from '@/lib/preflight'
import { resolveCheckSpec } from '@/lib/specBinding'
import { planBrush, type BrushItem, type BrushPlan } from '@/lib/styleBrush'
import { loadStyleops } from '@/lib/styleops/kernel'
import type { CanvasObject, FigureDocument, PanelObject } from '@/types/document'
import { setOverridesOnCanvas } from './actions'
import { useDocumentStore } from './documentStore'
import { finishActiveGesture, hasActivePointerGesture, subscribeGestureCoordinator } from './gestureCoordinator'
import { isNativePanel } from './issueFixActions'
import { licenseHas, useLicenseStore } from './licenseStore'
import { useMountedPngStore } from './mountedPngStore'
import { useProfileStore } from './profileStore'
import { requestRender } from './renderScheduler'
import { exactPanelManifest, exactPanelRender, renderKeyOf, useRenderStore } from './renderStore'

export const STYLE_BRUSH_FEATURE = 'style-brush'

export interface Brush {
  id: string
  name: string
  items: BrushItem[]
}

/** 套用后有没有文字被挤出图幅：没有 / 已调整边距收回来 / 还有 `cut` 处在外面 */
export type BrushFit = { moved: boolean; cut: number }

/** 一次套用的结果：界面据此写一句话 */
export type FigureOutcome =
  | { kind: 'done'; name: string; count: number; plan: BrushPlan; fit: BrushFit }
  | { kind: 'failed'; name: string }
export type BrushOutcome = FigureOutcome | BatchOutcome

/** 缩略版面上的一张图：等着 / 正在处理 / 读到了 / 套好了 / 本来就是此样式 / 要看一眼（没读到，或仍有文字出界） */
export interface BrushMark extends Target {
  state: 'wait' | 'busy' | 'read' | 'done' | 'same' | 'look'
  /** 写完才有：这一张的结果，悬停时说 */
  result?: FigureOutcome
}

export type BrushScope = 'canvas' | 'layout'

/** 批量套用的结果，单位都是「几张图」，`count` / `cut` 除外（几处） */
export interface BatchOutcome {
  kind: 'batch'
  /** 改到的图、共几处 */
  figures: number
  count: number
  /** 未能读取的图 */
  failed: string[]
  byOrder: number
  /** 有颜色保持原样的图：颜色比配色多，或套上去会变成同一种 */
  kept: number
  /** 哪张图里都没有对应元素的项数 */
  missed: number
  moved: number
  cut: number
  marks: BrushMark[]
  documentId: string | null
}

interface BrushState {
  armed: { id: string; keep: boolean } | null
  /** 正在读取的图（点了但还没有精确元素表） */
  waiting: string[]
  /** 批量套用进行到哪里：读图（还没写）/ 写完后逐张核对文字是否出界 */
  batch: { phase: 'read' | 'fit'; done: number; total: number; marks: BrushMark[]; documentId: string | null; brush: string } | null
  outcome: BrushOutcome | null
  /** 正在编辑的那一支 */
  editing: string | null
  /** 还没落盘的改动，按样式刷 id */
  drafts: Record<string, Brush>
  /** 保存失败的那一句 */
  saveError: string | null
  /** 拿起一支；`null` = 放下。已经点过、还在等的图照样会写 */
  arm: (id: string | null, keep?: boolean) => void
  /** Esc / 点「取消」：放下，还在等的也不写了 */
  cancel: () => void
  edit: (id: string | null) => void
}

export const useBrushStore = create<BrushState>((set) => ({
  armed: null,
  waiting: [],
  batch: null,
  outcome: null,
  editing: null,
  drafts: {},
  saveError: null,
  arm: (id, keep = false) => set({ armed: id ? { id, keep } : null, outcome: null }),
  cancel: () => {
    generation++
    set({ armed: null, waiting: [], batch: null, outcome: null })
  },
  edit: (editing) => set({ editing, outcome: null, saveError: null }),
}))

const toBrush = (r: ProfileRecord): Brush => ({ id: r.id, name: r.display_name, items: (r.data.items as BrushItem[] | undefined) ?? [] })

export const brushesOf = (records: readonly ProfileRecord[], drafts: Record<string, Brush>): Brush[] =>
  records.map((r) => drafts[r.id] ?? toBrush(r))
const brushById = (id: string): Brush | undefined => brushesOf(useProfileStore.getState().brushes, useBrushStore.getState().drafts).find((b) => b.id === id)

const historyLabel = (brush: Brush): UiMessage => msg('history.styleBrush', { name: brush.name }, 'workspace')

export const figureName = (p: PanelObject): string => p.name || p.fileId.split('/').pop()!.replace(/\.[^.]+$/, '')

/* ------------------------------- 套用 ------------------------------------- */

/** 每次取消加一：之前还在等的点击全部作废 */
let generation = 0
/** 等一张图出元素表的最长时间：大图第一次运行可能要一分多钟 */
export const READ_MS = 90_000

/** 一张图在哪块画布上：等待期间切了画布，写的仍是原来那张 */
interface Target {
  canvas: string
  id: string
}

const objectsOn = (canvas: string): readonly CanvasObject[] => {
  const s = useDocumentStore.getState()
  return canvas === s.activeCanvasId ? s.doc.objects : (s.canvases.find((c) => c.id === canvas)?.objects ?? [])
}
const panelOf = (t: Target): PanelObject | null => {
  const o = objectsOn(t.canvas).find((x) => x.id === t.id)
  return o?.type === 'panel' ? o : null
}
/** 那块画布撤销栈顶上的一条 */
const lastEntry = (canvas: string) => {
  const s = useDocumentStore.getState()
  return (canvas === s.activeCanvasId ? s.past : s.canvasSessions[canvas]?.past)?.at(-1)
}

/** 从此刻起，取消、换文档都会让它变成 false；切画布不会 */
function aliveNow(): () => boolean {
  const mine = generation
  const { documentId, loadSeq } = useDocumentStore.getState()
  return () => {
    const d = useDocumentStore.getState()
    return mine === generation && d.documentId === documentId && d.loadSeq === loadSeq
  }
}

/**
 * 这张图此刻版本的元素表。挂着同一版位图的图认位图那一份（`exactPanelManifest`）；
 * 没挂着的（别的画布、没在画的图）认精确渲染自己那份——栅格预览与矢量图被内存预算清掉的图
 * 在 `exactPanelManifest` 里要有挂载的位图才给，画布外永远等不到。
 */
function manifestOf(panel: PanelObject): Manifest | null {
  const render = useRenderStore.getState()
  if (useMountedPngStore.getState().byPanel[panel.id]?.key === renderKeyOf(panel)) return exactPanelManifest(render, panel)
  return exactPanelRender(render, panel)?.manifest ?? null
}

/** 等到这张图此刻的样子有精确元素表。等待期间它又变了（撤销、改字）就按新的样子再请求一次 */
function untilReadable(target: Target, alive: () => boolean): Promise<boolean> {
  return new Promise((resolve) => {
    let asked: string | null = null
    let checking = false
    const finish = (ok: boolean) => {
      clearTimeout(timer)
      unsubs.forEach((u) => u())
      resolve(ok)
    }
    const check = () => {
      // requestRender 会同步改 renderStore、再触发这里
      if (checking) return
      checking = true
      try {
        const panel = alive() ? panelOf(target) : null
        if (!panel) return finish(false)
        const render = useRenderStore.getState()
        if (manifestOf(panel)) return finish(true)
        const key = renderKeyOf(panel)
        if (key !== asked) {
          asked = key
          requestRender(panel, true)
        } else if (render.byKey[key]?.status === 'error') finish(false)
      } finally {
        checking = false
      }
    }
    const timer = setTimeout(() => finish(false), READ_MS)
    const unsubs = [useRenderStore.subscribe(check), useMountedPngStore.subscribe(check), useDocumentStore.subscribe(check), useBrushStore.subscribe(check)]
    check()
  })
}

const dragging = () => hasActivePointerGesture() || useDocumentStore.getState().txn != null

/**
 * 写文档前收掉开着的连续编辑（web/AGENTS.md「撤销防线」）。拖动不替用户掐断：等它松手——
 * 事务开着时 `commit` 会并进去，取消拖动连套用一起丢。作废（换文档、Esc）立即返回。
 */
async function settleGestures(alive: () => boolean): Promise<void> {
  if (!alive()) return
  finishActiveGesture()
  while (alive() && dragging()) {
    await new Promise<void>((resolve) => {
      const check = () => {
        if (alive() && dragging()) return
        unsubs.forEach((u) => u())
        resolve()
      }
      const unsubs = [subscribeGestureCoordinator(check), useDocumentStore.subscribe(check), useBrushStore.subscribe(check)]
    })
    if (alive()) finishActiveGesture()
  }
}

interface Reading {
  panel: PanelObject
  manifest: Manifest
  /** 出自哪一次渲染：脚本重跑后同一版修改也会换一份元素表 */
  source: Manifest | null | undefined
}
const sourceOf = (panel: PanelObject) => exactPanelRender(useRenderStore.getState(), panel)?.manifest

/**
 * 这张图此刻的样子与它的精确元素表；读不到、换了文档、按了 Esc = null。
 * 出图后同步器会在下一轮写回原生图幅（pt 换算随之变），所以要隔一轮没再变才算数。
 */
async function readFigure(target: Target, alive: () => boolean): Promise<Reading | null> {
  while (await untilReadable(target, alive)) {
    const before = panelOf(target)
    await new Promise<void>((resolve) => setTimeout(resolve, 0))
    await settleGestures(alive)
    if (!alive()) return null
    const panel = panelOf(target)
    const manifest = panel && manifestOf(panel)
    if (panel && manifest && panel === before) return { panel, manifest, source: sourceOf(panel) }
  }
  return null
}

const CUT_RULE = 'element-outside-figure'
/** 出界的元素 → 探出多少毫米 */
const cutOf = (m: Manifest) => new Map(m.elements.flatMap((e) => { const o = elementOverflow(e, m); return o ? [[e.gid, o.over] as const] : [] }))
/** 多探出这么多才算加重（毫米）：重画本身就有零点几毫米的出入 */
const WORSE_MM = 0.3

/** 一块画布绑定的出版规范 */
const specOf = (canvas: string) => {
  const s = useDocumentStore.getState()
  const { profile } = canvas === s.activeCanvasId ? s.doc : (s.canvases.find((c) => c.id === canvas) ?? s.doc)
  return resolveCheckSpec(profile, useProfileStore.getState().catalog()).profile
}

const fitInput = (p: PanelObject) => JSON.stringify([p.fileId, p.script, p.overrides, pagePtLens(p).scale])

/**
 * 字号变大会把轴标题挤出图幅、导出时被裁掉。只在**这次新增或加重**时动手（原来就
 * 出界、没变糟的不管），动手就把出界的一起交给「问题」面板同一个后端事务重排外边距，
 * 核验通过才写，并进套用那一条历史（一次撤销全部还原）。放不下就如实说。`label` = 套用那一条的标签。
 */
async function fitAfter(target: Target, before: Manifest, label: UiMessage, alive: () => boolean): Promise<BrushFit> {
  const none = { moved: false, cut: 0 }
  const read = await readFigure(target, alive)
  if (!read) return none
  const sent = read.panel
  const old = cutOf(before)
  const out = cutOf(read.manifest)
  if (![...out].some(([gid, over]) => over > (old.get(gid) ?? -Infinity) + WORSE_MM)) return none
  const cut = [...out.keys()]
  if (!sent.script || isNativePanel(sent)) return { moved: false, cut: cut.length }
  const spec = specOf(target.canvas)
  const res = await engineSpecfix(sent.fileId, sent.overrides, pagePtLens(sent).scale, spec, cut.map((gid) => ({ rule: CUT_RULE, gid }))).catch(() => null)
  await settleGestures(alive)
  const now = panelOf(target)
  // 只比送去算的那几样：等结果时系统会写回出图快照等派生字段，那不是用户改了图
  const same = alive() && !!now && fitInput(now) === fitInput(sent)
  // 后端重画后量出来在容差内（两边的文字框差零点几毫米）：没有真的裁掉，不算
  const real = cut.length - (res?.skipped.filter((x) => x.reason === 'not_found').length ?? 0)
  const stuck = res?.skipped.filter((x) => x.reason !== 'not_found').length ?? 0
  const fixed = res?.ok ? real - stuck : 0
  if (!res || !same || fixed <= 0) {
    // 后端的热态可能停在候选上：按此刻的样子重放
    if (now && alive()) requestRender(now, true)
    return { moved: false, cut: real }
  }
  const write = (d: FigureDocument) => {
    const o = d.objects.find((x) => x.id === target.id)
    if (o?.type === 'panel') o.overrides = res.patches.map((x) => ({ ...x }))
  }
  const doc = useDocumentStore.getState()
  const last = lastEntry(target.canvas)
  // 期间又刷了另一张图：单独记一条，不并进别的历史
  if (last?.label !== label || !doc.amendLast(last, write, target.canvas)) doc.commitCanvas(target.canvas, label, write)
  const after = panelOf(target)
  if (after) requestRender(after, true)
  return { moved: true, cut: stuck }
}

/** 点了当前画布上的一张图：等到能读，算好，写成一条历史 */
export async function applyBrushTo(panelId: string): Promise<void> {
  const { armed, arm, waiting } = useBrushStore.getState()
  const target = { canvas: useDocumentStore.getState().activeCanvasId, id: panelId }
  const panel = panelOf(target)
  if (!armed || !panel || waiting.includes(panelId)) return
  const brush = brushById(armed.id)
  if (!brush || !licenseHas(useLicenseStore.getState().status, STYLE_BRUSH_FEATURE)) return arm(null)
  if (!armed.keep) arm(null)
  const mine = generation
  const alive = aliveNow()
  useBrushStore.setState((s) => ({ waiting: [...s.waiting, panelId], outcome: null }))
  const name = figureName(panel)
  let outcome: BrushOutcome = { kind: 'failed', name }
  try {
    const kernel = await loadStyleops()
    const read = kernel && (await readFigure(target, alive))
    if (kernel && read) {
      // 从这里到写完没有 await：算的依据就是写的那一版
      const plan = planBrush(kernel, brush.items, read.panel, read.manifest)
      const count = plan?.patches.length ?? 0
      const label = historyLabel(brush)
      if (plan && (!count || setOverridesOnCanvas(target.canvas, label, [{ panelId, patches: plan.patches }]))) {
        const fit = count ? await fitAfter(target, read.manifest, label, alive) : { moved: false, cut: 0 }
        outcome = { kind: 'done', name, count, plan, fit }
      }
    }
  } finally {
    // 取消时已经清过 `waiting`，里面若有同一张图是后来新点的；换了文档就不在新文档里报旧文档的结果
    if (mine === generation)
      useBrushStore.setState((s) => ({ waiting: s.waiting.filter((x) => x !== panelId), outcome: alive() ? outcome : null }))
  }
}

const figuresOn = (canvas: string): Target[] =>
  objectsOn(canvas).flatMap((o) => (o.type === 'panel' && !o.hidden ? [{ canvas, id: o.id }] : []))

/** 这一档会套到哪些图：看得见的全部图。隐藏的不动 */
export function batchTargets(scope: BrushScope): Target[] {
  const s = useDocumentStore.getState()
  return scope === 'canvas' ? figuresOn(s.activeCanvasId) : s.canvases.flatMap((c) => figuresOn(c.id))
}

/** 读过之后没再变：图还是那一版，脚本也没重跑 */
function stillExact(target: Target, read: Reading | undefined): boolean {
  const panel = panelOf(target)
  // 只认元素表：图多时矢量图可能已被内存预算清掉，元素表仍是这一版的
  return !!read && !!panel && !!read.source && sourceOf(panel) === read.source && fitInput(panel) === fitInput(read.panel)
}

/** 手里这支样式刷套用到整张画布或整份排版 */
export async function applyBrushToAll(scope: BrushScope): Promise<void> {
  const { armed, arm, batch } = useBrushStore.getState()
  const brush = armed && brushById(armed.id)
  if (!brush || batch) return
  arm(null)
  if (!licenseHas(useLicenseStore.getState().status, STYLE_BRUSH_FEATURE)) return
  const mine = generation
  const alive = aliveNow()
  const targets = batchTargets(scope)
  const names = new Map(targets.map((t) => [t, figureName(panelOf(t)!)]))
  const reads = new Map<Target, Reading>()
  const failed = new Set<Target>()
  const documentId = useDocumentStore.getState().documentId
  const results = new Map<Target, FigureOutcome>()
  let busy: Target | undefined
  const marks = (): BrushMark[] =>
    targets.map((t) => {
      const result = results.get(t)
      const state =
        t === busy ? 'busy'
        : failed.has(t) || (result?.kind === 'done' && result.fit.cut) ? 'look'
        : result?.kind === 'done' ? (result.count ? 'done' : 'same')
        : reads.has(t) ? 'read' : 'wait'
      return { ...t, state, result }
    })
  const show = (phase: 'read' | 'fit', done: number, total: number) => useBrushStore.setState({ batch: { phase, done, total, marks: marks(), documentId, brush: brush.id } })
  let outcome: BatchOutcome | null = null
  show('read', 0, targets.length)
  try {
    const kernel = await loadStyleops()
    if (!kernel) targets.forEach((t) => failed.add(t))
    // 一次读一张：几张图同时冷启动会互相挤掉（ADR 0216 §八.2），排队的时间也会算进单张的时限
    for (;;) {
      const next = targets.find((t) => !failed.has(t) && panelOf(t) && !stillExact(t, reads.get(t)))
      if (next) {
        reads.delete(next)
        busy = next
        show('read', reads.size + failed.size, targets.length)
        const read = await readFigure(next, alive)
        if (read) reads.set(next, read)
        else if (panelOf(next)) failed.add(next)
        busy = undefined
      } else {
        await settleGestures(alive)
        if (alive() && targets.some((t) => reads.has(t) && panelOf(t) && !stillExact(t, reads.get(t)))) continue
        break
      }
      if (!alive()) return
    }
    if (!alive()) return
    // 从这里到写完没有 await：全部图按同一刻的样子算、一起写
    const plans = new Map<Target, BrushPlan>()
    for (const [t, read] of reads) {
      const panel = panelOf(t)
      if (!panel) continue
      const plan = kernel && planBrush(kernel, brush.items, panel, read.manifest)
      if (plan) plans.set(t, plan)
      else failed.add(t)
    }
    const label = historyLabel(brush)
    const wrote: Target[] = []
    for (const canvas of new Set(targets.map((t) => t.canvas))) {
      const mineHere = [...plans].filter(([t, p]) => t.canvas === canvas && p.patches.length)
      if (setOverridesOnCanvas(canvas, label, mineHere.map(([t, p]) => ({ panelId: t.id, patches: p.patches })))) wrote.push(...mineHere.map(([t]) => t))
      else mineHere.forEach(([t]) => { failed.add(t); plans.delete(t) })
    }
    for (const t of failed) results.set(t, { kind: 'failed', name: names.get(t)! })
    for (const [t, plan] of plans) results.set(t, { kind: 'done', name: names.get(t)!, count: plan.patches.length, plan, fit: { moved: false, cut: 0 } })
    const all = [...plans.values()]
    const figures = (hit: (p: BrushPlan) => unknown) => all.filter(hit).length
    outcome = {
      kind: 'batch',
      figures: wrote.length,
      count: all.reduce((n, p) => n + p.patches.length, 0),
      failed: targets.filter((t) => failed.has(t)).map((t) => names.get(t)!),
      byOrder: figures((p) => p.patches.length && p.byOrder),
      kept: figures((p) => p.extra || p.clash.length),
      missed: all.length ? all[0].missed.filter((i) => all.every((p) => p.missed.some((x) => x.id === i.id))).length : 0,
      moved: 0,
      cut: 0,
      marks: [],
      documentId,
    }
    for (const [i, t] of wrote.entries()) {
      busy = t
      show('fit', i, wrote.length)
      const fit = await fitAfter(t, reads.get(t)!.manifest, label, alive)
      if (!alive()) return
      outcome.moved += +fit.moved
      outcome.cut += fit.cut
      results.set(t, { ...(results.get(t) as FigureOutcome & { kind: 'done' }), fit })
    }
    busy = undefined
    outcome.marks = marks()
  } finally {
    // 取消时已经清过，里面若有值是后来新开始的
    if (mine === generation) useBrushStore.setState({ batch: null, outcome: alive() ? outcome : null })
  }
}

/* ------------------------------- 保存 ------------------------------------- */

const SAVE_MS = 400
const timers = new Map<string, ReturnType<typeof setTimeout>>()
/** 写操作排队：每次都带上一次写完之后的 revision */
let queue: Promise<unknown> = Promise.resolve()

export async function createBrush(name: string, items: BrushItem[]): Promise<Brush | null> {
  const rec = await useProfileStore.getState().create('brush', name, { items })
  useBrushStore.setState({ saveError: rec ? null : (useProfileStore.getState().error?.message ?? null) })
  return rec && toBrush(rec)
}

/** 改动立即见效、稍后落盘 */
export function changeBrush(brush: Brush): void {
  useBrushStore.setState((s) => ({ drafts: { ...s.drafts, [brush.id]: brush } }))
  clearTimeout(timers.get(brush.id))
  timers.set(brush.id, setTimeout(() => void flushBrush(brush.id), SAVE_MS))
}

export function flushBrush(id: string): Promise<unknown> {
  clearTimeout(timers.get(id))
  timers.delete(id)
  queue = queue.then(async () => {
    const draft = useBrushStore.getState().drafts[id]
    const profiles = useProfileStore.getState()
    const saved = profiles.get('brush', id)
    if (!draft || !saved) return
    let ok = true
    const name = draft.name.trim()
    if (name && name !== saved.display_name) ok = !!(await profiles.rename('brush', id, name))
    if (ok) ok = !!(await profiles.save('brush', id, { items: draft.items }))
    const { conflict, error } = useProfileStore.getState()
    // 另一个窗口先改了：显示那一版，不拿旧的盖过去
    if (conflict) useProfileStore.setState((s) => ({ brushes: s.brushes.map((r) => (r.id === id ? conflict : r)), conflict: null }))
    useBrushStore.setState((s) => {
      const drafts = { ...s.drafts }
      // 保存途中又改了：留着新草稿，它自己的计时器会再存一次。没存上（断开、磁盘满）也留着，不丢用户的改动
      if (conflict || (ok && drafts[id] === draft)) delete drafts[id]
      return { drafts, saveError: ok ? null : (error?.message ?? null) }
    })
  }).catch((err: unknown) => useBrushStore.setState({ saveError: backendErrorText(err) }))
  return queue
}

export async function removeBrush(id: string): Promise<void> {
  clearTimeout(timers.get(id))
  timers.delete(id)
  if (useBrushStore.getState().armed?.id === id) useBrushStore.getState().cancel()
  await queue
  if (!(await useProfileStore.getState().remove('brush', id))) {
    useBrushStore.setState({ saveError: useProfileStore.getState().error?.message ?? null })
    return
  }
  useBrushStore.setState((s) => {
    const drafts = { ...s.drafts }
    delete drafts[id]
    return { drafts, editing: s.editing === id ? null : s.editing }
  })
}

/** 套用之后的一句话 */
export function outcomeText(o: BrushOutcome): string {
  const w = (key: string, values?: Record<string, unknown>) => t(`brush.${key}` as never, { ns: 'inspector', ...values } as never) as unknown as string
  if (o.kind === 'failed') return w('failed', { name: o.name })
  if (o.kind === 'batch') {
    const read = o.figures || !o.failed.length
    return [
      o.figures ? w('batchApplied', { count: o.figures, total: o.count }) : read ? w('batchUnchanged') : '',
      o.failed.length ? w(o.failed.length > 3 ? 'batchFailedMany' : 'batchFailed', { total: o.failed.length, names: o.failed.slice(0, 3).map((name) => w('quoted', { name })).join(w('nameJoin')) }) : '',
      o.byOrder ? w('batchByOrder', { count: o.byOrder }) : '',
      o.kept ? w('batchKept', { count: o.kept }) : '',
      o.missed ? w('missed', { count: o.missed }) : '',
      o.moved ? w('batchFitted', { count: o.moved }) : '',
      o.cut ? w('cut', { count: o.cut }) : '',
    ].filter(Boolean).join(w('join'))
  }
  const { byOrder, extra, missed, clash } = o.plan
  return [
    o.count ? w('applied', { name: o.name, count: o.count }) : w('unchanged', { name: o.name }),
    o.count && byOrder ? w('byOrder', { count: byOrder }) : '',
    extra ? w('extra', { count: extra }) : '',
    clash.length ? w('clash', { count: clash.length }) : '',
    missed.length ? w('missed', { count: missed.length }) : '',
    o.fit.moved ? w('fitted') : '',
    o.fit.cut ? w('cut', { count: o.fit.cut }) : '',
  ].filter(Boolean).join(w('join'))
}
