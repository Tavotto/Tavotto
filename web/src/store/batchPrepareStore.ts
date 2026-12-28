/**
 * 「全部添加到画布」的后台生成队列（体验报告 v3.1 第 1 条，ADR 0124 修订「批量认领」）。
 *
 * ### 它做什么
 *
 * 用户在欢迎状态点了一次「全部添加到画布」：已有的图由调用方（`welcomeActions`）一次加入；尚未生成的脚本交给这里，
 * 逐个对每个脚本各做一次「打开并运行」（`projectPreparationStore.open(…, { run: true, batch: true })`）——**一次明确点击，
 * 对清单里每个脚本各认领一次**，每个意图各有自己的会话、授权合同与预算；后端没有「批」这个对象，这里也不造第二份判据。
 * 跑出来的图放进**发起时的那张画布**：不切换画布、不进入图内编辑（不调 `openFastEdit`）、不抢焦点、不弹准备卡。
 *
 * ### 它不做什么
 *
 * * **不判业务事实**：能不能运行、要不要先回答、有没有装依赖，全部读后端报告（沿用 `armIfReady` 的闸：要先答的事 / 要装的组件 /
 *   沿用的参数 / 缺必填参数的脚本不代认领）。这些脚本归为「需要处理」，在状态行汇总，不弹卡片打断；
 * * **不自动回答**需要用户决定的问题，不改用户脚本；打开项目零执行（欢迎状态本身不触发任何运行，只有那一次点击）；
 * * 并发上限 2（对齐 ADR 0159 自适应 worker 池）；服务端同项目活动意图上限 32（`preparation_run_intent_limit`，409 零副作用）
 *   到了就把脚本放回队列等名额，不算失败、不丢项。
 *
 * ### 项目代际
 *
 * `clear()`（换项目时由 `resetForNewProject` 调）换代、丢掉队列与订阅：A 项目在途的响应绝不落进 B；落地前再核
 * （项目代际未变 + 目标画布还在 + 这个条目仍属于本批）。后端什么都不取消。
 *
 * ### 撤销
 *
 * 已有的图与后台落地的图并入**同一条**历史（「添加 N 张图」，`squashTop`）：只在栈顶仍是本批那一条时并，用户中途又改了别的就另记一条。
 */
import { create } from 'zustand'
import { msg, type UiMessage } from '@/i18n/message'
import { captureProjectEpoch } from '@/lib/projectEpoch'
import { splitCell, type Cell } from '@/lib/batchGrid'
import { activateCanvas } from '@/store/canvasSession'
import { useDocumentStore } from '@/store/documentStore'
import { hasActiveGesture, hasActivePointerGesture, subscribeGestureCoordinator } from '@/store/gestureCoordinator'
import { useInteractionStore } from '@/store/interactionStore'
import {
  capturedOf,
  endedWithoutEdit,
  finishedWithFigures,
  isLivePhase,
  missingArgsFor,
  scriptTarget,
  setPrepOwnerCheck,
  useProjectPreparationStore,
  type PrepEntry,
} from '@/store/projectPreparationStore'
import { useUiStore } from '@/store/uiStore'
import { addRuntimePanelToCanvas, settleModeAndFit, useWorkspaceStore } from '@/store/workspace'
import { setModeSettleHold } from '@/store/workspaceStore'
import { prepView } from '@/lib/preparationText'
import type { CapturedFigureDescriptor, PreparationReport } from '@/lib/api'
import type { HistoryEntry } from '@/store/documentStore'

/** 同时在跑的脚本数（ADR 0159：自适应 worker 池的上限）；服务端的执行并发另由 pool 决定 */
export const BATCH_CONCURRENCY = 2

/** 状态行这条提示的主人（同一条只挂一个，换项目 / 收尾由它认领清掉） */
export const BATCH_STATUS_OWNER = 'batchPrepare'

export type BatchItemState =
  /** 还没轮到 */
  | 'queued'
  /** 已发起，正在检查 / 运行 */
  | 'running'
  /** 图已放进画布 */
  | 'placed'
  /** 需要用户先处理（要回答的事、要装的组件、缺参数…）：不弹卡，状态行汇总 */
  | 'attention'
  /** 这个脚本没能生成（运行出错 / 取消 / 没出图 / 目标画布没了） */
  | 'failed'

