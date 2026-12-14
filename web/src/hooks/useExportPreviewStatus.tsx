import { createContext, useCallback, useContext, useLayoutEffect, useState, type ReactNode } from 'react'
import { discardFailedVariant } from './useVariantPng'

type Issue = 'loading' | 'incomplete'
const Report = createContext<((issue: Issue) => () => void) | null>(null)
const Status = createContext<Issue | null>(null)

/** 只数当前大预览里的资源。切页、切换变体和卸载都撤回旧状态，页签不参与。 */
export function ExportPreviewScope({ children }: { children: ReactNode }) {
  const [counts, setCounts] = useState({ loading: 0, incomplete: 0 })
  const report = useCallback((issue: Issue) => {
    const add = (n: number) => setCounts(prev => ({ ...prev, [issue]: prev[issue] + n }))
    add(1)
    return () => add(-1)
  }, [])
  const status = counts.incomplete ? 'incomplete' : counts.loading ? 'loading' : null
  return (
    <Report.Provider value={report}>
      <Status.Provider value={status}>{children}</Status.Provider>
    </Report.Provider>
  )
}

export function useExportPreviewStatus() {
  return useContext(Status)
}

export function useExportPreviewPart(issue: Issue | null) {
  const report = useContext(Report)
  useLayoutEffect(() => {
    if (report && issue) return report(issue)
  }, [report, issue])
  return !!report
}

/** 拿到 URL 后还要等浏览器解码。只在 useRetryingSrc 真正放弃时记失败。 */
export function useExportPreviewImage(src: string | null, missing: Issue | null) {
  const [decoded, setDecoded] = useState<{ src: string; failed: boolean } | null>(null)
  if (decoded && decoded.src !== src) setDecoded(null)
  const issue = !src ? missing : decoded?.src !== src ? 'loading' : decoded.failed ? 'incomplete' : null
  const watching = useExportPreviewPart(issue)
  if (!watching || !src) return {}
  return {
    onLoad: () => setDecoded({ src, failed: false }),
    onGiveUp: () => {
      discardFailedVariant(src)
      setDecoded({ src, failed: true })
    },
  }
}
