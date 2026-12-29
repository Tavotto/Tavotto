import { useTranslation } from 'react-i18next'
import { formatMessage } from '@/i18n'
import { pageColumns } from '@/lib/pageColumns'
import { resolveCanvasMode } from '@/lib/quickLayoutPrefs'
import { useDocumentStore } from '@/store/documentStore'
import { currentSpec } from '@/store/issueFixActions'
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
  useTranslation() // 换界面语言时跟着重渲染（`blocked` 在这里成句）
  const userSized = useDocumentStore((d) => d.doc.page.userSized)
  const pageW = useDocumentStore((d) => d.doc.page.w)
  // 能换到的更宽一档：按宽度实际多少 mm 判（自动 = 双栏；有的期刊两栏同宽、画布可能比双栏窄或宽），
  // 只给真的变宽的那一档，换过去还排不下也不会来回换。保持画布时宽度不起作用
  const [single, double] = pageColumns(currentSpec().widths_mm).map((c) => c.w)
  const widths = { single, double, page: pageW }
  const now = widths[s.options.target === 'auto' ? 'double' : s.options.target]
  const widen =
    resolveCanvasMode(s.options.canvas, userSized) === 'keep'
      ? null
      : ((['double', 'page'] as const).find((t) => widths[t] > now + 0.1) ?? null)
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
      blocked={s.blocked ? formatMessage(s.blocked) : undefined}
      onWiden={(target) => setQuickLayoutGridOptions({ ...s.options, target })}
    />
  )
}