export interface BatchItem {
  script: string
  key: string
  state: BatchItemState
  /** 发起前这个条目里已经是「跑完且有图」的那次尝试：它不是这次点击的结果，落地时跳过 */
  baseKey: string | null
  /** `open()` 已返回：之后报告才可信（返回之前条目里可能还留着上一次的旧报告） */
  opened: boolean
  /** 已落地的结果（会话 : 尝试），同一次尝试只落一次 */
  landed: string | null
  /** 这次生成放进画布的图数 */
  figures: number
  /** 跑完了、但目标画布此刻不是激活画布：等用户回到那张画布再落（不替他切画布） */
  waitingToLand: CapturedFigureDescriptor[] | null
  /** 被服务端名额拦下时的「已完成项数」：之后有别的项结局了才再试 */
  limitedAt: number | null
  /** 归属已失效（目标画布没了…）：之后的结果不再回填格子，按脚本自己的常规行为处理 */
  released?: boolean
  /** 曾经出错 / 需要处理：之后（即使又在跑了）仍归本批，成功时回到原格 */
  deferred?: boolean
}

export interface BatchRun {
  id: number
  canvasId: string
  items: BatchItem[]
  /** 调用方在发起时已加入的图数（已有的图） */
  added: number
  /** 「添加 N 张图」那条历史（栈顶仍是它时才并入后来的落地） */
  entry: HistoryEntry | null
  documentId: string
  /** 点击时按本批总数算好的格子：脚本 → 它的格（失败的脚本留空格，不重排别的图） */
  cells: Record<string, Cell>
  /**
   * 批结束之后补落的那一张图自己的那一步历史（状态行「撤销」只撤它）。它不并进「添加 N 张图」；
   * 撤销它之后这个脚本不再被认领（用户亲手拿掉的图，之后再跑按普通脚本处理）
   */
  lastLate?: HistoryEntry | null
}

interface BatchState {
  run: BatchRun | null
  /** 还有脚本在排队 / 生成：欢迎状态据此不再出现（画布空着也不出现） */
  active: boolean
  start: (scripts: readonly string[], opts: { added: number; entry: HistoryEntry | null; cells?: Record<string, Cell> }) => void
  /** 换项目：丢掉队列、订阅与在途响应（后端什么都不取消） */
  clear: () => void
}

let runSeq = 0
let settledCount = 0
let unsubPrep: (() => void) | null = null
let unsubDoc: (() => void) | null = null
let guard: ReturnType<typeof captureProjectEpoch> | null = null

const keyOfScript = (script: string): string => `script:${script}`
const sessionKey = (r: PreparationReport): string => `${r.session_id}:${r.provider.attempt_id ?? ''}`

const unsettled = (it: BatchItem): boolean => it.state === 'queued' || it.state === 'running'

/** 出错 / 需要处理的条目批结束后仍归本批：之后从任何入口跑成功，图回到发起时那张画布的原格 */
const isOwned = (it: BatchItem): boolean =>
  !it.released && it.state !== 'placed' && (it.state === 'failed' || it.state === 'attention' || !!it.deferred)

/**
 * 脚本列表行用：这个脚本此刻是不是还在本批的「排队 / 生成」里（只这两态；需要处理 / 未能生成沿用行自己的状态）。
 * 与画布进度卡读的是同一个 `run.items[].state`，行上直接用同一组状态词（`stage.batchItem.*`），不另判。
 */
export function batchLiveStateOf(s: Pick<BatchState, 'run'>, script: string): 'queued' | 'running' | null {
  const it = s.run?.items.find((x) => x.script === script)
  return it && (it.state === 'queued' || it.state === 'running') ? it.state : null
}

/** 这个准备条目（`script:<脚本>`）此刻归批量生成：成功后由这里放回格子，准备会话 store 不替用户进入图内编辑 */
export function isBatchOwnedKey(key: string): boolean {
  const run = useBatchPrepareStore.getState().run
  return !!run && run.items.some((it) => it.key === key && isOwned(it))
}
setPrepOwnerCheck(isBatchOwnedKey)

/**
 * 一个已发起的条目此刻在哪一步（纯函数，读后端报告，不另判）：
 * `done` = 这次点击跑出了图；`failed` = 出错 / 取消 / 没出图；`attention` = 在等用户、或没被代认领；`running` = 还在推进。
 */
export type BatchVerdict = 'done' | 'failed' | 'attention' | 'running' | 'limited'

