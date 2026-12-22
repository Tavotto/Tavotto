import { useEffect, useMemo, useState } from 'react'
import { fetchFigureSnapshotPreview, fetchRuntimePreviewForState } from '@/lib/api'
import { figureSnapshotPreviewIdentity } from '@/lib/figureSnapshotPreview'
import type { PreviewOwner } from '@/lib/previewOwner'
import type { FigureSnapshot } from '@/types/document'

export interface StoredPreview {
  url: string | null
  /** 是否精确对应本次 overrides。没有图为 null，归档命中也不授予编辑几何。 */
  exact: boolean | null
  failed: boolean
  loading: boolean
}

const IDLE: StoredPreview = { url: null, exact: null, failed: false, loading: false }
const LOADING = { ...IDLE, loading: true }
const FAILED = { ...IDLE, failed: true }

/** 一次启用只拥有自己的读请求和图片地址。停用后再开同一份输入也要重新认领。 */
export function useStoredPreview(
  owner: Pick<PreviewOwner, 'pj' | 'key' | 'still'>,
  enabled: boolean,
  fileId: string,
  overrides: readonly unknown[],
  snapshot?: FigureSnapshot,
  nonce = 0,
): StoredPreview {
  const active = enabled && owner.still()
  const reference = active && snapshot !== undefined ? figureSnapshotPreviewIdentity(snapshot) : null
  const invalid = snapshot !== undefined && reference === null
  const key = active && !invalid ? JSON.stringify([owner.key, owner.pj, nonce, fileId, overrides, reference]) : null
  const request = useMemo(() => key === null ? null : { key }, [key])
  const [state, setState] = useState<{ request: typeof request; value: StoredPreview }>({ request: null, value: IDLE })

  useEffect(() => {
    if (!request || !owner.still()) return
    const controller = new AbortController()
    const current = () => !controller.signal.aborted && owner.still()
    let url: string | null = null
    const read = async () => {
      const patches = [...overrides]
      if (snapshot === undefined) return fetchRuntimePreviewForState(fileId, patches, controller.signal, owner.pj)
      const preview = await fetchFigureSnapshotPreview(fileId, patches, snapshot, controller.signal, owner.pj)
      if (!current()) return null
      return { blob: new Blob([preview.svg], { type: 'image/svg+xml' }), exact: true }
    }
    void read().then(got => {
      if (!current()) return
      url = got ? URL.createObjectURL(got.blob) : null
      setState({ request, value: { ...IDLE, url, exact: got?.exact ?? null } })
    }).catch(() => {
      if (current()) setState({ request, value: FAILED })
    })
    return () => {
      controller.abort()
      if (url) URL.revokeObjectURL(url)
    }
    // 输入内容、项目与文档代次都在 key 中。引用变化不重发，同一 key 再启用也不复用已撤销的 URL。
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [request])

  if (!active) return IDLE
  if (invalid) return FAILED
  return state.request === request ? state.value : LOADING
}
