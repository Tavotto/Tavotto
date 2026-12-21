import { useEffect, useMemo, useState } from 'react'
import { fetchFigureSnapshotPreview } from '@/lib/api'
import { figureSnapshotPreviewIdentity, hasFigureSnapshotPreview } from '@/lib/figureSnapshotPreview'
import { useDocumentPreviewOwner } from '@/hooks/useDocumentPreviewOwner'
import type { PreviewOwner } from '@/lib/previewOwner'
import type { FigureSnapshot, PanelObject } from '@/types/document'

type Preview = { url: string | null; loading: boolean; failed: boolean }
const IDLE: Preview = { url: null, loading: false, failed: false }

/** Archived SVG stays in image context; it is never an editable inline manifest. */
export function useFigureSnapshotPreview(panel: PanelObject | undefined, enabled: boolean, capturedOwner?: PreviewOwner): Preview {
  const owner = useDocumentPreviewOwner(panel, capturedOwner)
  const wanted = enabled && !!panel && hasFigureSnapshotPreview(panel)
  const reference = figureSnapshotPreviewIdentity(panel?.figureSnapshot)
  const active = owner.still()
  // 请求按**正文归属项目**发（`owner.pj`），不要求它就是此刻认领的项目：在 B 里打开
  // 仍然开着的 A 的最近排版时，服务端能从 A 取到归档。A 真关掉了的 409 由 API 层按
  // 请求项目判定（`noteProjectGone` 只认当前项目），不会把 B 甩回选择器；hook 落
  // `failed`，画布给「近似预览」角标。
  const key = JSON.stringify([owner.key, panel?.fileId, panel?.overrides, reference])
  // key 相同也可能是第二次启用。上次撤销的 blob URL 连第一帧也不能复用。
  const request = useMemo(() => wanted && active && reference !== null ? { key } : null, [wanted, active, reference, key])
  const [state, setState] = useState<Preview & { request: typeof request }>({ ...IDLE, request: null })

  useEffect(() => {
    if (!panel || !request) return
    const input = structuredClone({ id: panel.fileId, patches: panel.overrides, reference: panel.figureSnapshot as FigureSnapshot })
    const controller = new AbortController()
    let url: string | null = null
    void fetchFigureSnapshotPreview(input.id, input.patches, input.reference, controller.signal, owner.pj)
      .then(preview => {
        if (controller.signal.aborted || !owner.still()) return
        url = URL.createObjectURL(new Blob([preview.svg], { type: 'image/svg+xml' }))
        setState({ request, url, loading: false, failed: false })
      })
      .catch(() => {
        if (!controller.signal.aborted && owner.still()) setState({ request, url: null, loading: false, failed: true })
      })
    return () => {
      controller.abort()
      if (url) URL.revokeObjectURL(url)
    }
    // The ticket captures the frozen request, owner and activation.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [request])

  if (!wanted || !active) return IDLE
  if (reference === null) return { ...IDLE, failed: true }
  return state.request === request ? state : { url: null, loading: true, failed: false }
}