export function verdictOf(e: PrepEntry | undefined, baseKey: string | null): BatchVerdict {
  if (!e) return 'failed'
  const r = e.report
  if (e.failure && !r) return 'failed'
  if (r && finishedWithFigures(r) && sessionKey(r) !== baseKey) return 'done'
  if (e.rejection?.code === 'preparation_run_intent_limit') return 'limited'
  if (!r) return e.pending || e.connection === 'lost' ? 'running' : 'attention'
  // 先看有没有走到头：脚本出错收场后意图的状态仍是 `launched`（真机：`action_required` + `failed/script_error`），不能被当成还在跑
  // 脚本要运行参数：不是跑坏了，是要用户先填——归「需要处理」，不算「未能生成」
  if (r.outcome.kind === 'failed' && r.outcome.code === 'script_needs_arguments') return 'attention'
  if (!e.pending && endedWithoutEdit(r)) return 'failed'
  const intent = r.intent?.status
  if (intent === 'active' || intent === 'launched') return r.intent?.waiting_on ? 'attention' : 'running'
  if (e.pending || e.armed || e.armMaybe) return 'running'
  if (r.phase === 'awaiting_runtime_input') return 'attention'
  if (isLivePhase(r.phase) && r.phase !== 'scanning') return 'running'
  // 检查完了，后端没有给「可以直接运行」：要先答的事 / 要装的组件 / 沿用的参数 / 缺必填参数——由用户在卡片上处理
  return 'attention'
}

const store = () => useProjectPreparationStore.getState()

function patchItem(script: string, patch: Partial<BatchItem>): void {
  useBatchPrepareStore.setState((s) => {
    if (!s.run) return s
    const mark = patch.state === 'failed' || patch.state === 'attention' ? { deferred: true } : {}
    return { run: { ...s.run, items: s.run.items.map((it) => (it.script === script ? { ...it, ...mark, ...patch } : it)) } }
  })
}

/** 已记的图数不被「这次已存在而跳过（n = 0）」覆盖：重入 / 同一张图已在画布上时保持原数 */
function figuresAfter(script: string, n: number): number {
  const cur = useBatchPrepareStore.getState().run?.items.find((it) => it.script === script)?.figures ?? 0
  return Math.max(cur, n)
}

const hist = (count: number) => msg('stage.batchHistory', { count }, 'workspace')

/** 本批已加入画布的图数（已有的图 + 后台落地的） */
export const addedCount = (run: BatchRun): number => run.added + run.items.reduce((n, it) => n + it.figures, 0)

/* ---------------------------------------------------------------- 状态行 */

/**
 * 「需要处理」的原因（一句话，进状态行）：只读准备卡自己的状态（`prepView().state`，那里是唯一判据），不另判。
 * 归得进下面几类的才说；认不出的状态返回 null——状态行照旧只给数目。
 */
const ATTENTION_REASON: Record<string, string> = {
  deps: 'install',
  deps_runtime: 'install',
  env_blocked: 'install',
  deps_pinned: 'environment',
  deps_scope: 'environment',
  deps_stdlib: 'environment',
  deps_unknown: 'environment',
  env_choice: 'environment',
  env_locked: 'environment',
  needs_args: 'args',
  args: 'args',
  args_changed: 'args',
  input: 'input',
  input_unanswered: 'input',
  gui_dialog: 'input',
  file_ops_confirm: 'confirm',
  workdir: 'data',
  missing_data: 'data',
}

function attentionReason(it: BatchItem): string | null {
  const e = useProjectPreparationStore.getState().entries[it.key]
  if (!e) return null
  try {
    // 与 `armIfReady` 同一口径：还差几个必填参数由前端按参数表单判（报告里没有这一项），所以卡上是「要填参数」、报告看起来却是「可以运行」
    let missingArgs: number | null = null
    try {
      missingArgs = 'id' in e.target ? null : missingArgsFor(e, e.target.argv ?? [])
    } catch {
      /* 读不出参数表单就当没有：状态行只给数目 */
    }
    const state = prepView(e, { argsChanged: false, editReady: false, missingArgs }).state
    return ATTENTION_REASON[state] ?? null
  } catch {
    return null
  }
}

/** 需要处理的脚本都是同一个原因才在状态行里说；原因不一或认不出就不说（点「查看」看各自的卡） */
function sharedAttentionReason(items: BatchItem[]): string | null {
  const reasons = items.map(attentionReason)
  const first = reasons[0]
  return first && reasons.every((r) => r === first) ? first : null
}

/**
 * 只有一张没加上时，状态行第二行直接带上它的原因：就是它那张准备卡要说的那一句（`prepView`，唯一判据），这里不另立原因表。
 * 「反馈」兜底句不是原因（那是请用户发报告），当作没有。
 */
