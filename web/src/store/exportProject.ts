import { msg } from '@/i18n'
import { fetchLayoutProject } from '@/lib/api'
import { recordedProjectOf } from '@/lib/docOwnership'
import type { PreviewOwner } from '@/lib/previewOwner'
import { currentProjectId, onCurrentProjectChange } from '@/lib/session'
import { sameRules } from '@/lib/specBinding'
import { ProjectSwitchCancelled } from './documentDeparture'
import {
  captureDocumentLoad,
  captureDocumentPreviewOwner,
  isDocumentPlaceholder,
  probeExplicitOpen,
  projectFromState,
  samePersistedContent,
  useDocumentStore,
} from './documentStore'
import { retryOrFeedback } from './failureExit'
import { useProjectStore } from './projectStore'
import { askConfirm, useUiStore } from './uiStore'

let intent = 0

/** 同一选择的两个读取共用取消信号。网络不回包也能在下一次操作时让出连接和计时器。 */
async function checkLayout(pj: string, id: string, seq: number, current: () => boolean) {
  const ctrl = new AbortController()
  const changed = () => { if (!current()) ctrl.abort() }
  const stopProject = onCurrentProjectChange(changed)
  const stopDocument = useDocumentStore.subscribe(changed)
  const stopDialog = useUiStore.subscribe((next, last) => {
    if (next.exportOpen !== last.exportOpen) changed()
  })
  const statusOwner = `export.review.${seq}`
  try {
    useUiStore.getState().setStatus(msg('topbar.foreignExport.checking', undefined, 'workspace'), 'progress', {
      owner: statusOwner,
      action: { label: msg('actions.cancel', undefined, 'common'), run: () => ctrl.abort() },
    })
    const result = await Promise.all([fetchLayoutProject(pj, ctrl.signal), probeExplicitOpen(id, pj, ctrl.signal)])
    return ctrl.signal.aborted ? null : result
  } catch (error) {
    if (ctrl.signal.aborted) return null
    throw error
  } finally {
    stopDialog()
    stopDocument()
    stopProject()
    ctrl.abort()
    useUiStore.getState().clearStatusOwnedBy(statusOwner)
  }
}

/** 跨项目打开的排版能独立预览。导出还要取项目素材、预检和目录，确认并核对后再打开表单。 */
export async function reviewExportProject(owner: PreviewOwner): Promise<void> {
  const ui = useUiStore.getState()
  const pj = owner.pj
  if (!ui.exportOpen || !pj || pj === currentProjectId() || !owner.still()) return
  ui.setExportOpen(false)
  await confirmExportProject(owner, pj, 0)
}

async function confirmExportProject(owner: PreviewOwner, pj: string, attempt: number): Promise<void> {
  const seq = ++intent
  const before = useDocumentStore.getState()
  const id = before.documentId
  const latest = () => seq === intent && !useUiStore.getState().exportOpen
  const current = () => latest() && owner.still() && samePersistedContent(before, useDocumentStore.getState())
  const failed = () => {
    const statusOwner = `export.review.failure.${seq}`
    useUiStore.getState().setStatus(msg('topbar.foreignExport.failed', undefined, 'workspace'), 'error', {
      owner: statusOwner,
      action: retryOrFeedback({
        owner: statusOwner,
        attempt,
        run: next => {
          if (current() && !useUiStore.getState().confirm && !useProjectStore.getState().switching) {
            return confirmExportProject(owner, pj, next)
          }
        },
      }),
    })
  }
  const ok = await askConfirm({
    title: msg('topbar.foreignExport.title', undefined, 'workspace'),
    body: msg('topbar.foreignExport.body', undefined, 'workspace'),
    confirmLabel: msg('topbar.foreignExport.confirm', undefined, 'workspace'),
  })
  if (!ok || !current()) return

  try {
    // 仍在原来的标签页，先只读核对另一项目。已关闭、同名但正文不同、属于其他项目都不能替换当前工作区。
    const result = await checkLayout(pj, id, seq, current)
    if (!result || !current()) return
    const [project, probe] = result
    const doc = probe.doc
    if (project.id !== pj || !project.open || !project.exists || !doc || recordedProjectOf(id) !== pj ||
        !sameRules({ ...projectFromState(before), updatedAt: 0 }, { ...doc, updatedAt: 0 })) {
      failed()
      return
    }

    const installed = await useProjectStore.getState().switchTransaction(async adopt => {
      if (!current()) return
      if (recordedProjectOf(id) !== pj) {
        failed()
        return
      }
      let load: ReturnType<typeof captureDocumentLoad> | undefined
      await adopt(project, {
        prepareDocument: async () => {
          const stillCurrent = () => latest() && currentProjectId() === pj && isDocumentPlaceholder() && recordedProjectOf(id) === pj
          if (!stillCurrent()) return false
          return useDocumentStore.getState().switchDocument(doc, id, undefined, {
            autosaveOpen: { probe, pj, stillCurrent },
            onInstalled: () => { load = captureDocumentLoad() },
          })
        },
      })
      return load
    })
    if (!latest() || !installed?.still() || installed.pj !== pj || installed.documentId !== id) return
    const ready = captureDocumentPreviewOwner()
    if (ready.pj === pj && ready.still() && !useProjectStore.getState().switching) {
      useUiStore.getState().setExportOpen(true)
    }
  } catch (error) {
    if (current() && !(error instanceof ProjectSwitchCancelled)) failed()
  }
}
