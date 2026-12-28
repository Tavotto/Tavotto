/**
 * 投稿核对的**落地**（ADR 0216，高级功能 `submission-pack`）。计算都在后端（`/api/pro/submission-check/plan`，**只算不写**）；
 * 这里只做四件事：收集每块画布、发请求、回来核对「画布还是出发时那样」、逐块画布 commit。
 *
 * 纪律照一键排版（`quickLayoutActions`）：
 *
 * * **一块画布一条历史**：撤销历史本来就是每块画布各一份（ADR 0216 §三）。改到的每块画布各记一条「投稿核对」，
 *   不在当前打开的画布走 `commitCanvas`，切过去 ⌘Z 照常撤回。
 * * **等待期间文档被改过就丢弃**：发请求前记下每块画布的对象与页面，回来对不上就不写，并把共享 worker 按此刻的覆盖重放
 *   （后端通过时 worker 停在候选上）。
 * * **出发前先让存档预览的图真跑一遍**（`settleArchivedFigures`）：重开后面板只挂存档预览，后端第一次真跑会让存档作废并从面板摘掉——
 *   那是核对自己引起的文档变化，要在取「出发时的样子」之前落定，否则被当成「核对途中被改」（#2866）。
 * * **失败什么都不改**：一句话，不弹窗、不报红；请求抛了 / 形状不对是「不知道」，同样重放。
 * * **这里没有任何权益判断**：置灰只是画法，权威在后端（`engine/submissioncheck.licensed`）。
 * * 「逐条一键改」= 把那一条的稳定 id 放进 `accept` 再算一次（只给某块画布：`<id>@<画布 id>`）；每点一次多一条历史。
 */
import { create } from 'zustand'
import { msg, type UiMessage } from '@/i18n'
import {
  submissionCheckPlan,
  type SubmissionCheckRequest,
  type SubmissionCheckRequirement,
  type SubmissionCheckResponse,
} from '@/lib/api'
import { effectiveOverride } from '@/lib/effectiveOverride'
import { engineTransport } from '@/lib/engineTransport'
import { hasFigureSnapshotPreview } from '@/lib/figureSnapshotPreview'
import { resolveCheckSpec, type SpecBinding } from '@/lib/specBinding'
import { isSubLabel } from '@/lib/stylePresets'
import { isOutOfLimit } from '@/lib/submitRows'
import { singleFigureAsPage } from '@/lib/singleExportDoc'
import { singleFigureOf } from '@/lib/figuresOf'
import { docToCanvas, type CanvasData, type CanvasObject, type FigureDocument, type PanelObject, type TextObject } from '@/types/document'
import { useDocumentStore } from './documentStore'
import { useLicenseStore } from './licenseStore'
import { useProfileStore } from './profileStore'
import { fullBoxOf, landPanelResult, resizable, runQuickLayoutToWidth } from './quickLayoutActions'
import { useSelectionStore } from './selectionStore'
import { useUiStore } from './uiStore'
import { requestRender } from './renderScheduler'
import { exactPanelManifest, renderKeyOf, useRenderStore } from './renderStore'

export type SubmitPhase = 'setup' | 'running' | 'result'

/** 这次按哪本期刊核对：选择器给的绑定（v1 规则 + 叠上的 v2 事实），规范由它解析 */
export interface SubmitJournal {
  id: string
  label: string
  binding: SpecBinding
}

/** 每块画布这次怎么样：准备不了的（`reason`）不发给后端或被后端跳过 */
export interface SubmitCanvas {
  id: string
  name: string
  /** 出发时的页宽（mm）：结果里「宽 81.3 → 89 mm」的左边 */
  fromW: number
  skipped?: SubmitSkipReason
}

export type SubmitSkipReason = 'empty' | 'not_editable' | 'native' | 'duplicate' | 'render_failed'

/** 「需要你确认」每条的处理：fixed = 点了一键改并改成了，acked = 看过了不改 */
export type SubmitDone = Record<string, 'fixed' | 'acked'>

export type SubmitFailure = 'stale' | 'failed' | 'not_licensed' | 'unavailable' | 'journal_unknown' | 'nothing'