function missedSubline(it: BatchItem): UiMessage | null {
  const e = useProjectPreparationStore.getState().entries[it.key]
  if (!e) return null
  try {
    let missingArgs: number | null = null
    try {
      missingArgs = 'id' in e.target ? null : missingArgsFor(e, e.target.argv ?? [])
    } catch {
      /* 同 `attentionReason` */
    }
    const v = prepView(e, { argsChanged: false, editReady: false, missingArgs })
    if (v.scriptError) return msg(v.scriptError.reason.key, v.scriptError.reason.values, v.scriptError.reason.ns)
    if (v.sentence.key === 'feedback') return null
    return msg(`prep.line.${v.sentence.key}`, v.sentence.values, 'workspace')
  } catch {
    return null
  }
}

/** 点过「去处理 / 查看」、卡已打开过的脚本（条目对象每次更新都换新的，按脚本名记；换一批清掉） */
let openedCard: string | null = null

function report(run: BatchRun): void {
  const ui = useUiStore.getState()
  // 跑完但还在等用户回到目标画布的条目状态仍是 running，已含在内
  const todo = run.items.filter(unsettled).length
  const added = addedCount(run)
  const failed = run.items.filter((it) => it.state === 'failed').length
  const attention = run.items.filter((it) => it.state === 'attention').length
  const missed = run.items.find((it) => it.state === 'failed' || it.state === 'attention')
  const missedCount = failed + attention
  if (todo > 0) {
    // 已有图落进画布之后再说「已放入 N 张」：让人看出是在往前走，而不是卡住
    const key = added > 0 ? 'stage.batchProgressDone' : 'stage.batchProgress'
    ui.setStatus(msg(key, { count: todo, done: added }, 'workspace'), 'info', {
      owner: BATCH_STATUS_OWNER,
      dismissMs: 60 * 60_000,
    })
    return
  }
  if (missed) {
    // 「未能生成」（运行出错）与「需要处理」（要用户先回答 / 装组件 / 补参数，本批不代办）分开计，不混成一个数
    // 用户已经点「去处理」打开过它的卡：卡上就是同一句话，第二行不再重复（否则还会被卡挤成好几行）
    // 已添加了图、剩下那张是「需要处理」时也不带第二行：主句的归类原因已经说清（归不出就只给张数），卡上的问句单放在提示里读不懂
    const alreadySaid = added > 0 && missed.state === 'attention'
    const subline = missedCount === 1 && !alreadySaid && openedCard !== missed.script ? missedSubline(missed) : null
    // 第二行已经说了原因时，主句不再带归类原因
    const reason = !subline && attention > 0 ? sharedAttentionReason(run.items.filter((it) => it.state === 'attention')) : null
    const base =
      failed > 0 && attention > 0 ? 'stage.batchPartialAttention' : attention > 0 ? 'stage.batchAttention' : 'stage.batchPartial'
    // 一张都没成功：说「暂未添加图」，不说「已添加 0 张图」。有原因的版本是另一句话，不是在原句后面拼：各语言语序不同
    const noneKey =
      failed > 0 && attention > 0 ? 'stage.batchNoneMixed' : failed > 0 ? 'stage.batchNoneFailed' : reason ? 'stage.batchNoneWhy' : 'stage.batchNone'
    const key = added === 0 ? noneKey : reason ? `${base}Why` : base
    // `count` 决定单复数：纯「未能生成」的那一句数的是出错的张数
    const count = added === 0 && attention === 0 ? failed : attention
    const values = reason ? { done: added, failed, count, reason } : { done: added, failed, count }
    ui.setStatus(msg(key, values, 'workspace'), 'info', {
      owner: BATCH_STATUS_OWNER,
      ...(subline ? { subline } : {}),
      action: {
        // 只有一张卡住（需要处理或出错）：「去处理」；不止一张：「查看」
        label: msg(missedCount === 1 ? 'stage.batchHandle' : 'stage.batchView', undefined, 'workspace'),
        // 「查看」= 打开第一个需要处理或出错的脚本的准备卡（只读检查，不运行）
        run: () => {
          if (!guard?.still()) return
          openedCard = missed.script
          if (subline) useUiStore.getState().clearStatusOwnedBy(BATCH_STATUS_OWNER)
          void store().open(scriptTarget(missed.script, { reuse: true }))
        },
      },
    })
    return
  }
  // 批结束后补落的那一张自成一步：句子说的是整批，「撤销」只撤那一张对不上，所以不给按钮（⌘Z 撤单张照常）
  const entry = run.lastLate ? null : run.entry
  const documentId = run.documentId
  const elsewhere = useDocumentStore.getState().activeCanvasId !== run.canvasId && canvasStatus(run) === 'elsewhere'
  ui.setStatus(msg('stage.batchDone', { count: added }, 'workspace'), 'done', {
    owner: BATCH_STATUS_OWNER,
    dismissMs: 10_000,
    action: elsewhere
      ? {
          // 补落的图在原画布上：不替用户换看，状态行给「查看」，点了才切过去
          label: msg('stage.batchView', undefined, 'workspace'),
          run: () => activateCanvas(run.canvasId),
        }
      : entry
      ? {
          label: msg('topbar.undo', undefined, 'workspace'),
          run: () => {
            const cur = useDocumentStore.getState()
            // 只在同一份文档、栈顶仍是本批那一条时撤；之后又改了别的，撤的就是别的了，只收起提示
            if (cur.documentId === documentId && cur.past.at(-1) === entry) {
              if (undoRunner) undoRunner()
              else cur.undo()
            } else useUiStore.getState().clearStatusOwnedBy(BATCH_STATUS_OWNER)
          },
        }
      : undefined,
  })
}

