import { artifactValidationIssue, ArtifactValidationError, adoptionGuardOf } from '@/lib/artifactValidation'
import { engineErrorMsg } from '@/lib/api'
import { figureOriginFor } from '@/lib/figureSnapshot'
import { captureProjectEpoch, type ProjectEpochGuard } from '@/lib/projectEpoch'
/**
 * 引擎渲染的**调度器**：把「什么时候麻烦 matplotlib」这件事从 React 里拿出来。
 *
 * 合并同一面板的连续请求（防抖）、立即发、本轮不发只占位、手势结束时定稿（flush）。
 * 同文件各变体轮流送到 worker；渲染态本身仍只在 `renderStore` 一份。
 *
 * 依赖方向是单向的：`store/actions` 与检查器调这里，这里只调 `renderStore` /
 * `documentStore`，**绝不 import `actions`**（否则只是把 actions ↔ useEngineSync 那个
 * 两节点环换成三节点环）。`hooks/useEngineSync` 只剩订阅与生命周期装配。
 */
import { useDocumentStore } from '@/store/documentStore'
import { hasRenderVariant, panelRender, renderEpoch, renderKeyOf, renderRequestIdentity, useRenderStore, type PanelRender } from '@/store/renderStore'
import type { PanelChartState, PanelObject } from '@/types/document'
import type { RenderPurpose } from '@/lib/renderPurpose'

/** 文字/数值输入合并成一次渲染的窗口；颜色、开关、拖动结束走 immediate */
export const DEBOUNCE_MS = 300

/**
 * 连续调整期间的预览 dpi。**只给含图像（imshow 等）的面板**：实测那里
 * 200→100 让一次渲染的往返降 16%、SVG 体积降 75%；纯矢量面板上耗时与字节数
 * 完全相同（docs/perf-baseline.md 补测两张表），给了只会白白让图变糊。
 * 定稿（immediate / flushRender）永远用默认 dpi。
 */
export const INTERACTIVE_PREVIEW_DPI = 100

/**
 * 防抖计时器按**面板**索引，不按变体：连着改同一个值会走出一串变体键，
 * 按变体存的话每个中间值都会在 300ms 后各渲染一次（打十个字 = 十次渲染）。
 * 也不能按文件——同文件的两个副本各调各的，互相取消就会有一个永远渲染不出来。
 */
const timers = new Map<string, number>()
/** 面板 → 它的文件：「停止」要按文件取消该文件各面板已排的防抖计时器 */
const timerFiles = new Map<string, string>()

// workerd 会把同一 stem 排队中的 render 合并成最后一条（ADR 0004）。
// 画布上不同副本却都要拿到自己的 SVG + manifest。按文件轮流发送，等候位按完整
// 变体键去重；不同文件之间、独立的 chart 操作之间不互等。
type RenderJob = { reservation: PanelRender; loadSeq: number; send: () => Promise<void> }
const sending = new Map<string, { owner: ProjectEpochGuard; active: string; waiting: Map<string, RenderJob> }>()

function liveVariant(fileId: string, key: string) {
  return hasRenderVariant(useDocumentStore.getState().doc.objects, fileId, key)
}

async function sendVariant(fileId: string, key: string, owner: ProjectEpochGuard, job: RenderJob) {
  const current = sending.get(fileId)
  if (current?.owner.still()) {
    // 同键的定稿仍交给 renderStore 的 busy/queued 合并，第一次调用等到整条链完成。
    if (key === current.active) return job.send()
    const { byKey } = useRenderStore.getState()
    for (const [k, old] of current.waiting) if (old.reservation !== byKey[k]) current.waiting.delete(k)
    // 同一面板连续拖动：旧值已经没人用时，立即送出新值，让 worker 合并过时请求。
    if (current.waiting.size || liveVariant(fileId, current.active)) {
      current.waiting.set(key, job)
      return
    }
  }
  const first = job.send()
  if (useRenderStore.getState().byKey[key]?.status !== 'rendering') return first
  const queue = { owner, active: key, waiting: new Map<string, RenderJob>() }
  sending.set(fileId, queue)
  try {
    await first
    for (const [nextKey, next] of queue.waiting) {
      if (!owner.still() || sending.get(fileId) !== queue) break
      queue.waiting.delete(nextKey)
      const store = useRenderStore.getState()
      // 占位已被撤销或替换（源失效、重建、prune 等），旧请求不能再发。
      if (store.byKey[nextKey] !== next.reservation || store.stopped[fileId]) continue
      // 等待期间副本可能被改动、删除或切到别的画布。只要仍有任一个副本用这一版就要画。
      if (next.loadSeq !== useDocumentStore.getState().loadSeq || !liveVariant(fileId, nextKey)) {
        store.patch(nextKey, { wantPatches: null })
        continue
      }
      queue.active = nextKey
      await next.send()
    }
  } finally {
    if (sending.get(fileId) === queue) sending.delete(fileId)
  }
}

