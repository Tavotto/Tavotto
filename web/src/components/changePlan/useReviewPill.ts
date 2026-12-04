import { useMemo } from 'react'
import { effectiveStatus } from '@/lib/changePlanApply'
import { layoutReviewBatches, type LayoutReviewBatch } from '@/lib/layoutReviewBatches'
import { shareLive } from '@/lib/reviewPlacement'
import { panelOf, sourceOf, useChangePlanStore } from '@/store/changePlanStore'
import { useDocumentStore } from '@/store/documentStore'
import { useRenderStore } from '@/store/renderStore'
import { useReviewStore } from '@/store/reviewStore'
import { useWorkspaceStore } from '@/store/workspaceStore'
import { usePlanSource } from './usePlanFigure'
import type { PlacedComment } from '../review/useReviewPlacements'

export type PillMode = 'run' | 'update' | 'updated'

export interface ReviewPill {
  mode: PillMode
  /** 单图编辑：这张图；排版审阅没有单一的图（见 `batches`） */
  panelId: string | null
  shareId: string
  /** 未处理意见的编号（意见 id → 审阅页签上的序号）；`run` 时交给方案请求，卡上的编号与页签一致 */
  numbers: Record<string, number>
  /** 排版审阅（ADR 0206 修订 2026-12-04）：按图拆开的各份请求；单图编辑 = 空 */
  batches: LayoutReviewBatch[]
}

/**
 * 审阅页签悬浮胶囊此刻该是什么（ADR 0206 §二）；不该出现 = null：
 * - `run`「交给 Agent 修改」：单图编辑里这张图有未处理意见；排版审阅里至少有一条意见能分派到一张能交给 Agent 的图
 *   （分派判据只在 `lib/layoutReviewBatches`）；
 * - `update`「更新到同一链接」：有一份已应用的方案（排版 = 这份审阅的任一张卡）、新版还没发到链接（画布相对最新版有改动）、链接还活着；
 * - `updated`「链接已更新」：应用过、链接已是最新版、没有新的可交给 Agent 的意见。
 */
export function useReviewPill(placed: PlacedComment[]): ReviewPill | null {
  const share = useReviewStore((s) => s.share)
  const changed = useReviewStore((s) => s.changed)
  const panelId = useWorkspaceStore((s) => (s.mode === 'fast_edit' ? s.activePanelId : null))
  const panel = useDocumentStore((s) => {
    if (!panelId) return undefined
    const o = s.doc.objects.find((x) => x.id === panelId)
    return o?.type === 'panel' ? o : undefined
  })
  const objects = useDocumentStore((s) => s.doc.objects)
  const page = useDocumentStore((s) => s.doc.page)
  const byKey = useRenderStore((s) => s.byKey)
  const latest = useRenderStore((s) => s.latest)
  const layout = !panelId && share?.kind === 'layout'
  const latestVersion = useReviewStore((s) => s.detail?.latest_version ?? 0)
  const batches = useMemo(
    () => (layout ? layoutReviewBatches(placed, objects, { byKey, latest }, page, latestVersion) : []),
    [layout, placed, objects, byKey, latest, page, latestVersion],
  )
  const overrides = panel?.overrides ?? null
  const source = usePlanSource(panel)
  const shareId = share?.share_id
  const applied = useChangePlanStore((s) =>
    s.order.some((k) => {
      const e = s.entries[k]
      if (!e) return false
      if (panelId) return e.panelId === panelId && effectiveStatus(e, overrides, source) === 'applied'
      // 排版：这份审阅发出的任一张卡已应用（各卡对着各自那张图的覆盖判）
      if (!layout || e.request.share_id !== shareId) return false
      const p = panelOf(e)
      return !!p && effectiveStatus(e, p.overrides, sourceOf(p)) === 'applied'
    }),
  )
  // 排版：这份审阅最近一批卡里还有没应用的（生成中 / 待确认）——胶囊先不出，免得先应用的那张一落地就切成「更新到同一链接」、
  // 后出来的那张被漏掉；应用去助手里那一批上方的「全部应用」或逐张点
  const batchPending = useChangePlanStore((s) => {
    if (!layout || !shareId) return false
    const lastKey = [...s.order].reverse().find((k) => s.entries[k]?.request.share_id === shareId && !!s.entries[k]?.request.batch)
    const batch = lastKey ? s.entries[lastKey]!.request.batch : undefined
    if (!batch) return false
    return s.order.some((k) => {
      const e = s.entries[k]
      if (!e || e.request.batch !== batch) return false
      if (e.status === 'generating') return true
      const p = panelOf(e)
      return !!p && effectiveStatus(e, p.overrides, sourceOf(p)) === 'ready'
    })
  })
  if (!share || (!panelId && !layout)) return null
  if (batchPending) return null
  const open = placed.filter((p) => !p.comment.resolved)
  const base = {
    panelId,
    shareId: share.share_id,
    numbers: Object.fromEntries(open.map((p) => [p.comment.id, p.n])),
    batches,
  }
  if (applied && changed && shareLive(share)) return { ...base, mode: 'update' }
  if (layout ? batches.length > 0 : open.length > 0) return { ...base, mode: 'run' }
  if (applied && !changed) return { ...base, mode: 'updated' }
  return null
}