interface SubmitState {
  open: boolean
  /** 从哪里打开的：从导出对话框进来的，关掉（「关闭」/ ✕ / Esc / 「取消」）回到导出对话框 */
  from: 'export' | null
  phase: SubmitPhase
  journal: SubmitJournal | null
  /** 请求在路上（第一次核对或某一条的按钮） */
  busy: boolean
  /** 正在算的那一条（按钮转圈）；第一次核对是 null */
  pendingId: string | null
  canvases: SubmitCanvas[]
  requirements: SubmissionCheckRequirement[]
  done: SubmitDone
  failure: SubmitFailure | null
  /** 每次发请求 / 停止 +1：回来时对不上 = 被停止或被新一轮取代，结果丢弃 */
  seq: number
}

const INITIAL: Omit<SubmitState, 'open' | 'from' | 'seq'> = {
  phase: 'setup',
  journal: null,
  busy: false,
  pendingId: null,
  canvases: [],
  requirements: [],
  done: {},
  failure: null,
}

export const useSubmitStore = create<SubmitState>(() => ({ ...INITIAL, open: false, from: null, seq: 0 }))

const hist = (): UiMessage => msg('history.submissionCheck', undefined, 'workspace')
const same = (v: unknown): string => JSON.stringify(v ?? null)

/**
 * 「画布还是出发时那样」的比对键：这块画布上用户的内容 = 全部对象（去掉保存链写回的回执）+ 页面。
 *
 * 面板上的 `figureSnapshot` / `chartSource` 是**自动保存的回执**（`mergeSavedDocumentSources` 在保存响应回来时合进对象），
 * 不是用户编辑，也不进撤销历史。顶栏还写着「正在保存…」时开始核对，那次保存的回执恰好在计划请求在路上时回来，
 * 整个对象 JSON 就对不上了：第一次必报「核对途中画布被改过」，回执合入后再点才过（#2919）。
 * 只去掉这两个回执字段；覆盖、位置、尺寸、文字、页面、图表模型等用户内容一个都不放宽——真改过照样报。
 */
function contentKey(c: Pick<CanvasData, 'objects' | 'page'>): string {
  return same({
    objects: c.objects.map((o) => {
      if (o.type !== 'panel' || (o.figureSnapshot === undefined && o.chartSource === undefined)) return o
      const { figureSnapshot: _f, chartSource: _c, ...rest } = o
      return rest
    }),
    page: c.page,
  })
}

/** 打开对话框：期刊默认取当前画布绑定的那本（没绑定 = 只突出「选一本期刊」） */
export function openSubmitDialog(from: 'export' | null = null): void {
  const doc = useDocumentStore.getState().doc
  const ref = doc.profile?.journalRef
  useSubmitStore.setState({
    open: true,
    from,
    ...INITIAL,
    journal: ref && doc.profile ? { id: ref.id, label: ref.label, binding: structuredClone(doc.profile) } : null,
  })
}

/**
 * 关掉对话框。从导出对话框进来的，默认回到导出对话框（上一级）；只有存好之后点「完成」（`toParent: false`）才整个收起。
 */
export function closeSubmitDialog(opts: { toParent?: boolean } = {}): void {
  const s = useSubmitStore.getState()
  if (s.busy) return
  const back = s.from === 'export' && opts.toParent !== false
  useSubmitStore.setState({ open: false, from: null, ...INITIAL })
  if (back) useUiStore.getState().setExportOpen(true)
}

/** 「停止」：还在路上的那一次回来后丢弃（worker 照样重放），回到起步页；已写进项目的改动留着，可撤销 */
export function stopSubmitCheck(): void {
  const s = useSubmitStore.getState()
  useSubmitStore.setState({ seq: s.seq + 1, busy: false, pendingId: null, phase: s.phase === 'running' ? 'setup' : s.phase })
}

export function setSubmitJournal(journal: SubmitJournal | null): void {
  if (useSubmitStore.getState().busy) return
  useSubmitStore.setState({ journal, phase: 'setup', canvases: [], requirements: [], done: {}, failure: null })
}