/** 该面板的图里有没有位图元素（imshow / 图片）——降质预览只对它们有收益 */
function hasImageElement(panel: PanelObject): boolean {
  // 走 panelRender：变体刚换、自己那份还没画出来时退回文件最近那份。
  // 元素构成不随 override 的取值变化，用哪个变体的 manifest 判断都一样
  const manifest = panelRender(useRenderStore.getState(), panel)?.manifest
  return !!manifest?.elements.some((el) => el.role === 'image')
}

/**
 * 渲染策略。**与历史无关**——无论选哪个，文档改动都已经经过
 * documentStore.commit 进了历史；这里决定的只是「什么时候麻烦 matplotlib」。
 *
 *   immediate  立刻发（定稿：松手、颜色定稿、枚举、撤销/重做）
 *   defer      防抖 300ms 后发（打字、连续数值输入）
 *   none       **本轮完全不发**，只登记 wantPatches 占位；由 flushRender
 *              在手势结束时定稿。假实时的 scrub / 取色走这条：拖动期间
 *              画面由 SVG 局部预览负责，matplotlib 一次都不用跑。
 *
 * `none` 必须照样写 wantPatches：syncEngine 的跳过判据就是它，不占位的话
 * 同步 effect 会立刻替这次改动发一次 immediate 渲染——比不加策略还糟。
 */
export type RenderPolicy = 'immediate' | 'defer' | 'none'

const policyOf = (p: boolean | RenderPolicy | undefined): RenderPolicy =>
  p === true ? 'immediate' : p === false || p == null ? 'defer' : p

// 变体键包含每次编辑的值，单靠同键 busy 不能限制同一面板的连续定稿。
// 一个面板只保留正在执行的一次和最后一个待发任务，不阻塞其他面板。
type Pending = { key: string; run: () => void }
type Active = { key: string; fileId: string; epoch: number; load: number; next?: Pending }
const active = new Map<string, Active>()
const timerKeys = new Map<string, { key: string; epoch: number }>()

function panelRequests(panel: PanelObject, key: string) {
  const { get, patch, render } = useRenderStore.getState()
  const { id, fileId } = panel
  const epoch = renderEpoch()
  const load = useDocumentStore.getState().loadSeq

  const send: typeof render = async (...args) => {
    if (epoch !== renderEpoch() || load !== useDocumentStore.getState().loadSeq) return
    const running = active.get(id)
    if (running?.epoch === epoch && running.load === load && running.fileId === fileId && get(running.key).status === 'rendering') {
      // 同键的低清 → 定稿、后台 → 前台仍由 renderStore 自己合并。
      if (running.key === key) return render(...args)
      const reservation = get(key)
      running.next = { key, run: () => {
        if (get(key) === reservation && !useRenderStore.getState().stopped[fileId]) void send(...args)
      } }
      return
    }
    const request = render(...args)
    if (get(key).status !== 'rendering') return request
    const owner: Active = { key, fileId, epoch, load }
    active.set(id, owner)
    try {
      await request
    } finally {
      if (active.get(id) === owner) {
        active.delete(id)
        owner.next?.run()
      }
    }
  }
  return { get, patch, render: send }
}

