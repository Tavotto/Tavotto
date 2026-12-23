/**
 * 同一份排版在两个窗口开着（ADR 0181）：谁在编辑、怎么交接。
 *
 * 角色（`documentStore.windowHold`）：后开的窗口 `contested`、被接管的窗口 `yielded`（中间态 `yielding`）。
 * 这里是**动作**：进入只读、接管（两个方向同一个协议）、让出、存成副本，以及登记「收到接管请求时该做什么」。
 * 只读的执行（写入口的门 + 自动保存挂起）在 `documentStore`；动作记住在 `documentRestore`（`heldWindow`）；
 * 消息在 `lib/docPresence`（BroadcastChannel，尽力而为）。
 */
import { create } from 'zustand'
import { msg } from '@/i18n'
import { backendErrorText } from '@/lib/api'
import { requestTakeover, setTakeoverHandler } from '@/lib/docPresence'
import { forkCurrentDocument, forkCopyName } from './documentFork'
import { feedbackStatusAction } from './failureExit'
import { takeWindowEntries } from './documentRestore'
import { finishActiveGesture, finishFocusedRichText } from './gestureCoordinator'
import {
  captureConflictTarget,
  captureDocumentLoad,
  getWindowHold,
  holdHasUnconfirmedContent,
  reloadFromDisk,
  saveNow,
  setWindowHold,
  useDocumentStore,
} from './documentStore'
import { statusActionShown, useUiStore, type StatusAction } from './uiStore'

/** 卡上的按钮正在忙（接管等对面存盘最长几秒）：防连点、按钮置忙 */
export const useDocWindowStore = create<{ busy: boolean }>(() => ({ busy: false }))
const setBusy = (busy: boolean) => useDocWindowStore.setState({ busy })

const OWNER = 'docWindow'

/** 一次交接只授权发起时的项目、载入和这次只读。换出又换回（包括同 id）也要重选。 */
function captureChoice() {
  const load = captureDocumentLoad()
  const hold = getWindowHold()
  const current = () => load.still() && getWindowHold() === hold
  // 成功接管 / 分叉正好安装一次。绑定目标的那次载入，放开只读时的订阅和前一项操作都可能再次切走。
  const installed = (id: string) => {
    const next = captureDocumentLoad()
    return next.documentId === id && next.loadSeq === load.loadSeq + 1
      && next.pj === load.pj && next.generation === load.generation ? next.still : null
  }
  return { current, installed, load, hold }
}

/** 收到「另一个窗口已端着这份」（`tavotto:doc-conflict`）：这个后开的窗口先只读，等用户选 */
export function enterContested(docId?: string): void {
  const { load, hold, current } = captureChoice()
  if (hold || (docId && docId !== load.documentId)) return
  // 进行中的输入 / 拖动先收尾：只读之后事务收尾（`endTxn`）不过写入口的门，不收的话它会在只读期间落进内存
  finishFocusedRichText()
  finishActiveGesture()
  if (current()) setWindowHold({ role: 'contested', docId: load.documentId })
}

/**
 * 持有方收到接管请求：先把没存的改动存好，再让出（变成「被接管」，只读）。返回改动存成了没有。
 * 存不进去也照样让出——这个窗口里的改动留在内存里，卡上的「存成副本」能把它们存成新排版，不丢。
 * 已经只读的窗口不回话（返回 null，见上面）。
 */
async function yieldToOtherWindow(): Promise<boolean | null> {
  // 已经只读的（后开的、已让出的、正在让出的）不是编辑者：不替编辑者回话（三个窗口时，
  // 请求方若认了它的 ack 就会在真正的编辑者存盘完成之前载入，拿到旧底）
  if (getWindowHold()) return null
  const load = captureDocumentLoad()
  const docId = load.documentId
  // 进行中的输入 / 拖动先收尾，让它们进这一次存盘（只读之后事务收尾不过门，不收会落进内存而不被存）
  finishFocusedRichText()
  finishActiveGesture()
  // `yielding`：不再收新编辑，但还要写盘
  if (!load.still() || getWindowHold()) return null
  const yielding = { role: 'yielding', docId } as const
  setWindowHold(yielding)
  let flushed = false
  try {
    if (getWindowHold() !== yielding) return null
    const state = load.still() && await saveNow()
    flushed = state === 'saved' || state === 'clean'
  } catch {
    flushed = false
  }
  // 重开的同一份也不能接收旧回执。若只有项目换代，原只读仍在，保留未确认的内容。
  if (getWindowHold() !== yielding) return null
  flushed = flushed && load.still()
  setWindowHold({ role: 'yielded', docId, ...(flushed ? {} : { unsaved: true }) })
  if (!load.still()) return null
  return flushed
}