/** 回到起步页（「停止」/「换一本期刊」）：已写进项目的改动留着，可撤销 */
export function backToSetup(): void {
  if (useSubmitStore.getState().busy) return
  useSubmitStore.setState({ phase: 'setup', canvases: [], requirements: [], done: {}, failure: null })
}

/** 看着像子图标签的一个字母（`a` / `(a)` / `A.`）：`isSubLabel` 只认 `(a)`，其余认不出归属 */
const LABEL_LIKE = /^\(?[a-z]\)?\.?$/i

/** 当前全部画布（激活画布取 `doc`：`canvases` 里那份只是最后同步的快照） */
function allCanvases(): CanvasData[] {
  const s = useDocumentStore.getState()
  return s.canvases.map((c) => (c.id === s.activeCanvasId ? docToCanvas(s.doc, c.id) : c))
}

/** 换算只动这些：框与随框缩放的长度量。别的字段（尤其保存链刚写回的回执）不从发出去的那一份抄回文档 */
const GEOMETRY = ['x', 'y', 'w', 'h', 'crop', 'sizePt', 'padding', 'borderPt', 'strokePt', 'dashPattern', 'cornerRadius', 'baselineOffsetPt'] as const
function geometryOf(o: CanvasObject | undefined): Partial<CanvasObject> {
  if (!o) return {}
  const from = o as unknown as Record<string, unknown>
  return structuredClone(Object.fromEntries(GEOMETRY.filter((k) => from[k] !== undefined).map((k) => [k, from[k]])))
}

/** 核对、导出、报告、缩略图看的那一份：单图编辑的画布按图本身的尺寸，排版画布原样（ADR 0216 修订 2026-12-26） */
export function submitView<T extends Pick<FigureDocument, 'page' | 'objects' | 'pageView' | 'framePad' | 'framePadTight'>>(c: T): T {
  const single = singleFigureOf(c)
  return single ? singleFigureAsPage(c, exactPanelManifest(useRenderStore.getState(), single)) : c
}

interface Prepared {
  /** 发出去的那一份（`submitView`）：回来只在它有变化时才写进文档 */
  view: CanvasData
  /** `view` 是换算出来的（单图画布）：写回时文档先换到同一份几何 */
  rescaled: boolean
  body: SubmissionCheckRequest['canvases'][number]
  /** 出发时的对象与页面：回来按它比 */
  b0: string
}

function prepare(raw: CanvasData): Prepared | SubmitSkipReason {
  const c = submitView(raw)
  const shown = c.objects.filter((o) => !o.hidden)
  const panels = shown.filter((o): o is PanelObject => o.type === 'panel')
  if (!panels.length) return 'empty'
  // 画布上每张图都得能改（脚本出图、没旋转 / 翻转、不是位图 / native、没锁）：有一张不行，这块画布这次先不带
  if (!panels.every((p) => resizable(p) && !p.locked)) return 'not_editable'
  const texts = shown.filter((o): o is TextObject => o.type === 'text')
  return {
    view: c,
    rescaled: c !== raw,
    b0: contentKey(raw),
    body: {
      key: c.id,
      page: { w: c.page.w, h: c.page.h },
      canvas_texts: texts.map((t) => ({
        size_pt: t.sizePt,
        family: t.sourceFont?.family ?? null,
        panel_label: isSubLabel(t),
        // 编号写法（ADR 0218）：只送编号自己的字与粗细，别的画布文字照旧不送内容
        ...(isSubLabel(t) ? { label: t.text.trim(), bold: !!t.bold } : {}),
      })),
      canvas_labels_known: texts.every((t) => isSubLabel(t) || !LABEL_LIKE.test(t.text.trim())),
      only_figure: shown.length === 1,
      panels: panels.map((p) => ({ key: p.id, id: p.fileId, patches: p.overrides, box: fullBoxOf(p) })),
    },
  }
}

/** 共享 worker 按这些画布上的图**此刻**的覆盖重放（后端通过 / 不知道时 worker 停在候选上） */
function replay(ids: Iterable<string>): void {
  const want = new Set(ids)
  for (const c of allCanvases()) {
    if (!want.has(c.id)) continue
    for (const o of c.objects) if (o.type === 'panel') requestRender(o, true)
  }
}

