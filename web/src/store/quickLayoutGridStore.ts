/**
 * 一键排版格子版面板的控制器：列候选 → 推荐版先渲染、其余逐个补 → 应用时一次 commit。
 *
 * 发请求前记下的东西与落地走 `quickLayoutActions` 的 `preparePlan` / `landPlan`，与直接排版是同一套核对与提交。
 * 应用之前文档与画布一个字不动：预览是在文档拷贝上落一遍方案，再走导出管线出图。
 * 组件不支持格子版（`available` 为假）时这里什么都不做，走原来的直接排版。
 */
import { msg, type UiMessage } from '@/i18n'
import { create } from 'zustand'
import {
  fetchLayoutPreviewPng,
  quickLayoutGridAvailable,
  quickLayoutGridCancel,
  quickLayoutGridCandidate,
  quickLayoutGridList,
  quickLayoutPlan,
  type QuickLayoutCandidateMeta,
  type QuickLayoutGridList,
  type QuickLayoutResponse,
} from '@/lib/api'
import { effectiveOverride } from '@/lib/effectiveOverride'
import { canvasSegmentOf } from '@/lib/exportRequest'
import { readQuickLayoutPrefs, resolveCanvasMode, writeQuickLayoutPrefs, type QuickLayoutPrefs } from '@/lib/quickLayoutPrefs'
import type { LayoutOptionKey } from '@/components/quickLayout/types'
import type { FigureDocument } from '@/types/document'
import { useDocumentStore } from './documentStore'
import { finishActiveGesture } from './gestureCoordinator'
import {
  applyPlanToDoc,
  contextNow,
  gridEligible,
  isRigid,
  inFigureScope,
  involvedPanels,
  landPlan,
  preparePlan,
  resizable,
  runQuickLayout,
  sameContext,
  settleNewFigures,
  useQuickLayoutStore,
  type OpContext,
  type PlanRun,
  type PreparedPlan,
} from './quickLayoutActions'

type Plan = Extract<QuickLayoutResponse, { ok: true }>

export interface GridEntry {
  meta: QuickLayoutCandidateMeta
  /** 渲染并核验过、预览也出来了；`null` = 还在算 */
  ready: { result: Plan; url: string; page: { w: number; h: number } } | null
}

interface GridState {
  /** 组件支持格子版；`null` = 还没问过 */
  available: boolean | null
  open: boolean
  options: QuickLayoutPrefs
  /** 推荐版在第一个；`null` = 清单还没回来 */
  entries: GridEntry[] | null
  /** 手上这批是改选项之前的 */
  stale: boolean
  selected: string | null
  ignored: LayoutOptionKey[]
  reason: 'no_fit' | 'no_fit_width' | null
  /** 空状态里换宽度 / 减图帮不上时要说的那句原因（被固定住的东西或画布大小挡住） */
  blocked: UiMessage | null
}

const CLOSED = { open: false, entries: null, stale: false, selected: null, ignored: [] as LayoutOptionKey[], reason: null, blocked: null }

export const useQuickLayoutGridStore = create<GridState>(() => ({ available: null, options: readQuickLayoutPrefs(), ...CLOSED }))

const set = useQuickLayoutGridStore.setState
const get = useQuickLayoutGridStore.getState

/** 预览图的长边像素：卡格与放大看共用一张 */
const PREVIEW_EDGE = 2400

/** 当前这一轮：换轮 = 中止请求、丢掉服务端任务 */
let run: { abort: AbortController; job: string | null; prepared: PreparedPlan | null } | null = null
let base: OpContext | null = null
let unwatch: (() => void) | null = null

const urls = (entries: GridEntry[] | null) => (entries ?? []).flatMap((e) => (e.ready ? [e.ready.url] : []))
/** 换掉清单时收回不再用的预览地址 */
function replaceEntries(entries: GridEntry[] | null, patch: Partial<GridState> = {}) {
  const kept = new Set(urls(entries))
  for (const url of urls(get().entries)) if (!kept.has(url)) URL.revokeObjectURL(url)
  set({ entries, ...patch })
}

function stop() {
  if (!run) return
  run.abort.abort()
  if (run.job) quickLayoutGridCancel(run.job)
  run = null
}

export async function loadQuickLayoutGridAvailable(): Promise<boolean> {
  let available = false
  try {
    available = await quickLayoutGridAvailable()
  } catch {
    available = false // 问不到 = 走原来的排版
  }
  set({ available })
  return available
}

