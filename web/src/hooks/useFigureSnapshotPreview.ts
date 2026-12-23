import { hasFigureSnapshotPreview } from '@/lib/figureSnapshotPreview'
import { useDocumentPreviewOwner } from '@/hooks/useDocumentPreviewOwner'
import { useStoredPreview } from './useStoredPreview'
import type { PreviewOwner } from '@/lib/previewOwner'
import type { PanelObject } from '@/types/document'

type Preview = { url: string | null; loading: boolean; failed: boolean }

/** Archived SVG stays in image context; it is never an editable inline manifest. */
export function useFigureSnapshotPreview(panel: PanelObject | undefined, enabled: boolean, capturedOwner?: PreviewOwner): Preview {
  const owner = useDocumentPreviewOwner(panel, capturedOwner)
  const wanted = enabled && !!panel && hasFigureSnapshotPreview(panel)
  // 文档可来自仍然开着的另一个项目，按正文归属取图。归档只作图片，不提供可编辑清单。
  return useStoredPreview(owner, wanted, panel?.fileId ?? '', panel?.overrides ?? [], panel?.figureSnapshot)
}