/** 等存档预览的图真跑一遍的最长时间（与一键排版等第一张图同一档） */
const SETTLE_MS = 30_000

/**
 * 重开后面板只挂着存档预览（ADR 0013 §6：重开不自动执行脚本）。点「开始」后后端第一次真跑脚本，会让它们的存档作废并从面板上摘掉
 * （`invalidateFigureSnapshots`，经 `figure.snapshot_invalidated`）——文档确实变了，但是核对自己引起的，不是用户改了画布。
 * 出发前先让这几张图真跑一遍、等存档摘掉、再等派生写回（原生图幅同步）落定，之后取出发时的样子才稳。返回 false = 等待期间换了文档。
 */
async function settleArchivedFigures(ctx: { documentId: string; loadSeq: number }): Promise<boolean> {
  const sameDoc = () => {
    const now = useDocumentStore.getState()
    return now.loadSeq === ctx.loadSeq && now.documentId === ctx.documentId
  }
  const archived = (): PanelObject[] =>
    allCanvases().flatMap((c) => {
      if (typeof prepare(c) === 'string') return []
      return c.objects.filter((o): o is PanelObject => o.type === 'panel' && !o.hidden && hasFigureSnapshotPreview(o))
    })
  const pending = archived()
  if (!pending.length) return true
  const ids = new Set(pending.map((p) => p.id))
  const settled = (): boolean =>
    allCanvases()
      .flatMap((c) => c.objects)
      .filter((o): o is PanelObject => o.type === 'panel' && ids.has(o.id))
      .every((o) => {
        const render = useRenderStore.getState()
        const status = render.byKey[renderKeyOf(o)]?.status
        if (status === 'error') return true
        // 存档摘掉只说明脚本开始跑了（`figure.snapshot_invalidated` 在用户代码起跑时就发），请求的那次渲染还在途中就不算落定：
        // 它回来时原生图幅写回才会发生，必须等它进入终态
        if (status === 'rendering') return false
        return !hasFigureSnapshotPreview(o) || !!exactPanelManifest(render, o)
      })
  for (const p of pending) requestRender(p, true)
  if (!settled()) {
    await new Promise<void>((resolve) => {
      const timer = setTimeout(() => {
        unsubscribe()
        resolve()
      }, SETTLE_MS)
      const check = () => {
        if (!settled()) return
        clearTimeout(timer)
        unsubscribe()
        resolve()
      }
      const unsubs = [useRenderStore.subscribe(check), useDocumentStore.subscribe(check)]
      const unsubscribe = () => unsubs.forEach((u) => u())
    })
  }
  // 渲染回来后，同步器在下一轮 effect 里按新图幅静默写回面板尺寸：等它们写完（连着两次取样一样）再取出发时的样子
  let last = ''
  for (let i = 0; i < 5; i++) {
    if (!sameDoc()) return false
    const now = same(allCanvases().map((c) => ({ objects: c.objects, page: c.page })))
    if (now === last) break
    last = now
    await new Promise<void>((resolve) => setTimeout(resolve, 0))
  }
  return sameDoc()
}

/**
 * 算一次并落地。`accept` = 这次用户点了哪几条（第一次核对为空：只落判过的那些）。
 * 返回 null = 写好了；否则是为什么没写（文档一个字没动）。
 */