/** 同一变体可能仍被另一画布引用，按所有活面板一起判断。 */
export function pruneScheduledRenders(live: Set<string>) {
  for (const [id, timer] of timerKeys) {
    if (timer.epoch !== renderEpoch() || !live.has(timer.key)) cancelScheduledRender(id)
  }
  for (const running of active.values()) {
    if (running.next && !live.has(running.next.key)) running.next = undefined
  }
}

/** 取消该面板挂起的防抖渲染（占位的 wantPatches 不动——那是同步器的跳过判据）。 */
export function cancelScheduledRender(panelId: string): void {
  window.clearTimeout(timers.get(panelId))
  timers.delete(panelId)
  timerFiles.delete(panelId)
  timerKeys.delete(panelId)
  const running = active.get(panelId)
  if (running) running.next = undefined
}

/**
 * 用户点「停止」：先撤掉这个文件各面板已排的防抖渲染，再停构建（`renderStore.stopBuild`）。
 * 只停 store 的话，停止之后到点的计时器会调 `render()`、清掉「已停止」并把脚本重新跑起来。
 * 占位的 wantPatches 不动——同步器据此不会替用户重发。调度 / 取消归本模块，所以入口放在这里。
 */
export function stopBuildOf(fileId: string): void {
  for (const [panelId, file] of [...timerFiles]) if (file === fileId) cancelScheduledRender(panelId)
  sending.delete(fileId)
  useRenderStore.getState().stopBuild(fileId)
}

/** 有没有面板还挂着防抖计时器（测试与诊断用；产品路径不读它）。 */
export function hasScheduledRender(panelId: string, key?: string): boolean {
  const timer = timerKeys.get(panelId)
  const running = active.get(panelId)
  const scheduled = timer?.epoch === renderEpoch() ? timer.key
    : running?.epoch === renderEpoch() ? running.next?.key : undefined
  return scheduled !== undefined && (key === undefined || scheduled === key)
}

/**
 * 请求渲染。同一面板的连续请求会被合并：debounce 期内只保留最后一次，
 * 真正发出后由 renderStore 的 busy/queued 再兜一层。
 */