let undoRunner: (() => void) | null = null
/** 状态行「撤销」走与 ⌘Z 同一个入口（`useKeyboard.runUndoRedo`）：那一处不能被本模块 import（成环），由它交进来 */
export function setBatchUndoRunner(run: () => void): void {
  undoRunner = run
}

/* ---------------------------------------------------------------- 落地 */

/**
 * 用户此刻有没有一轮手势 / 文档事务开着（拖动 / 缩放 / 方向键微移 / 连续滑杆……，以及它们开着的 `txn`）：
 * 开着时往文档里落图，会被并进那次手势的未结束事务（取消手势图跟着消失、完成则两件事并成一步撤销）。
 * 与 `useJournalV2Sync` / `queuedFontSize` 同一份判据：后台到达的东西不许插进用户进行中的手势，等它收尾再落。
 */
const editing = (): boolean =>
  hasActiveGesture() ||
  hasActivePointerGesture() ||
  useInteractionStore.getState().kind !== 'none' ||
  useDocumentStore.getState().txn != null

/** 把一次生成的图放进发起时的那张画布（只调 `addRuntimePanelToCanvas`，**不**调 `openFastEdit`）；放进几张就回几 */
function place(run: BatchRun, script: string, descriptors: readonly CapturedFigureDescriptor[], late = false): number {
  const g = captureProjectEpoch()
  const before = useDocumentStore.getState().past.length
  let n = 0
  // 一个脚本占一格：它画出几张图，就把这一格再切成几个小格、各占一个（#2858：多出来的图以前走常规摆放，压在已放好的格上）；都不选中（整页留给用户看）
  const fresh = descriptors.filter(
    // 同一张图已经在这张画布上（用户自己拖过 / 上一次落地过）：不重复加
    (d) => !useDocumentStore.getState().doc.objects.some((o) => o.type === 'panel' && o.fileId === d.asset_id),
  )
  const home = run.cells[script]
  const subCells = home ? splitCell(home, fresh.length) : []
  for (const [i, d] of fresh.entries()) {
    const cell = subCells[i]
    if (addRuntimePanelToCanvas(d, undefined, undefined, { guard: () => g.still(), cell, select: false })) n += 1
  }
  if (n === 0) return 0
  if (late) {
    // 批结束之后补落的图自成一步：撤销只撤它，不动原来那批与用户之后的改动
    const entry = useDocumentStore.getState().past.at(-1) ?? null
    useBatchPrepareStore.setState((st) => (st.run && st.run.id === run.id ? { run: { ...st.run, lastLate: entry } } : st))
    return n
  }
  // 并入「添加 N 张图」那一条历史：只在栈顶仍是它时并（用户中途又改了别的就另记一条）
  const doc = useDocumentStore.getState()
  const grew = doc.past.length - before
  const base = useBatchPrepareStore.getState().run
  if (base && base.id === run.id && grew > 0) {
    const total = addedCount(base) + n
    if (run.entry && doc.past[before - 1] === run.entry) {
      if (doc.squashTop(grew + 1, hist(total))) setEntry(run.id, useDocumentStore.getState().past.at(-1) ?? null)
      else setEntry(run.id, null)
    } else if (!run.entry && run.added === 0 && base.items.every((it) => it.figures === 0)) {
      // 一张已有的图都没有、这是第一批落地的：这一批自己并成一条
      if (grew > 1) doc.squashTop(grew, hist(total))
      setEntry(run.id, useDocumentStore.getState().past.at(-1) ?? null)
    } else setEntry(run.id, null)
  }
  return n
}