export async function runSubmitCheck(accept: string[] = [], pendingId: string | null = null): Promise<SubmitFailure | null> {
  const st = useSubmitStore.getState()
  if (st.busy || !st.journal) return 'failed'
  const journal = st.journal
  if (engineTransport()) return fail('failed')
  const doc0 = useDocumentStore.getState()
  const ctx = { documentId: doc0.documentId, loadSeq: doc0.loadSeq }
  const collect = () => {
    const all = allCanvases()
    const prepared = new Map<string, Prepared>()
    const skipped = new Map<string, SubmitSkipReason>()
    for (const c of all) {
      const p = prepare(c)
      if (typeof p === 'string') skipped.set(c.id, p)
      else prepared.set(c.id, p)
    }
    return { all, prepared, skipped }
  }
  if (!collect().prepared.size) return fail('nothing')
  const profile = resolveCheckSpec(journal.binding, useProfileStore.getState().catalog()).profile
  const first = st.phase !== 'result'
  const seq = st.seq + 1
  useSubmitStore.setState({ seq, busy: true, pendingId, failure: null, ...(first ? { phase: 'running' as const } : {}) })
  const stopped = () => useSubmitStore.getState().seq !== seq
  try {
    // 重开后的图只挂着存档预览，后端第一次真跑脚本会让存档作废、从面板上摘掉（`invalidateFigureSnapshots`）：
    // 这是核对自己引起的、文档合法的变化，不是「核对途中被改」。所以出发前先让它们真跑一遍、落定，再取出发时的样子
    const settled = await settleArchivedFigures(ctx)
    if (stopped()) return 'stale'
    if (!settled) return fail('stale', first)
    const { all, prepared, skipped } = collect()
    if (!prepared.size) return fail('nothing', first)
    const body: SubmissionCheckRequest = {
      journal_id: journal.id,
      profile,
      accept,
      canvases: [...prepared.values()].map((p) => p.body),
    }
    const sent = [...prepared.keys()]
    let res: SubmissionCheckResponse | null = null
    try {
      res = await submissionCheckPlan(body)
    } catch {
      res = null // 不知道：服务端可能已通过、worker 停在候选上，下面一律重放
    }
    const now = useDocumentStore.getState()
    const sameLoad = now.loadSeq === ctx.loadSeq && now.documentId === ctx.documentId
    if (stopped()) {
      if (sameLoad) replay(sent)
      return 'stale'
    }
    if (!res) {
      if (sameLoad) replay(sent)
      return fail('failed', first)
    }
    if (!res.ok) {
      if (res.replay_required && sameLoad) replay(sent)
      if (res.code === 'not_licensed') void useLicenseStore.getState().load()
      return fail(
        res.code === 'not_licensed' ? 'not_licensed' : res.code === 'unavailable' ? 'unavailable' : res.code === 'journal_unknown' ? 'journal_unknown' : 'failed',
        first,
      )
    }
    // 返回里出现没发过的画布 / 图 = 不合规，整份作废
    const sentPanels = new Map([...prepared].map(([id, p]) => [id, new Set(p.body.panels.map((x) => x.key))]))
    if (res.canvases.some((c) => !sentPanels.get(c.key) || c.figures.some((f) => !sentPanels.get(c.key)!.has(f.key)))) {
      if (sameLoad) replay(sent)
      return fail('failed', first)
    }
    // ---- 回来之后：这次用到的每一块画布都还是出发时那一份，才写 ----
    const moved =
      !sameLoad ||
      now.txn != null ||
      allCanvases().some((c) => prepared.has(c.id) && contentKey(c) !== prepared.get(c.id)!.b0) ||
      useSubmitStore.getState().journal !== journal
    if (moved) {
      if (sameLoad) replay(sent)
      return fail('stale', first)
    }
    const store = useDocumentStore.getState()
    for (const c of res.canvases) {
      // landPanelResult 写的是「等新图回来再按 native 换算」的过渡框（w = 整图框 × 旧 native / 新尺寸）：
      // 不在当前打开的画布这会儿不重画，打开着的也要等重画回来；这期间保存，导出会照过渡框摆、新图越出页面。
      // 所以每块画布都直接把 native 记成新尺寸，框就是最终的整图框；重画回来 native 若有出入，照常按比例同步。
      const { view, rescaled } = prepared.get(c.key)!
      const near = (a: number, b: number) => Math.abs(a - b) < 1e-3
      const untouched = (f: (typeof c.figures)[number]) => {
        const obj = view.objects.find((o) => o.id === f.key)
        return obj?.type === 'panel' && same(obj.overrides) === same(f.patches) && fullBoxOf(obj).every((v, i) => near(v, f.box[i]))
      }
      // 换算成图幅大小本身不算改动：结果和发出去的那一份一样就不写，不留一条「什么都没变」的历史
      if (rescaled && near(view.page.w, c.page.w) && near(view.page.h, c.page.h) && c.figures.every(untouched)) continue
      store.commitCanvas(c.key, hist(), (d) => {
        // 单图画布：结果是按图幅给的，先把文档换到同一份几何，再落这次的改动
        if (rescaled) {
          const placed = new Map(view.objects.map((o) => [o.id, o]))
          for (const o of d.objects) Object.assign(o, geometryOf(placed.get(o.id)))
          d.page.w = view.page.w
          d.page.h = view.page.h
        }
        for (const f of c.figures) {
          const obj = d.objects.find((o) => o.id === f.key)
          if (obj?.type !== 'panel') continue
          // 这张图没被改（覆盖与整图框都和出发时一样）就不碰：换一个等值的新数组也算一次改动，会多出一条空历史
          const box = fullBoxOf(obj)
          if (same(obj.overrides) === same(f.patches) && box.every((v, i) => Math.abs(v - f.box[i]) < 1e-6)) continue
          {
            const size = effectiveOverride(f.patches as PanelObject['overrides'], 'figure', 'size_mm')?.value
            if (Array.isArray(size) && typeof size[0] === 'number' && typeof size[1] === 'number' && size[0] > 0 && size[1] > 0) {
              obj.nativeW = size[0]
              obj.nativeH = size[1]
            }
          }
          landPanelResult(d, obj, f.patches, f.box)
        }
        if (d.page.w !== c.page.w) d.page.w = c.page.w
        if (d.page.h !== c.page.h) d.page.h = c.page.h
      })
    }
    // worker 停在候选上：按落地后的覆盖重放（改过的出新图，没改的回到出发时）
    replay(sent)
    for (const s of res.skipped) skipped.set(s.key, (s.reason as SubmitSkipReason) || 'render_failed')
    const names = new Map(all.map((c, i) => [c.id, c.name || String(i + 1)]))
    const prev = useSubmitStore.getState()
    const fromW = new Map(prev.canvases.map((c) => [c.id, c.fromW]))
    useSubmitStore.setState({
      phase: 'result',
      canvases: all.map((c) => ({
        id: c.id,
        name: names.get(c.id) ?? '',
        // 第一次核对时的页宽留着：后面再点按钮，左列仍说「81.3 → 89 mm」
        fromW: fromW.get(c.id) ?? submitView(c).page.w,
        ...(skipped.has(c.id) ? { skipped: skipped.get(c.id) } : {}),
      })),
      requirements: res.requirements,
      done: settleDone(prev.done, accept, res.requirements),
    })
    return null
  } finally {
    if (!stopped()) useSubmitStore.setState({ busy: false, pendingId: null })
  }
}