export function requestRender(
  panel: PanelObject,
  immediate: boolean | RenderPolicy = false,
  /** 同步器给「顺手补渲染」的邻居图标 `neighbour`（后端不让它挤掉前台会话）；其余一律缺省 foreground。 */
  purpose: RenderPurpose = 'foreground',
) {
  const policy = policyOf(immediate)
  const key = renderKeyOf(panel)
  const store = panelRequests(panel, key)
  const origin = figureOriginFor(panel)
  const guard = origin === undefined ? adoptionGuardOf(panel) : undefined
  const want = renderRequestIdentity(panel.overrides, panel.chart, panel.chartSource, origin, panel.chartFrame?.renderProfile)
  cancelScheduledRender(panel.id)
  const issue = origin === undefined ? artifactValidationIssue(panel) : null
  if (issue) {
    store.patch(key, { fileId: panel.fileId, status: 'error', code: 'artifact_source_unavailable',
      error: engineErrorMsg(new ArtifactValidationError(issue)), stale: true, manifest: null,
      svg: null, svgBytes: 0, lastPatches: null, wantPatches: want })
    return
  }
  // 值没变就别写 store：patch() 会换掉 byKey 的引用，把依赖它的 effect
  // 全部重跑一遍——白白多一轮渲染，也是同步循环的燃料
  if (store.get(key).wantPatches !== want) {
    store.patch(key, { fileId: panel.fileId, wantPatches: want, ...(guard ? { artifactValidation: guard } : {}) })
  }
  if (policy === 'none') return

  // 防抖那一路是「还在调」，可以先给一张低清；immediate 是定稿，永远默认 dpi
  const dpi = policy !== 'defer' || !hasImageElement(panel) ? undefined : INTERACTIVE_PREVIEW_DPI
  const snapshot = panel.chart || panel.chartSource !== undefined || origin !== undefined ? JSON.parse(want) as { patches: unknown[]; chart?: PanelChartState; chart_source?: PanelObject['chartSource']; figure_origin?: PanelObject['figureOrigin'] } : null
  const patches = snapshot?.patches ?? panel.overrides
  const chart = snapshot?.chart
  const chartSource = snapshot?.chart_source
  const fileId = panel.fileId
  // 计算图表的坐标合同随面板走（/1 面板 undefined，身份与请求形状不变）
  const renderProfile = panel.chartFrame?.renderProfile
  // 项目代际在**排渲染这一刻**取：防抖窗口里切了项目的话，到点那一次整个作废
  const epoch = renderEpoch()
  const owner = captureProjectEpoch(renderEpoch)
  const loadSeq = useDocumentStore.getState().loadSeq
  const reservation = store.get(key)
  const render = store.render
  const fire = () => {
    timers.delete(panel.id)
    timerKeys.delete(panel.id)
    timerFiles.delete(panel.id)
    if (!owner.still()) return
    const entry = useRenderStore.getState().byKey[key]
    if (loadSeq !== useDocumentStore.getState().loadSeq) {
      if (entry === reservation) useRenderStore.getState().patch(key, { wantPatches: null })
      return
    }
    if (!entry || (entry !== reservation && entry.code === 'artifact_source_unavailable')) return
    // 前台请求的调用形状一字不变（只有邻居补渲染多一个实参）
    const send = () => (origin !== undefined
      ? render(fileId, patches, dpi, policy, epoch, undefined, purpose, chart, chartSource, snapshot!.figure_origin)
      : chartSource !== undefined
      ? render(fileId, patches, dpi, policy, epoch, guard, purpose, chart, chartSource, undefined, renderProfile)
      : chart
      ? render(fileId, patches, dpi, policy, epoch, guard, purpose, chart, undefined, undefined, renderProfile)
      : purpose === 'foreground'
      ? render(fileId, patches, dpi, policy, epoch, guard)
      : render(fileId, patches, dpi, policy, epoch, guard, purpose))
    if (chart) void send()
    else void sendVariant(fileId, key, owner, { reservation: entry, loadSeq, send })
  }
  if (policy === 'immediate') fire()
  else {
    timers.set(panel.id, window.setTimeout(fire, DEBOUNCE_MS))
    timerFiles.set(panel.id, panel.fileId)
    timerKeys.set(panel.id, { key, epoch })
  }
}

/**
 * 立刻冲刷该面板挂起的渲染，并保证最终那张是定稿质量（松开滑块、退出输入框）。
 *
 * 两件事都必须做：挂起的那次直接发出去；已经画完但用的是降质 dpi 的，
 * 补一张默认 dpi 的——否则用户手一松，图就永远停在临时低清上。
 */
export function flushRender(panelId: string) {
  // 按 id 从文档里现取，不信调用方手里那份：事件处理器闭包里的 panel 可能是
  // 上一帧的，拿它的 overrides 去渲染就等于把刚改的那一版丢了（而挂起的
  // 计时器已经被清掉，同步器又因为 wantPatches 相等而跳过 → 永远画不出来）
  const panel = useDocumentStore.getState().doc.objects.find((o) => o.id === panelId)
  if (panel?.type !== 'panel') return
  const store = useRenderStore.getState()
  cancelScheduledRender(panelId)
  const want = renderRequestIdentity(panel.overrides, panel.chart, panel.chartSource, figureOriginFor(panel), panel.chartFrame?.renderProfile)
  const state = store.get(renderKeyOf(panel))
  // 判据是「这一版还没画出来」，不是「有没有挂起的计时器」。
  // 旧实现只看计时器：render:'none' 的手势（scrub / 取色）压根不设计时器，
  // 松手时就会一声不响地什么都不做——占位的 wantPatches 还挡着同步器，
  // 结果是用户改完之后**永远等不到那张定稿图**。
  if (state.lastPatches !== want) {
    requestRender(panel, 'immediate')
    return
  }
  // 已经是这一版了：只有「现在这张是拖动期的低清」才需要补一张定稿
  if (state.previewDpi != null) {
    requestRender(panel, 'immediate')
  }
}