function setEntry(id: number, entry: HistoryEntry | null): void {
  useBatchPrepareStore.setState((s) => (s.run && s.run.id === id ? { run: { ...s.run, entry } } : s))
}

/** 目标画布此刻是不是激活画布；不在了（被关掉 / 删掉）回 `gone` */
function canvasStatus(run: BatchRun): 'active' | 'elsewhere' | 'gone' {
  const d = useDocumentStore.getState()
  if (!d.canvases.some((c) => c.id === run.canvasId)) return 'gone'
  return d.activeCanvasId === run.canvasId ? 'active' : 'elsewhere'
}

/** 一个条目跑完了：落地，或（目标画布不是激活画布时）等用户回到那张画布 */
function land(item: BatchItem, r: PreparationReport): void {
  const run = useBatchPrepareStore.getState().run
  if (!run) return
  const key = sessionKey(r)
  if (item.landed === key) return
  const figures = capturedOf(r)
  const status = canvasStatus(run)
  // 出错 / 需要处理的脚本在批结束之后才跑成功（任何入口）：回到原画布的原格，自成一步
  const late = !!item.deferred || item.state === 'failed' || item.state === 'attention'
  if (status === 'gone') {
    patchItem(item.script, { state: 'failed', landed: key, released: true })
    return
  }
  // 用户有一轮手势 / 事务开着：先不落（条目在真正落进文档之前不算 placed），等它收尾由订阅补落
  if (editing()) {
    patchItem(item.script, { state: 'running', landed: key, waitingToLand: figures })
    watchCanvas()
    return
  }
  if (status === 'elsewhere') {
    // 用户正看着别的画布：补落的图悄悄落到原画布（不换看、不抢焦点）；他此刻正在编辑别的东西就等他回来
    if (late && landElsewhere(run, item, figures, key)) return
    patchItem(item.script, { state: 'running', landed: key, waitingToLand: figures })
    watchCanvas()
    return
  }
  const n = place(run, item.script, figures, late)
  patchItem(item.script, { state: 'placed', landed: key, figures: figuresAfter(item.script, n), waitingToLand: null })
  if (late) closeCardOf(item)
  settledCount += 1
}

/** 补落的图成功放回之后，这个脚本的准备卡（用户正看着的那张）照常收起 */
function closeCardOf(item: BatchItem): void {
  const prep = store()
  if (prep.focus === item.key && useUiStore.getState().guideCard === 'card') useUiStore.getState().setGuideCard('closed')
}

/**
 * 目标画布不是激活画布：同一个同步片段里切过去 → 放 → 切回（视图、选中、取景由画布会话原样还原，界面上没有闪动）。
 * 用户正在编辑文字 / 裁剪 / 图内编辑时不碰，回 false 由调用方等他回来。
 */
function landElsewhere(run: BatchRun, item: BatchItem, figures: readonly CapturedFigureDescriptor[], key: string): boolean {
  const ui = useUiStore.getState()
  if (ui.editingTextId || ui.cropTargetId || useWorkspaceStore.getState().activePanelId) return false
  const back = useDocumentStore.getState().activeCanvasId
  activateCanvas(run.canvasId)
  let n = 0
  try {
    n = place(run, item.script, figures, true)
  } finally {
    activateCanvas(back)
  }
  patchItem(item.script, { state: 'placed', landed: key, figures: figuresAfter(item.script, n), waitingToLand: null })
  closeCardOf(item)
  settledCount += 1
  return true
}

/** 补落进行中：`activateCanvas` 会同步触发文档订阅、重入这里，里层只记「再跑一次」，外层结束后补跑（出异常也复位） */
let flushing = false
let flushAgain = false

function flushWaiting(): void {
  if (flushing) {
    flushAgain = true
    return
  }
  flushing = true
  try {
    do {
      flushAgain = false
      flushWaitingOnce()
    } while (flushAgain)
  } finally {
    flushing = false
    flushAgain = false
  }
}

