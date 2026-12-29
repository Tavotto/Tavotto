import { resolveCanvasMode } from '@/lib/quickLayoutPrefs'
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
  // 能换到的更宽一档：单栏 → 双栏，双栏（含自动）→ 整页；保持画布时宽度不起作用
  const widen =
    resolveCanvasMode(s.options.canvas, userSized) === 'keep' || s.options.target === 'page'
      ? null
      : s.options.target === 'single'
        ? 'double'
        : 'page'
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
      userSized={userSized}
      widen={widen}
      onWiden={(target) => setQuickLayoutGridOptions({ ...s.options, target })}
    />
  )
}
