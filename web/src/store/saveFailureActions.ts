/**
 * 保存失败 / 冲突那几条红色提示的出口按钮（docs/rules/frontend/ui-visual-discipline.md「失败出口三种结局」）。
 *
 * 只在「已经失败、要告诉用户」这一步挂按钮，不碰保存事务本身：
 *  - 冲突类 →「重新加载」：`reloadFromDisk()` 先把本窗口的内存版本存进恢复槽位再读盘，**两边都不丢**
 *    （与顶栏冲突说明块的主按钮同一个函数）。会丢掉某一方的「覆盖」不在 toast 上给，仍只在顶栏芯片的 ⋯ 里、
 *    先问一句；
 *  - 写盘失败类 →「重试保存」：真的重新走一遍原动作。
 *
 * 按钮点下去 toast 不会自己收（`StatusBar` 只转发 `run`），所以每个按钮自己负责收掉或换成结果。
 */
import { msg } from '@/i18n'
import { saveCopyHere } from './docWindow'
import { captureConflictTarget, captureDocumentLoad, reloadFromDisk, saveNow, useDocumentStore } from './documentStore'
import { feedbackStatusAction } from './failureExit'
import { stillCurrent, type SaveContext } from './saveContext'
import { statusActionShown, useUiStore, type StatusAction } from './uiStore'

/** 这类 toast 的主人：换项目时不清，但按钮点下去能认出「是不是自己那一条」 */
export const AUTOSAVE_FAILURE_OWNER = 'save.failure'

// 同一类失败共用 owner。旧操作的回执不能收掉下一次失败的出口。
function clearOwn(owner: string, action: StatusAction): void {
  if (statusActionShown(action)) useUiStore.getState().clearStatusOwnedBy(owner)
}

/**
 * 「重新加载」：取回磁盘上最新那一版（本窗口的编辑先进恢复槽位，不丢）。
 * 点下去时冲突已经被别处裁决了（换了文档 / 已不在冲突态）就只收掉提示，不再动内存里的文档。
 * 读不回来：换成一句话 +「发给我们看看」，不留一个点了没反应的按钮。
 */
export function reloadLatestAction(docId: string, owner: string = AUTOSAVE_FAILURE_OWNER): StatusAction {
  const target = captureConflictTarget()
  const action: StatusAction = {
    label: msg('actions.reload', undefined, 'common'),
    run: () => {
      if (target?.documentId !== docId || !target.current()) {
        clearOwn(owner, action)
        return
      }
      void reloadFromDisk().then((ok) => {
        const ui = useUiStore.getState()
        if (!statusActionShown(action)) return
        if (ok || !target.current()) {
          clearOwn(owner, action)
          return
        }
        ui.setStatus(msg('save.reloadFailed', undefined, 'workspace'), 'error', {
          owner, action: feedbackStatusAction(),
        })
      })
    },
  }
  return action
}

/**
 * 「存成副本」：另一个窗口保存了更新的版本（`stale`）时，这个窗口的改动存成一份新排版，两边都留（ADR 0181 终态表第三行）。
 * 点下去时已不在冲突态 / 换了排版（被别处裁决了）就只收掉提示。真分叉在 `documentFork`，失败时那边自己说一句并给出口。
 * 次出口「重新加载」不在这条提示上（一个 toast 只有一个按钮槽）：它在顶栏文档状态芯片的冲突说明块里（同一个 `reloadFromDisk`）。
 */
export function saveCopyAction(docId: string, owner: string = AUTOSAVE_FAILURE_OWNER): StatusAction {
  const target = captureConflictTarget()
  const action: StatusAction = {
    label: msg('docWindow.saveCopy', undefined, 'workspace'),
    run: () => {
      clearOwn(owner, action)
      if (target?.documentId !== docId || !target.current()) return
      void saveCopyHere()
    },
  }
  return action
}

/** 「重试保存」：`run` 是原动作（自动保存 → 再写一次本机；⌘S → 整条 ⌘S；写项目 → 同一个上下文再写）。 */
export function retrySaveAction(run: () => unknown, owner: string = AUTOSAVE_FAILURE_OWNER): StatusAction {
  const action: StatusAction = {
    label: msg('docBanner.retry', undefined, 'workspace'),
    run: () => {
      clearOwn(owner, action)
      void run()
    },
  }
  return action
}

/**
 * 自动保存那一轮的「重试保存」：先收掉提示再写；又失败会经 `tavotto:autosave-error` 换上新的一条，
 * 成功了顶栏的保存状态自己回到「已保存」，不另说一句（「已保存在本机」对开着项目的人是错话）。
 */
export function retryAutosaveAction(docId: string = useDocumentStore.getState().documentId): StatusAction {
  const owner = captureDocumentLoad()
  return retrySaveAction(() => {
    // 即使排版 id 相同，重新打开后也只能由这一次载入决定何时写盘。
    if (owner.documentId !== docId || !owner.still()) return
    return saveNow()
  })
}

/**
 * 自动保存失败 / 被挡下（`tavotto:autosave-error` 的 detail）：stale = 另一个窗口已经存过更新的版本，
 * external = 磁盘上那份被外部改过——后端都挡下了这次覆盖；io = 写盘本身没成。
 * 出口：stale →「存成副本」（两边都留），external →「重新加载」，写盘失败 →「重试保存」。
 */
export function reportAutosaveFailure(detail: { id?: string; reason?: string } | undefined): void {
  const reason = detail?.reason
  const docId = detail?.id ?? useDocumentStore.getState().documentId
  if (reason === 'recovery') {
    useUiStore.getState().setStatus(msg('backend.document_recovery_required', undefined, 'errors'), 'error', {
      owner: AUTOSAVE_FAILURE_OWNER,
      action: saveCopyAction(docId),
    })
    return
  }
  const conflict = reason === 'stale' || reason === 'external'
  useUiStore.getState().setStatus(
    msg(
      reason === 'stale'
        ? 'autosave.staleOtherWindow'
        : reason === 'external'
          ? 'docBanner.conflictExternal'
          : 'autosave.diskFailed',
      undefined,
      'workspace',
    ),
    'error',
    {
      owner: AUTOSAVE_FAILURE_OWNER,
      action:
        reason === 'stale'
          ? saveCopyAction(docId)
          : conflict
            ? reloadLatestAction(docId)
            : retryAutosaveAction(docId),
    },
  )
}

/** 项目文件的恢复冲突不应再提交同一笔。切换项目或改绑后，此按钮只能收掉自己的提示。 */
export function reportProjectRecovery(ctx: SaveContext): void {
  const action: StatusAction = {
    label: msg('docBanner.saveAs', undefined, 'workspace'),
    run: () => {
      clearOwn(AUTOSAVE_FAILURE_OWNER, action)
      if (stillCurrent(ctx)) useUiStore.getState().setLayoutOpen(true, 'save')
    },
  }
  useUiStore.getState().setStatus(msg('backend.document_recovery_required', undefined, 'errors'), 'error', {
    owner: AUTOSAVE_FAILURE_OWNER, action,
  })
}