/**
 * 用户点过、这次**每块画布都**改成了的那几条记 fixed（之后再算一次它变成「已满足、没按钮」时仍显示「已改」）。
 * 只改成了一部分（另一块画布上有改不了的画布级文字之类，后端回 confirm）不记：那条留在「需要你确认」，按图点名哪几张还没成。
 */
function settleDone(prev: SubmitDone, accept: string[], reqs: SubmissionCheckRequirement[]): SubmitDone {
  const next = { ...prev }
  const clicked = new Set(accept.map((a) => a.split('@')[0]))
  for (const r of reqs) {
    if (!clicked.has(r.id)) continue
    const per = r.per_canvas.filter((pc) => pc.state !== 'not_applicable')
    if (per.some((pc) => pc.state === 'fixed') && per.every((pc) => pc.state === 'fixed' || pc.state === 'pass')) {
      next[r.id] = 'fixed'
    }
  }
  return next
}

function fail(code: SubmitFailure, backToStart = false): SubmitFailure {
  useSubmitStore.setState({ failure: code, ...(backToStart ? { phase: 'setup' as const } : {}) })
  return code
}

/** 「看过了」：不改，只记一笔（写进核对报告） */
export function ackRequirements(ids: string[]): void {
  const done = { ...useSubmitStore.getState().done }
  for (const id of ids) if (!done[id]) done[id] = 'acked'
  useSubmitStore.setState({ done })
}

// ---------------------------------------------------------------- 结果的读法（界面用；纯函数，便于测试）

/** 判过的行在上面（打勾 / 等你选），其余在「需要你确认」 */
export const isJudged = (r: SubmissionCheckRequirement): boolean =>
  r.source_state === 'preflight' && !((r.check === 'height_max' || r.check === 'width_min') && r.state === 'confirm')

