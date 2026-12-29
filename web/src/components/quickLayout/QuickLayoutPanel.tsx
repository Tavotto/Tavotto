import { useDocumentStore } from '@/store/documentStore'
import {
  applyQuickLayoutCandidate,
  closeQuickLayoutGrid,
  selectQuickLayoutCandidate,
  setQuickLayoutGridOptions,
  useQuickLayoutGridStore,
} from '@/store/quickLayoutGridStore'
import { QuickLayoutDialog } from './QuickLayoutDialog'

/** 面板接上控制器：常驻挂载，开合由 store 决定 */
export function QuickLayoutPanel() {
  const s = useQuickLayoutGridStore()
  const userSized = useDocumentStore((d) => d.doc.page.userSized)
  const canWiden = s.reason === 'no_fit_width' && s.options.target !== 'double' && s.options.target !== 'page'
  return (
    <QuickLayoutDialog
      open={s.open}
      onClose={closeQuickLayoutGrid}
      options={s.options}
      onOptions={setQuickLayoutGridOptions}
      candidates={
        s.entries?.map((e) => ({
          id: e.meta.id,
          nameCode: e.meta.name_code,
          columns: e.meta.columns,
          rows: e.meta.rows,
          recommended: e.meta.recommended,
          renumber: e.meta.renumber,
          page: e.ready?.page ?? e.meta.page,
          preview: e.ready ? <img src={e.ready.url} alt="" draggable={false} className="block w-full" /> : null,
        })) ?? null
      }
      stale={s.stale}
      selected={s.selected}
      onSelect={selectQuickLayoutCandidate}
      onApply={applyQuickLayoutCandidate}
      ignored={s.ignored}
      inFigure={false}
      userSized={userSized}
      onUseDouble={canWiden ? () => setQuickLayoutGridOptions({ ...s.options, target: 'double' }) : undefined}
    />
  )
}