function flushWaitingOnce(): void {
  const run = useBatchPrepareStore.getState().run
  if (!run) return
  for (const it of run.items) {
    if (!it.waitingToLand) continue
    // 每落一张之前都重新看一遍：上一张落地、或用户又按下了手势，都可能让这一刻不再适合落
    if (editing()) return
    const cur = useBatchPrepareStore.getState().run
    if (!cur) return
    const status = canvasStatus(cur)
    const figures = it.waitingToLand
    if (status === 'gone') patchItem(it.script, { state: 'failed', waitingToLand: null, released: true })
    else if (status === 'elsewhere') {
      // 批结束后补落的：悄悄落到原画布（不换看）；批进行中的等用户回到那张画布再落
      if (it.deferred && it.landed && landElsewhere(cur, it, figures, it.landed)) continue
    } else {
      const late = !!it.deferred
      const n = place(cur, it.script, figures, late)
      patchItem(it.script, { state: 'placed', figures: figuresAfter(it.script, n), waitingToLand: null })
      if (late) closeCardOf(it)
      settledCount += 1
    }
  }
  after()
}

/**
 * 盯文档：① 切回目标画布时补落等着的图；② 用户撤销了本批那一条历史（状态行「撤销」或 ⌘Z）——
 * 之后剩下的图不得再陆续落到画布上：队列收掉、状态行清掉（后端已发起的会话不取消，结果只是不再落进画布）。
 */
function watchCanvas(): void {
  if (unsubDoc) return
  unsubDoc = useDocumentStore.subscribe((s, prev) => {
    const run = useBatchPrepareStore.getState().run
    // 换看另一张画布也会换掉整套撤销栈（每张画布各一套）：只有同一张画布上的栈顶被弹掉才算「撤销了本批」
    if (
      run?.entry &&
      s.activeCanvasId === prev.activeCanvasId &&
      s.documentId === prev.documentId &&
      prev.past.at(-1) === run.entry &&
      s.past.at(-1) !== run.entry &&
      s.past.length === prev.past.length - 1
    ) {
      abandon()
      return
    }
    // 目标画布被删了：归属失效（之后的结果按脚本自己的常规行为处理，不去别的画布补落）
    if (run && s.canvases !== prev.canvases && !s.canvases.some((c) => c.id === run.canvasId)) {
      for (const it of run.items) if (isOwned(it)) patchItem(it.script, { released: true })
      after()
    }
    if (s.activeCanvasId !== prev.activeCanvasId || (prev.txn && !s.txn)) flushWaiting()
  })
  // 手势收尾（指针手势 / 连续编辑 / 交互态）：订阅同一份登记，不轮询
  const idle = () => {
    if (!editing()) flushWaiting()
  }
  const stops = [unsubDoc, subscribeGestureCoordinator(idle), useInteractionStore.subscribe(idle)]
  unsubDoc = () => stops.forEach((stop) => stop?.())
}

/** 用户撤销了本批：不再发起、不再落地 */
function abandon(): void {
  stopWatching()
  useUiStore.getState().clearStatusOwnedBy(BATCH_STATUS_OWNER)
  useBatchPrepareStore.setState({ run: null, active: false })
}

/* ---------------------------------------------------------------- 队列 */

function evaluate(): void {
  const run = useBatchPrepareStore.getState().run
  if (!run) return
  const entries = store().entries
  for (const it of run.items) {
    if (!it.opened || it.waitingToLand || it.released) continue
    if (it.state !== 'running' && it.state !== 'attention' && it.state !== 'failed') continue
    const e = entries[it.key]
    const v = verdictOf(e, it.baseKey)
    // 批结束后仍归本批的「出错」条目：只关心它之后有没有跑成功
    if (it.state === 'failed') {
      if (v === 'done' && e?.report && sessionKey(e.report) !== it.landed) land(it, e.report)
      continue
    }
    if (v === 'done' && e?.report) land(it, e.report)
    else if (v === 'failed') {
      patchItem(it.script, { state: 'failed' })
      settledCount += 1
    } else if (v === 'attention' && it.state === 'running') patchItem(it.script, { state: 'attention' })
    else if (v === 'running' && it.state === 'attention') patchItem(it.script, { state: 'running' })
  }
  after()
}

/** 每次状态变化之后：补位发起、更新状态行、收尾 */
function after(): void {
  const run = useBatchPrepareStore.getState().run
  if (!run) return
  pump()
  const cur = useBatchPrepareStore.getState().run
  if (!cur) return
  const active = cur.items.some(unsettled) || cur.items.some((it) => it.waitingToLand)
  if (useBatchPrepareStore.getState().active !== active) useBatchPrepareStore.setState({ active })
  report(cur)
  // 全部有了结局才停：需要处理的脚本之后由用户在卡片上答完时，图仍放进发起时的那张画布（订阅留到换项目 / 下一批）
  if (!active && !cur.items.some(isOwned)) stopWatching()
}

