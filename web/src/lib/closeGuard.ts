/**
 * 关窗询问闸的前端一半（issue #223，配 `src-tauri/src/main.rs` 的 `CloseGate`）。
 *
 * **为什么壳要专门问一句**：`beforeunload` 是浏览器的机制，WKWebView / WebView2
 * 在**窗口**被关掉时派不派它取决于壳，从来没有在真机上验证过。所以桌面上
 * 「有未保存的工作」这件事必须由壳来问，`beforeunload` 只保留浏览器模式那条路。
 *
 * **判据的主语**：这里问的是**保存状态**（`saveState`），不是「文档改过没有」。
 * 与 ADR 0024 的关闭保护同一条规则、同一个函数（`hasUnsavedWork`）——两处各写
 * 一份判据的结果是「刷新会拦、关窗不拦」这种只有真机才看得见的分叉。
 */

import { finishFocusedRichText, runDiscreteAction } from '@/store/gestureCoordinator'
import { ENSURE_TIMEOUT_MS } from '@/store/pdfFontFacts'
import { captureDocumentLoad, hasUnsavedWork, samePersistedContent, saveNowWithResult, useDocumentStore } from '@/store/documentStore'
import { resolveDesktopCloseRequest } from './desktop'

/** 三选一里用户点了哪个 */
export type CloseAnswer = 'save' | 'discard' | 'cancel'

/** 答完之后窗口的去向 */
export type CloseOutcome = 'closing' | 'stay'

/**
 * 壳问「能关吗」。
 *
 * 返回 `true` = 需要弹三选一；`false` = 已经替用户答了「关」，别弹。
 *
 * 没有未落盘的工作时**直接放行**：一个「确定要关闭吗」的空提示会让用户学会
 * 无脑点确定，那时候真该拦的那一次也拦不住了（与 `startAutosave` 里
 * `beforeunload` 先读状态再冲刷是同一条理由）。
 */
export async function beginCloseRequest(): Promise<boolean> {
  // 壳发的关窗请求没有页面内的 pointerdown / blur。先像手动保存一样收下
  // 富文本的组字和连续编辑的最后一笔，否则读到的仍是上一次的 saved。
  finishFocusedRichText()
  const unsaved = runDiscreteAction('app', document.activeElement, () =>
    hasUnsavedWork(useDocumentStore.getState().saveState))
  if (!unsaved) {
    await resolveDesktopCloseRequest('close')
    return false
  }
  // 先接手再问用户：壳的看门狗只等「有没有人接手」，不等用户想多久。
  await resolveDesktopCloseRequest('hold')
  return true
}

type State = ReturnType<typeof useDocumentStore.getState>
type Redraw = { current: () => boolean; listeners: Set<() => void> }
type CloseSave = { before: State; pending: Redraw[]; redrawn?: State }
const closeSaves = new Set<CloseSave>()
const redraws = new Set<Redraw>()

// 进编辑的单张自动重画已经过字体检查，可能在保存回执之后才提交。
// 只登记这个任务。手动重画、导出和其它窗口不加入关窗等待。
export function beginCloseRedraw(current: () => boolean) {
  const job: Redraw = { current, listeners: new Set() }
  redraws.add(job)
  return {
    job,
    finish: () => {
      if (!redraws.delete(job)) return
      for (const notify of job.listeners) notify()
      job.listeners.clear()
    },
  }
}

function sameSession(start: State, now: State): boolean {
  return start.documentId === now.documentId && start.loadSeq === now.loadSeq &&
    start.activeCanvasId === now.activeCanvasId
}

function unchanged(start: State, now: State): boolean {
  return samePersistedContent(start, now) && start.txn === now.txn &&
    start.past === now.past && start.future === now.future
}

// 写盘中的补存仍按实际提交前后身份认领。回执之后只接续按下保存时已登记的那一次。
export function noteAutomaticPdfRedraw(before: State, after: State, job?: Redraw): void {
  // Check these at the synchronous redraw boundary. An intervening save
  // response may attach an archive on another canvas without a new edit.
  if (before.doc === after.doc || before.canvases !== after.canvases || before.projectMeta !== after.projectMeta) return
  for (const save of closeSaves) {
    if (before.saveState !== 'saving' && (!job || !save.pending.includes(job))) continue
    if (unchanged(save.before, before)) save.redrawn = after
  }
}

// 不占发送队列，文档一变马上复核。主写入耗时计入这个上限，超时不替用户批准关闭。
function settleRedraw(save: CloseSave, deadline: number): Promise<boolean> {
  return new Promise(resolve => {
    const finish = (ok: boolean) => {
      clearTimeout(timer)
      unsubscribe()
      for (const job of save.pending) job.listeners.delete(check)
      resolve(ok)
    }
    const check = () => {
      if (!unchanged(save.before, useDocumentStore.getState()) || !save.pending.some(job => redraws.has(job))) {
        finish(true)
      }
    }
    const timer = setTimeout(() => finish(false), Math.max(0, deadline - performance.now()))
    const unsubscribe = useDocumentStore.subscribe(check)
    for (const job of save.pending) job.listeners.add(check)
    check()
  })
}

async function saveForClose(): Promise<boolean> {
  const owner = captureDocumentLoad()
  const deadline = performance.now() + ENSURE_TIMEOUT_MS
  const save: CloseSave = {
    before: useDocumentStore.getState(),
    pending: [...redraws].filter(job => job.current()),
  }
  closeSaves.add(save)
  try {
    // 确认失败或文档被挂起时，旧的 saved 不是这次写盘的回执。
    const { state: result, wrote } = await saveNowWithResult(false, { requireConfirmation: true })
    if (!wrote || !owner.still() || !sameSession(save.before, useDocumentStore.getState())) return false
    if (hasUnsavedWork(result) && result !== 'dirty') return false
    if (save.pending.length && !save.redrawn && !hasUnsavedWork(result)) {
      if (!(await settleRedraw(save, deadline))) return false
    }
    const now = useDocumentStore.getState()
    if (!owner.still() || !sameSession(save.before, now) || now.txn) return false
    if (!hasUnsavedWork(result) && !hasUnsavedWork(now.saveState)) {
      return unchanged(save.redrawn ?? save.before, now)
    }
    // 第一笔写成时只有刚落定的自动重画未写。最多再冲刷一次，失败与冲突都交还用户。
    if (now.saveState !== 'dirty' || !save.redrawn || !unchanged(save.redrawn, now)) return false
    const final = await saveNowWithResult(false, { requireConfirmation: true })
    const current = useDocumentStore.getState()
    return final.wrote && owner.still() && unchanged(now, current) &&
      !hasUnsavedWork(final.state) && !hasUnsavedWork(current.saveState)
  } finally {
    closeSaves.delete(save)
  }
}

/**
 * 用户在三选一里点了什么。
 *
 * 「保存」**存不成就不关**（`save_error` 是写盘失败，`conflict` 是磁盘上那份
 * 已经不是我以为的那份，后者连写都不会写——见 `flushAutosave`）。存不成还照关，
 * 用户按下的那个「保存」就成了一句谎话：他以为存好了，实际磁盘上是旧的。
 * 这种时候窗口留着，界面上原有的保存状态/冲突提示接着说话。
 */
export async function answerCloseRequest(answer: CloseAnswer): Promise<CloseOutcome> {
  if (answer === 'cancel') {
    await resolveDesktopCloseRequest('cancel')
    return 'stay'
  }
  if (answer === 'save' && !(await saveForClose())) {
    await resolveDesktopCloseRequest('cancel')
    return 'stay'
  }
  await resolveDesktopCloseRequest('close')
  return 'closing'
}
