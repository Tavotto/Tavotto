import { useCallback, useState, type ReactNode } from 'react'
import { PreviewReport, PreviewStatus, type PreviewIssue } from '@/hooks/useExportPreviewStatus'

/** 只数当前大预览里的资源。切页、切换变体和卸载都撤回旧状态，页签不参与。 */
export function ExportPreviewScope({ children }: { children: ReactNode }) {
  const [counts, setCounts] = useState({ loading: 0, incomplete: 0 })
  const report = useCallback((issue: PreviewIssue) => {
    const add = (n: number) => setCounts(prev => ({ ...prev, [issue]: prev[issue] + n }))
    add(1)
    return () => add(-1)
  }, [])
  const status = counts.incomplete ? 'incomplete' : counts.loading ? 'loading' : null
  return (
    <PreviewReport.Provider value={report}>
      <PreviewStatus.Provider value={status}>{children}</PreviewStatus.Provider>
    </PreviewReport.Provider>
  )
}