export { isOutOfLimit }

/** 这一条此刻能一键改（「需要你确认」里那颗按钮）：有一块画布是 fixable / choose 并带了目标值 */
export function fixTarget(r: SubmissionCheckRequirement) {
  if (r.check === 'width_final') return null // 栏宽按图选（左列），不算这一条的一键改
  return r.per_canvas.find((pc) => (pc.state === 'fixable' || pc.state === 'choose') && pc.target)?.target ?? null
}

/** 「需要你确认」里还没处理的：没被判过、不是不适用、没点过 / 看过 */
export function openConfirm(reqs: SubmissionCheckRequirement[], done: SubmitDone): SubmissionCheckRequirement[] {
  return reqs.filter((r) => !isJudged(r) && r.state !== 'not_applicable' && r.state !== 'fixed' && !done[r.id])
}

/**
 * 某块画布上能选的栏宽（按钮放在左列那张图下面，只改这一张）：状态 choose / fixable、带改宽度目标值的栏宽行。
 * `judged` = 判过的行（这时没选完不算核对好，标题说「还差一步」）；没判过的（如 Science 的 typical 栏宽）只是给个按钮。
 */
export function columnChoices(reqs: SubmissionCheckRequirement[], canvasId: string) {
  const out: { id: string; widthMm: number; column: string | null; judged: boolean }[] = []
  const seen = new Set<number>()
  for (const r of reqs) {
    if (r.check !== 'width_final') continue
    const pc = r.per_canvas.find((p) => p.canvas === canvasId)
    if ((pc?.state === 'choose' || pc?.state === 'fixable') && pc.target?.op === 'canvas.width') {
      if (seen.has(pc.target.width_mm)) continue // 同宽的两条（两个刊库各记一条）只给一颗按钮
      seen.add(pc.target.width_mm)
      const column = typeof r.conditions.column === 'string' ? r.conditions.column : null
      out.push({ id: r.id, widthMm: pc.target.width_mm, column, judged: isJudged(r) })
    }
  }
  return out.sort((a, b) => a.widthMm - b.widthMm)
}

/**
 * 一块画布上有几张图、宽度不是期刊的任何一档时，「排到 121 mm」这类按钮的几档（ADR 0216 §九：多图画布改宽度是一键排版的事）。
 * 取这本刊所有「等于某个宽度」的栏宽行（判没判过都算，点了才排），同宽的合成一档。
 */
export function layoutChoices(reqs: SubmissionCheckRequirement[], pageW: number, panelCount: number) {
  if (panelCount < 2) return []
  const rows = reqs.filter((r) => r.check === 'width_final' && r.relation === 'eq' && typeof r.value === 'number')
  if (rows.some((r) => Math.abs((r.value as number) - pageW) <= 0.5)) return []
  const out = new Map<number, { widthMm: number; column: string | null }>()
  for (const r of rows) {
    const w = r.value as number
    if (!out.has(w)) out.set(w, { widthMm: w, column: typeof r.conditions.column === 'string' ? r.conditions.column : null })
  }
  return [...out.values()].sort((a, b) => a.widthMm - b.widthMm)
}

/**
 * 「排到 W mm」：切到那块画布、用一键排版把画布上全部的图排到这个页宽（一条「一键排版」历史），再核对一次。
 * 排版没成（图在等待期间被改、后端没排出来）就照实说一句，文档不动。
 */
export async function layoutCanvasToWidth(canvasId: string, widthMm: number): Promise<SubmitFailure | null> {
  const st = useSubmitStore.getState()
  if (st.busy) return 'failed'
  useSubmitStore.setState({ busy: true, pendingId: `layout@${canvasId}@${widthMm}`, failure: null })
  let outcome: string
  try {
    const doc = useDocumentStore.getState()
    if (doc.activeCanvasId !== canvasId) doc.switchCanvas(canvasId)
    useSelectionStore.getState().clear()
    outcome = await runQuickLayoutToWidth(widthMm)
  } finally {
    useSubmitStore.setState({ busy: false, pendingId: null })
  }
  if (outcome !== 'applied') return fail('failed')
  return runSubmitCheck([], null)
}
