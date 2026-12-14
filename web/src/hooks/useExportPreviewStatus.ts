import { createContext, useContext, useLayoutEffect, useState } from 'react'
import { discardFailedVariant } from './useVariantPng'

export type PreviewIssue = 'loading' | 'incomplete'
export const PreviewReport = createContext<((issue: PreviewIssue) => () => void) | null>(null)
export const PreviewStatus = createContext<PreviewIssue | null>(null)

export function useExportPreviewStatus() {
  return useContext(PreviewStatus)
}

export function useExportPreviewPart(issue: PreviewIssue | null) {
  const report = useContext(PreviewReport)
  useLayoutEffect(() => {
    if (report && issue) return report(issue)
  }, [report, issue])
  return !!report
}

/** 拿到 URL 后还要等浏览器解码。只在 useRetryingSrc 真正放弃时记失败。 */
export function useExportPreviewImage(src: string | null, missing: PreviewIssue | null) {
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