/** App 挂载时登记（返回卸载函数）：这个窗口收到接管请求时做的事 */
export function startDocWindow(): () => void {
  setTakeoverHandler(yieldToOtherWindow)
  return () => setTakeoverHandler(null)
}

/**
 * 「在这里编辑」/「拿回来编辑」：请求对面存好并让出 → 载入盘上最新版 → 放开编辑 → 执行记住的操作。
 * 对面限时内没回（已关 / 卡死 / 旧版标签页）= 直接接管载入最新版；对面存不进去也照样接管（它的改动留在它那边）。
 * 载入失败：保持只读、说一句并给「发给我们看看」，动作放回去。
 */
export async function takeOverHere(): Promise<boolean> {
  const { hold, load, current, installed } = captureChoice()
  if (!hold || hold.docId !== load.documentId || hold.role === 'yielding' || useDocWindowStore.getState().busy) return false
  setBusy(true)
  try {
    if (!current()) return false
    await requestTakeover()
    if (!current()) return false
    // 只读期间也可能有未确认的改动，载入前必须保护进恢复槽位。
    const entries = takeWindowEntries()
    if (!current()) {
      entries.drop()
      return false
    }
    const ok = await reloadFromDisk({ keepMine: holdHasUnconfirmedContent(), canInstall: current })
    if (!ok) {
      if (!current()) {
        entries.drop()
        return false
      }
      entries.putBack()
      if (current()) useUiStore.getState().setStatus(msg('save.reloadFailed', undefined, 'workspace'), 'error', {
        owner: OWNER,
        action: feedbackStatusAction(),
      })
      return false
    }
    const target = installed(hold.docId)
    if (!target || getWindowHold() !== hold) {
      entries.drop()
      return false
    }
    // 等待期间又记住的动作：放开之前再取一次，按先后顺序一起执行。
    const late = takeWindowEntries()
    if (!target() || getWindowHold() !== hold) {
      entries.drop()
      late.drop()
      return false
    }
    setWindowHold(null)
    entries.run(target)
    late.run(target)
    return true
  } finally {
    setBusy(false)
  }
}

/**
 * 「存成副本」：把此刻窗口里的排版分成一份新排版（`documentFork`），分完放开编辑并执行记住的操作。
 * 项目文件没写成：整件不做、保持只读，一句话 + 「重试保存」；动作放回去。
 */
export async function saveCopyHere(): Promise<boolean> {
  if (useDocWindowStore.getState().busy) return false
  const { current, installed } = captureChoice()
  const conflict = captureConflictTarget()
  setBusy(true)
  try {
    if (!current()) return false
    const entries = takeWindowEntries()
    // 分叉等待期间又记住的动作：在换文档（会清掉只读、丢没取走的）之前再取一次。
    const later: { taken: ReturnType<typeof takeWindowEntries> | null } = { taken: null }
    const out = await forkCurrentDocument({
      canInstall: current,
      beforeSwitch: () => {
        later.taken = takeWindowEntries()
      },
    })
    if (out.ok) {
      const target = installed(out.id)
      if (!target) {
        entries.drop()
        later.taken?.drop()
        return false
      }
      entries.run(target)
      later.taken?.run(target)
      return true
    }
    later.taken?.putBack()
    entries.putBack()
    if (out.reason === 'switched') {
      if (out.file) useUiStore.getState().setStatus(msg('fork.switched', { file: out.file }, 'workspace'), 'info')
      return false
    }
    if (!current()) return false
    const retry: StatusAction = {
      label: msg('docBanner.retry', undefined, 'workspace'),
      run: () => {
        const ui = useUiStore.getState()
        if (statusActionShown(retry)) ui.clearStatusOwnedBy(OWNER)
        if (current() && (!conflict || conflict.current())) void saveCopyHere()
      },
    }
    if (out.reason === 'write_failed') {
      useUiStore.getState().setStatus(
        msg(
          'save.projectFailed',
          { file: forkCopyName(useDocumentStore.getState().projectMeta.name), reason: backendErrorText(out.error) },
          'workspace',
        ),
        'error',
        { owner: OWNER, action: retry },
      )
    } else if (out.reason === 'busy') {
      // 还没准备好 / 没换成：说一句，给一个能走通的出口
      useUiStore
        .getState()
        .setStatus(msg('fork.failed', undefined, 'workspace'), 'error', { owner: OWNER, action: retry })
    }
    return false
  } finally {
    setBusy(false)
  }
}
