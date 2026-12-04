import { useMemo } from 'react'
import { useTranslation } from 'react-i18next'
import { panelOf, pendingConfirm, sourceOf, useChangePlanStore, type PlanEntry } from '@/store/changePlanStore'
import { useAssetStore } from '@/store/assetStore'
import { useDocumentStore } from '@/store/documentStore'
import { create } from 'zustand'
import { Button, IconButton } from '../ui/Button'
import { ChevronRight } from '../ui/icons'
import { ICON_SIZE } from '../ui/Icon'
import { cp, effectiveStatus, isScriptPlan } from './changePlanModel'

/** 一批卡到这么多张就叠起来：只露当前这一张，用「‹ n / N ›」切换（少于这个数照旧上下排开） */
export const STACK_FROM = 3

/** 叠起来的一批卡当前露出第几张（按批次号记；只在页面里，不存盘） */
export const useBatchPager = create<{ at: Record<string, number>; go: (batch: string, i: number) => void }>((set) => ({
  at: {},
  go: (batch, i) => set((s) => ({ at: { ...s.at, [batch]: i } })),
}))

/** 这一批里每张卡此刻的状态（各自对着自己那张图判） */
function statusOf(e: PlanEntry) {
  const panel = panelOf(e)
  return effectiveStatus(e, panel?.overrides ?? null, panel ? sourceOf(panel) : null)
}

/**
 * 排版审阅按图拆出来的一批卡（ADR 0206 修订 2026-12-04）此刻能不能「全部应用」：
 * - `figures`：这一批有几张图的卡（不到 2 张不出这一行）；
 * - `ready`：能一次应用的卡（待确认、没有要先回答的确认、不是脚本方案）；
 * - `waiting`：还有卡在生成——全部出好之前按钮灰着，免得先出来的那张被单独应用、后出来的被漏掉。
 */
export function batchApplyState(entries: readonly PlanEntry[], status: (e: PlanEntry) => string = statusOf) {
  const live = entries.filter((e) => e.status !== 'discarded' && e.status !== 'failed')
  const ready = live.filter((e) => status(e) === 'ready' && !pendingConfirm(e) && !isScriptPlan(e) && !e.scriptBusy)
  return {
    figures: new Set(live.map((e) => e.panelId)).size,
    ready,
    waiting: live.some((e) => e.status === 'generating'),
  }
}

/** 一批卡上方的一行：「N 张图的修改方案」+（叠起来时）「‹ n / N ›」+「全部应用」。逐张撤销照旧在各自的卡上 */
export function BatchApplyBar({ batch }: { batch: string }) {
  useTranslation('ai')
  const order = useChangePlanStore((s) => s.order)
  const all = useChangePlanStore((s) => s.entries)
  const entries = useMemo(() => order.map((k) => all[k]).filter((e): e is PlanEntry => !!e && e.request.batch === batch), [order, all, batch])
  // 各卡的状态对着各自那张图的覆盖判：文档 / 素材一变就重算
  useDocumentStore((s) => s.doc.objects)
  useAssetStore((s) => s.byId)
  const at = useBatchPager((s) => s.at[batch] ?? 0)
  const go = useBatchPager((s) => s.go)
  const { figures, ready, waiting } = batchApplyState(entries)
  const stacked = entries.length >= STACK_FROM
  const i = Math.min(Math.max(at, 0), entries.length - 1)
  const showApply = figures >= 2 && (waiting || ready.length > 0)
  if (!stacked && !showApply) return null
  return (
    <div className="flex items-center gap-2" data-change-plan-batch={batch}>
      <span className="min-w-0 flex-1 truncate type-meta">{cp('batch.title', { count: figures })}</span>
      {stacked && (
        <span className="flex items-center" data-change-plan-batch-pager>
          <IconButton label={cp('batch.prev')} iconSize="xs" disabled={i === 0} onClick={() => go(batch, i - 1)} data-change-plan-batch-prev>
            <ChevronRight size={ICON_SIZE.xs} className="rotate-180" />
          </IconButton>
          <span className="min-w-[2.75rem] text-center type-meta tabular-nums" data-change-plan-batch-at>
            {i + 1} / {entries.length}
          </span>
          <IconButton label={cp('batch.next')} iconSize="xs" disabled={i === entries.length - 1} onClick={() => go(batch, i + 1)} data-change-plan-batch-next>
            <ChevronRight size={ICON_SIZE.xs} />
          </IconButton>
        </span>
      )}
      {showApply && (
      <Button
        variant="ghost"
        size="sm"
        className="text-ink-2 hover:text-ink"
        disabled={waiting}
        title={waiting ? cp('batch.waiting') : undefined}
        onClick={() => {
          for (const e of ready) useChangePlanStore.getState().apply(e.key)
        }}
        data-change-plan-batch-apply
      >
        {cp('batch.applyAll')}
      </Button>
      )}
    </div>
  )
}