/** 工具条按钮与命令面板共用的入口：支持格子版且范围里不止一张图 → 开面板；否则原样直接排 */
export async function startQuickLayout(): Promise<void> {
  const prefs = readQuickLayoutPrefs()
  if (get().open || useQuickLayoutStore.getState().busy) return
  finishActiveGesture()
  const ctx = contextNow()
  const grid = !inFigureScope(useDocumentStore.getState().doc, gridEligible) && (get().available ?? (await loadQuickLayoutGridAvailable()))
  if (!sameContext(ctx)) return
  if (!grid) {
    await runQuickLayout(prefs.target, prefs.gapMm)
    return
  }
  useQuickLayoutStore.setState({ busy: true })
  let settled = false
  try {
    settled = await settleNewFigures(ctx)
  } finally {
    useQuickLayoutStore.setState({ busy: false })
  }
  if (!settled) return
  base = ctx
  set({ ...CLOSED, open: true, options: prefs })
  // 切了文档 / 画布：面板里的东西不属于眼前这一份了
  unwatch = useDocumentStore.subscribe(() => {
    if (base && !sameContext(base)) closeQuickLayoutGrid()
  })
  void refresh(false)
}

export function closeQuickLayoutGrid(): void {
  stop()
  unwatch?.()
  unwatch = null
  base = null
  replaceEntries(null, CLOSED)
}

export function setQuickLayoutGridOptions(options: QuickLayoutPrefs): void {
  const before = get().options
  writeQuickLayoutPrefs(options)
  set({ options })
  // 换了宽度或画布 = 另一组版面，回到推荐版；只改勾选项就留在原来挑的那一种
  void refresh(before.target === options.target && before.canvas === options.canvas)
}

export function selectQuickLayoutCandidate(id: string): void {
  set({ selected: id })
}

/** 同一种排法（改勾选项前后 id 可能对不上） */
const kind = (m: QuickLayoutCandidateMeta) => `${m.name_code}:${m.columns}x${m.rows}`

/** 把方案落在文档拷贝上，摆成重渲染之后的样子（页面上的框就是求解器给的框），供导出管线出预览 */
export function previewDocOf(doc: FigureDocument, result: Plan): FigureDocument {
  const after = structuredClone(doc)
  applyPlanToDoc(after, result, undefined)
  for (const p of result.panels) {
    const o = after.objects.find((x) => x.id === p.key)
    // 整块参排的图 `applyPlanToDoc` 已经摆好
    if (o?.type !== 'panel' || p.rigid) continue
    // 渲染存档只对得上出图时那一份改动：改动换了还带着它，导出管线会拒绝（图内改过字的图就带着存档）
    const was = doc.objects.find((x) => x.id === p.key)
    if (was?.type === 'panel' && JSON.stringify(was.overrides) !== JSON.stringify(o.overrides)) delete o.figureSnapshot
    const size = effectiveOverride(o.overrides, 'figure', 'size_mm')?.value
    const [sw, sh] = Array.isArray(size) ? (size as unknown[]) : []
    const [x, y, w, h] = p.box
    const crop = o.crop ?? { x: 0, y: 0, w: 1, h: 1 }
    Object.assign(o, { x: x + crop.x * w, y: y + crop.y * h, w: w * crop.w, h: h * crop.h })
    if (typeof sw === 'number' && typeof sh === 'number' && sw > 0 && sh > 0) Object.assign(o, { nativeW: sw, nativeH: sh })
  }
  return after
}

/** 说完原因、收起面板（文档没动过） */
function fail(prepared: PreparedPlan, res: Extract<QuickLayoutResponse, { ok: false }>) {
  closeQuickLayoutGrid()
  landPlan(prepared, res)
}

/** 「这些图在这个版面里排不成」那一类失败：留在空状态让用户换宽度 / 减图，别的失败（服务不通、图起不来）照原样说原因 */
const NO_FIT_CODES: readonly string[] = ['not_converged', 'invalid_plan', 'page_too_small', 'figure_obstacle']

function showEmpty(code: string, canvas: PlanRun['canvas']): void {
  // 固定的图 / 图里挡路的元素、保持不变的画布放不下：换宽度和减图未必有用，照原来那句说
  const key =
    code === 'figure_obstacle' ? 'quickLayoutFigureObstacle' : code === 'page_too_small' && canvas === 'keep' ? 'quickLayoutPageTooSmall' : null
  replaceEntries([], { stale: false, selected: null, reason: 'no_fit_width', blocked: key ? msg(`status.${key}`, undefined, 'workspace') : null })
}

