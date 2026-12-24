import { useEffect, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { literal } from '@/i18n'
import { formatRelativeTime } from '@/i18n/format'
import { backendErrorText, fetchLayoutList } from '@/lib/api'
import { onLayoutSaved } from '@/lib/layoutSaved'
import { bindingForProject } from '@/lib/projectFile'
import { captureProjectEpoch } from '@/lib/projectEpoch'
import { cn } from '@/lib/utils'
import { useDocumentStore } from '@/store/documentStore'
import { openProjectLayout } from '@/store/openProjectLayout'
import { useUiStore } from '@/store/uiStore'
import { ICON_SIZE } from '../ui/Icon'
import { LayoutGrid } from '../ui/icons'
import { listRowClass, rowMetaClass } from '../ui/listRow'
import { MiddleEllipsis } from '../ui/MiddleEllipsis'
import { TreeChevron, treeIndent } from '../ui/TreeRow'

/**
 * 当前项目卡下面的「项目里的排版」：像文件夹一样展开，看得出排版归在项目里，点一下打开。
 *
 * 清单与「打开排版」对话框同一份（`/api/layouts`），打开也同走 `openProjectLayout`。正开着的那一份标为选中；
 * 它还没存进项目时清单里没有，列在最前。清单取不回来时只列正开着的那一份，不弹错误（对话框里仍会说明）。
 */
export function ProjectLayouts({ projectId }: { projectId: string | null }) {
  const { t } = useTranslation('workspace')
  const documentId = useDocumentStore((s) => s.documentId)
  const docName = useDocumentStore((s) => s.projectMeta.name)
  const binding = useDocumentStore((s) => s.projectFile)
  const current = bindingForProject(binding, projectId)?.name ?? null
  const [open, setOpen] = useState(true)
  const [busy, setBusy] = useState(false)
  const [list, setList] = useState<{ names: string[]; modified: Record<string, number> }>({ names: [], modified: {} })
  const [saves, setSaves] = useState(0)

  useEffect(() => onLayoutSaved(() => setSaves((n) => n + 1)), [])
  useEffect(() => {
    const guard = captureProjectEpoch()
    let live = true
    fetchLayoutList()
      .then((r) => {
        if (live && guard.still()) setList({ names: r.names ?? [], modified: r.modified })
      })
      .catch(() => {
        if (live && guard.still()) setList({ names: [], modified: {} })
      })
    return () => {
      live = false
    }
  }, [projectId, documentId, current, saves])

  // 已存进项目的留在清单原来的位置：点开一份时行不跳动；还没存的列在最前
  const rows = current !== null && list.names.includes(current) ? list.names : [null, ...list.names]
  const load = async (name: string) => {
    setBusy(true)
    try {
      await openProjectLayout(name)
    } catch (e) {
      useUiStore.getState().setStatus(literal(backendErrorText(e)), 'error')
    } finally {
      setBusy(false)
    }
  }

  return (
    <div data-project-layouts className="pb-2 pt-1">
      <button
        type="button"
        data-roving
        data-project-layouts-toggle
        aria-expanded={open}
        onClick={() => setOpen((v) => !v)}
        className={cn(listRowClass({ tree: true, group: true }), 'w-[calc(100%-0.5rem)] pr-2 text-left')}
        style={treeIndent(0)}
      >
        <TreeChevron expanded={open} />
        <span className="min-w-0 flex-1 truncate">{t('topbar.projectDocuments')}</span>
        <span className={rowMetaClass()}>{rows.length}</span>
      </button>
      {open && (
        <ul aria-label={t('topbar.projectDocuments')}>
          {rows.map((n) =>
            n === null || n === current ? (
              <li key={n ?? ''}>
                <div
                  data-project-layout-current
                  aria-current="true"
                  className={cn(listRowClass({ tree: true, selected: true }), 'pr-2')}
                  style={treeIndent(1)}
                >
                  <TreeChevron />
                  <LayoutGrid size={ICON_SIZE.sm} className="shrink-0 text-ink-3" />
                  <MiddleEllipsis text={n ?? docName} className="flex-1" />
                  {n !== null && list.modified[n] !== undefined && (
                    <span className={cn(rowMetaClass(), 'shrink-0')}>{formatRelativeTime(list.modified[n] * 1000)}</span>
                  )}
                </div>
              </li>
            ) : (
              <li key={n}>
                <button
                  type="button"
                  data-roving
                  data-project-layout={n}
                  disabled={busy}
                  onClick={() => void load(n)}
                  className={cn(listRowClass({ tree: true }), 'w-[calc(100%-0.5rem)] pr-2 text-left disabled:opacity-40')}
                  style={treeIndent(1)}
                >
                  <TreeChevron />
                  <LayoutGrid size={ICON_SIZE.sm} className="shrink-0 text-ink-3" />
                  <MiddleEllipsis text={n} className="flex-1" />
                  {list.modified[n] !== undefined && (
                    <span className={cn(rowMetaClass(), 'shrink-0')}>{formatRelativeTime(list.modified[n] * 1000)}</span>
                  )}
                </button>
              </li>
            ),
          )}
        </ul>
      )}
    </div>
  )
}
