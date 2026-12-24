import { useEffect, useRef, useState } from 'react'
import { enginePreviewPngSnapshot } from '@/lib/api'
import type { useDocumentPreviewOwner } from '@/hooks/useDocumentPreviewOwner'
import { renderKeyOf } from '@/store/renderStore'
import { canTunePreview, useTunePreviewStore, type TunePreview } from '@/store/tunePreviewStore'
import type { PanelObject, PanelOverride } from '@/types/document'

const merged = (overrides: readonly PanelOverride[], changes: TunePreview['changes']): unknown[] => [
  ...overrides.filter((o) => !changes.some((c) => c.gid === o.gid && c.prop === o.prop)),
  ...changes,
]

const decoded = async (url: string): Promise<string> => {
  const img = new Image()
  img.src = url
  if (typeof img.decode === 'function') await img.decode()
  return url
}

/**
 * 预览图的地址；没在预览 / 还没画好 / 画不成 = null（画布照常显示文档里的图）。
 *
 * 走状态中立的 `preview_png`（应用 → 出图 → 还原），一次约 0.1 s。同时只有一个请求在路上，期间只记最新的那组数：
 * 连续拖动时后端不排队，画面仍一路跟着变。
 */
export function useTunePreviewImage(obj: PanelObject, bucket: number, owner: ReturnType<typeof useDocumentPreviewOwner>): string | null {
  const docKey = renderKeyOf(obj)
  const active = useTunePreviewStore((s) => (s.active?.panelId === obj.id && s.active.docKey === docKey ? s.active : null))
  const [shown, setShown] = useState<{ owner: string; docKey: string; url: string } | null>(null)
  const job = useRef<{ busy: boolean; next: (() => Promise<void>) | null }>({ busy: false, next: null })
  const latest = useRef<TunePreview | null>(null)
  latest.current = active

  // 图在别处改过了：这份预览作废（撤销回来也不再冒出来）
  const outdated = useTunePreviewStore((s) => (s.active?.panelId === obj.id && s.active.docKey !== docKey ? s.active.owner : null))
  useEffect(() => {
    if (outdated) useTunePreviewStore.getState().stop(outdated)
  }, [outdated])

  useEffect(() => {
    if (!active) {
      job.current.next = null
      setShown(null)
      return
    }
    if (!canTunePreview(obj)) return
    const { fileId, overrides } = obj
    const pump = (): void => {
      const run = job.current.next
      if (job.current.busy || !run) return
      job.current.next = null
      job.current.busy = true
      void run().finally(() => {
        job.current.busy = false
        pump()
      })
    }
    job.current.next = async () => {
      // 只要还是同一张卡、同一版图的预览，中间值也照画；换了 / 收了就丢掉
      const still = () => latest.current?.owner === active.owner && latest.current.docKey === active.docKey && owner.still()
      try {
        const { url } = await enginePreviewPngSnapshot(fileId, merged(overrides, active.changes), bucket, undefined, {}, owner.pj)
        await decoded(url)
        if (still()) setShown({ owner: active.owner, docKey: active.docKey, url })
      } catch {
        // 画不成就回到文档里的图，不留着上一个数值的预览冒充
        if (still() && latest.current === active) useTunePreviewStore.getState().stop(active.owner)
      }
    }
    pump()
    // obj 每次 commit 都是新引用：内容变化由 docKey 表达（变了 `active` 就是 null）
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [active, bucket])
  useEffect(() => () => { latest.current = null; job.current.next = null }, []) // eslint-disable-line react-hooks/exhaustive-deps

  return active && shown && shown.owner === active.owner && shown.docKey === docKey ? shown.url : null
}