/** `retried`：这一轮已经因为任务过期重列过一次 */
async function refresh(keepPick: boolean, retried = false): Promise<void> {
  stop()
  const me: NonNullable<typeof run> = { abort: new AbortController(), job: null, prepared: null }
  run = me
  const live = () => run === me && !me.abort.signal.aborted
  const old = get().entries
  const picked = keepPick ? old?.find((e) => e.meta.id === get().selected)?.meta : undefined
  // 旧结果留着淡出，等新的第一张出来才换下
  if (old?.length) set({ stale: true })
  else replaceEntries(null, { stale: false, reason: null, blocked: null })

  const { options } = get()
  const doc = useDocumentStore.getState().doc
  const planRun: PlanRun = {
    involved: involvedPanels(doc),
    eligible: gridEligible,
    rigid: isRigid,
    target: options.target,
    gapMm: options.gapMm,
    columns: options.columns,
    canvas: resolveCanvasMode(options.canvas, doc.page.userSized),
    fixSpec: options.fixSpec,
    matchAxisText: options.matchAxisText,
    memoFixSpec: options.fixSpec,
    label: 'quickLayout',
    checkpoint: true,
    announce: true,
    ctx: base ?? undefined,
  }
  const prepared = preparePlan(planRun)
  if (typeof prepared === 'string') return closeQuickLayoutGrid()
  me.prepared = prepared

  let list: QuickLayoutGridList
  try {
    list = await quickLayoutGridList(
      {
        ...prepared.body,
        options: { same_size: options.sameSize, group_adjacent: options.groupAdjacent, inner_reorder: options.innerReorder },
      },
      me.abort.signal,
    )
  } catch {
    if (live()) fail(prepared, { ok: false, code: 'unavailable', replay_required: true })
    return
  }
  if (!live()) {
    // 列表回来时这一轮已经作废：任务还在服务端，丢掉
    if (list.ok) quickLayoutGridCancel(list.job)
    return
  }
  if (!list.ok) return refused(prepared, list, keepPick, retried)
  me.job = list.job
  const ignored = list.ignored_options as LayoutOptionKey[]
  if (!list.candidates.length) {
    const empty = () => replaceEntries([], { stale: false, selected: null, ignored, reason: list.reason, blocked: null })
    // 换个更宽的版面就能排：给空状态和「改用双栏」。哪个宽度都排不下：先按原来的排法试一次
    if (list.reason === 'no_fit_width') return empty()
    set({ ignored })
    return classic(me, planRun, empty)
  }
  set({ ignored, reason: null, blocked: null })

  let entries: GridEntry[] = list.candidates.map((meta) => ({ meta, ready: null }))
  const wanted = (picked && entries.find((e) => kind(e.meta) === kind(picked))?.meta.id) ?? entries[0].meta.id
  const show = () => {
    if (!entries.length) return
    const selected = get().stale ? wanted : (get().selected ?? wanted)
    replaceEntries(entries, { stale: false, selected: entries.some((e) => e.meta.id === selected) ? selected : entries[0].meta.id })
  }
  // 第一次打开：清单一到就按页面形状占位
  if (!get().stale) show()

  let failure: Extract<QuickLayoutResponse, { ok: false }> | null = null
  for (const meta of list.candidates) {
    let ready: GridEntry['ready'] = null
    /** 名称、行列、页高按出图后的最终版式（可能与清单里说的不同，id 不变） */
    let final = meta
    try {
      const res = await quickLayoutGridCandidate(me.job, meta.id, me.abort.signal)
      if (!live()) return
      if (!res.ok) {
        if (res.code === 'expired' || res.code === 'cancelled' || res.code === 'not_licensed')
          return refused(prepared, res, true, retried)
        failure ??= res
      } else {
        // 按发出去的那份记下哪些是整块参排的：落地与预览据此只挪框
        const rigid = new Set(prepared.body.panels.filter((p) => p.rigid).map((p) => p.key))
        const result = { ...res.result, panels: res.result.panels.map((p) => (rigid.has(p.key) ? { ...p, rigid: true } : p)) }
        const after = previewDocOf(useDocumentStore.getState().doc, result)
        const png = await fetchLayoutPreviewPng(canvasSegmentOf(after), me.abort.signal, undefined, PREVIEW_EDGE)
        if (!live()) return
        ready = { result, url: URL.createObjectURL(png), page: { w: after.page.w, h: after.page.h } }
        // 「推荐」是整张清单里定的，单个出图回包不改它
        final = { ...res.candidate, recommended: meta.recommended }
      }
    } catch {
      if (!live()) return
      failure ??= { ok: false, code: 'unavailable', replay_required: true }
    }
    // 某个候选失败就不列
    entries = ready ? entries.map((e) => (e.meta.id === meta.id ? { meta: final, ready } : e)) : entries.filter((e) => e.meta.id !== meta.id)
    if (ready || !get().stale) show()
    // 改勾选项前挑的那一种，可能出了图才认得出来：用户这会儿没另挑就选回它
    if (ready && picked && kind(final) === kind(picked) && get().selected === wanted) set({ selected: meta.id })
  }
  if (!entries.length && failure) {
    const why = failure
    await classic(me, planRun, () => (NO_FIT_CODES.includes(why.code) ? showEmpty(why.code, planRun.canvas) : fail(prepared, why)))
  }
}