function stopWatching(): void {
  unsubPrep?.()
  unsubPrep = null
  unsubDoc?.()
  unsubDoc = null
}

/** 并发上限内发起排队的脚本；被服务端名额拦下的等别的项有了结局再试 */
function pump(): void {
  for (;;) {
    const run = useBatchPrepareStore.getState().run
    if (!run) return
    const running = run.items.filter((it) => it.state === 'running' && !it.waitingToLand).length
    if (running >= BATCH_CONCURRENCY) return
    const next = run.items.find((it) => it.state === 'queued' && (it.limitedAt === null || it.limitedAt < settledCount))
    if (!next) {
      // 剩下的全被服务端名额拦着、又没有任何在跑的项可等：不再空等，归为「需要处理」
      if (running === 0) for (const it of run.items) if (it.state === 'queued') patchItem(it.script, { state: 'attention' })
      return
    }
    begin(run, next)
  }
}

function begin(run: BatchRun, item: BatchItem): void {
  const prev = store().entries[item.key]?.report
  const baseKey = prev && finishedWithFigures(prev) ? sessionKey(prev) : null
  patchItem(item.script, { state: 'running', baseKey, opened: false, limitedAt: null })
  const runId = run.id
  const g = captureProjectEpoch()
  void store()
    .open(scriptTarget(item.script, { reuse: true }), {
      run: true,
      show: false,
      batch: true,
      placeIn: { canvasId: run.canvasId },
    })
    .catch(() => undefined)
    .then(() => {
      const cur = useBatchPrepareStore.getState().run
      if (!g.still() || !cur || cur.id !== runId) return
      const e = store().entries[item.key]
      patchItem(item.script, { opened: true })
      if (verdictOf(e, baseKey) === 'limited') {
        // 服务端同项目活动意图已满：放回队列，等别的项有了结局再试（不算失败、不丢项）
        patchItem(item.script, { state: 'queued', limitedAt: settledCount })
        after()
        return
      }
      evaluate()
    })
}

// 批量生成期间不按图数切模式（第一张落地时会闪进单图编辑）；结束时按最终图数对一次
setModeSettleHold(() => {
  const st = useBatchPrepareStore.getState()
  return st.active && st.run?.canvasId === useDocumentStore.getState().activeCanvasId
})

export const useBatchPrepareStore = create<BatchState>((set, get) => ({
  run: null,
  active: false,

  start: (scripts, opts) => {
    stopWatching()
    guard = captureProjectEpoch()
    openedCard = null
    const doc = useDocumentStore.getState()
    const run: BatchRun = {
      id: ++runSeq,
      canvasId: doc.activeCanvasId,
      added: opts.added,
      entry: opts.entry,
      documentId: doc.documentId,
      cells: opts.cells ?? {},
      items: [...new Set(scripts)].map((script) => ({
        script,
        key: keyOfScript(script),
        state: 'queued',
        baseKey: null,
        opened: false,
        landed: null,
        figures: 0,
        waitingToLand: null,
        limitedAt: null,
      })),
    }
    settledCount = 0
    set({ run, active: run.items.length > 0 })
    if (run.items.length === 0) {
      // 没有要生成的脚本（清单里全是已有的图）：只说一句「已添加 N 张图」，带这一条历史的「撤销」
      report(run)
      return
    }
    // 订阅准备会话 store 的变化：报告到了就落地 / 记结局（订阅只读，发起只经 `open`）
    // 订阅回调里抛出会一路冲进准备会话 store 自己的 `set`：这里只看不改，出任何岔子都吞掉（下一次变化再评估）
    watchCanvas()
    unsubPrep = useProjectPreparationStore.subscribe(() => {
      try {
        evaluate()
      } catch {
        /* 尽力而为：卡片上的入口仍在 */
      }
    })
    after()
  },

  clear: () => {
    stopWatching()
    runSeq += 1
    useUiStore.getState().clearStatusOwnedBy(BATCH_STATUS_OWNER)
    if (get().run || get().active) set({ run: null, active: false })
    guard = null
  },
}))

useBatchPrepareStore.subscribe((s, prev) => {
  if (prev.active && !s.active) {
    const d = useDocumentStore.getState()
    settleModeAndFit(d, d)
  }
})