/** 整轮作废的回包：过期 = 无声重列一次，取消 = 无声收起，其余说原因 */
function refused(
  prepared: PreparedPlan,
  res: Extract<QuickLayoutResponse, { ok: false }>,
  keepPick: boolean,
  retried: boolean,
): void {
  if (res.code === 'cancelled') return closeQuickLayoutGrid()
  if (res.code === 'expired' && !retried) return void refresh(keepPick, true)
  fail(prepared, res)
}

/**
 * 格子版一个都给不出时退回原来的排法（`/plan`）：成了就是唯一的候选（不起名字）。
 * 位图在这条链路里不动。没有可交给它的图 = `none`。
 */
async function classic(me: NonNullable<typeof run>, planRun: PlanRun, none: () => void): Promise<void> {
  const live = () => run === me && !me.abort.signal.aborted
  if (!planRun.involved.some(resizable)) return none()
  const prepared = preparePlan({ ...planRun, eligible: resizable, rigid: undefined })
  if (typeof prepared === 'string') return closeQuickLayoutGrid()
  me.prepared = prepared

  let res: QuickLayoutResponse
  try {
    // `grid`：告诉宿主这是格子版的退回路径——版面小到看不清时回失败（走空状态），不照给
    res = await quickLayoutPlan({ ...prepared.body, grid: true })
  } catch {
    res = { ok: false, code: 'unavailable', replay_required: true }
  }
  if (!res.ok) {
    if (live() && !NO_FIT_CODES.includes(res.code)) return fail(prepared, res)
    if (res.replay_required) prepared.replay(prepared.sentKeys)
    if (live()) showEmpty(res.code, planRun.canvas)
    return
  }
  let ready: GridEntry['ready'] = null
  try {
    if (live()) {
      const after = previewDocOf(useDocumentStore.getState().doc, res)
      const png = await fetchLayoutPreviewPng(canvasSegmentOf(after), me.abort.signal, undefined, PREVIEW_EDGE)
      if (live()) ready = { result: res, url: URL.createObjectURL(png), page: { w: after.page.w, h: after.page.h } }
    }
  } catch {
    // 预览出不来：当这一种没排成
  }
  // `/plan` 通过时 worker 停在候选上，而这里只是给人看：按现在的列表放回去
  prepared.replay(prepared.sentKeys)
  if (!live()) return
  if (!ready) return fail(prepared, { ok: false, code: 'unavailable' })
  const meta: QuickLayoutCandidateMeta = {
    id: 'classic',
    name_code: 'classic',
    recommended: false,
    renumber: false,
    page: res.page,
    columns: res.grid?.cols ?? 1,
    rows: res.grid?.rows ?? 1,
  }
  replaceEntries([{ meta, ready }], { stale: false, selected: meta.id, reason: null, blocked: null })
}

export function applyQuickLayoutCandidate(id: string): void {
  const { entries, stale } = get()
  const ready = !stale && entries?.find((e) => e.meta.id === id)?.ready
  const prepared = run?.prepared
  if (!ready || !prepared) return
  // 预览期间文档变了：旧方案不套，重新列
  if (prepared.isMoved()) {
    replaceEntries(null)
    void refresh(false)
    return
  }
  closeQuickLayoutGrid()
  landPlan(prepared, ready.result)
}
